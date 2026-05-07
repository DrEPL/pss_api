import random
import string
from datetime import datetime, timedelta, timezone
from typing import Optional
import json
import stripe
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from fastapi import HTTPException

from core.config import settings
from core.redis_client import get_redis, RedisKeys
from models.pss import (
    PNR, Passenger, BookingItem, Payment, Ticket,
    Flight, FareRule, PNRStatus, PaymentStatus, TicketStatus, BookingStatus
)
from schemas.pss import BookingCreate, PaymentInitRequest

stripe.api_key = settings.stripe_secret_key

# ── Mapping physique (même que flights.py) ────────────────────────────────────
# Clé : CabinClass.value → (colonne disponibilité, colonne prix de base)
_CABIN_MAP = {
    "Economy":        ("eco_available",         "eco_base_price"),
    "PremiumEconomy": ("premium_eco_available", "premium_eco_base_price"),
    "Business":       ("biz_available",         "biz_base_price"),
    "First":          ("first_available",       "first_base_price"),
}

# fare_class IATA standard par cabine
_FARE_CLASS = {
    "Economy":        "Y",
    "PremiumEconomy": "W",
    "Business":       "J",
    "First":          "F",
}

# Priorité FareRule : préférer la règle principale (Y/J/W/F) aux sous-classes
_PRIORITY = {"Y": 0, "J": 0, "W": 0, "F": 0, "Q": 1, "C": 1, "K": 2}


def generate_pnr_code(length: int = 6) -> str:
    """Generate a random PNR code (IATA-style: 6 alphanumeric uppercase)."""
    chars = string.ascii_uppercase + string.digits
    return "".join(random.choices(chars, k=length))


# ── Booking Service ───────────────────────────────────────────────────────────

async def create_booking(
    booking_data: BookingCreate,
    user_id: Optional[str],
    db: AsyncSession,
) -> PNR:
    """
    Main booking flow:
    1. Validate flights & availability (using exact cabin column)
    2. Load FareRules for consistent pricing (same as /flights/search)
    3. Create PNR with HELD status
    4. Create passengers
    5. Create booking_items (one per passenger × segment)
    6. Set Redis HOLD with TTL
    """
    cabin_val = booking_data.cabin_class.value
    avail_attr, price_attr = _CABIN_MAP[cabin_val]
    fare_class = _FARE_CLASS[cabin_val]

    # 1. Validate each flight segment has availability
    flights = []
    for seg in booking_data.segments:
        result = await db.execute(select(Flight).where(Flight.id == seg.flight_id))
        flight = result.scalar_one_or_none()
        if not flight:
            raise HTTPException(404, f"Vol {seg.flight_id} introuvable")

        adults   = sum(1 for p in booking_data.passengers if p.passenger_type.value == "ADT")
        children = sum(1 for p in booking_data.passengers if p.passenger_type.value == "CHD")
        paid_pax = adults + children

        available = int(getattr(flight, avail_attr, 0) or 0)
        if available < paid_pax:
            raise HTTPException(
                409,
                f"Places insuffisantes en {cabin_val} sur le vol {flight.flight_number} "
                f"(disponible: {available}, demandé: {paid_pax})"
            )
        
        # Decrement inventory
        setattr(flight, avail_attr, available - paid_pax)
        flights.append(flight)

    # 1.b Validation du chaînage des vols selon le type de voyage
    type_trip_val = booking_data.type_trip.value
    n = len(flights)
    if type_trip_val == "RT":
        if flights[0].destination.upper() != flights[1].origin.upper():
            raise HTTPException(
                400,
                f"RT invalide : la destination du segment 1 ({flights[0].destination}) "
                f"doit être l'origine du segment 2 ({flights[1].origin})"
            )
        if flights[0].origin.upper() != flights[1].destination.upper():
            raise HTTPException(
                400,
                f"RT invalide : l'origine du segment 1 ({flights[0].origin}) "
                f"doit être la destination du segment 2 ({flights[1].destination})"
            )
    elif type_trip_val == "MC":
        for i in range(n - 1):
            if flights[i].destination.upper() != flights[i + 1].origin.upper():
                raise HTTPException(
                    400,
                    f"MC invalide : la destination du segment {i+1} ({flights[i].destination}) "
                    f"doit être l'origine du segment {i+2} ({flights[i+1].origin})"
                )

    # 2. Charger les FareRules pour une tarification cohérente avec /flights/search
    airline_codes = list({f.airline_code for f in flights})
    fr_result = await db.execute(
        select(FareRule).where(
            FareRule.airline_code.in_(airline_codes),
            FareRule.cabin_class.in_([cabin_val]),
        )
    )
    fare_rules_all = fr_result.scalars().all()

    # Index (airline_code, cabin_class_str) → FareRule la plus pertinente
    fare_rule_index: dict[tuple, FareRule] = {}
    for fr in fare_rules_all:
        ck = fr.cabin_class.value if hasattr(fr.cabin_class, "value") else str(fr.cabin_class)
        key = (fr.airline_code, ck)
        existing = fare_rule_index.get(key)
        if existing is None or _PRIORITY.get(fr.fare_class, 99) < _PRIORITY.get(existing.fare_class, 99):
            fare_rule_index[key] = fr

    # 3. Calculer les prix (cohérent avec /flights/search)
    total_base, total_tax = _calculate_pricing(booking_data, flights, fare_rule_index, cabin_val)

    # 4. Générer un PNR code unique
    pnr_code = generate_pnr_code()
    while True:
        exists = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code))
        if not exists.scalar_one_or_none():
            break
        pnr_code = generate_pnr_code()

    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.hold_ttl_hours)

    # 5. Créer le PNR
    pnr = PNR(
        pnr_code=pnr_code,
        user_id=user_id,
        type_trip=booking_data.type_trip.value,
        status=PNRStatus.HELD.value,
        cabin_class=cabin_val,
        currency=booking_data.currency,
        base_amount=total_base,
        tax_amount=total_tax,
        total_amount=round(total_base + total_tax, 2),
        hold_expires_at=expires_at,
    )
    db.add(pnr)
    await db.flush()  # obtenir pnr.id sans commit

    # 6. Créer les passagers
    pax_map: dict[int, Passenger] = {}
    for idx, pax_data in enumerate(booking_data.passengers):
        pax = Passenger(
            pnr_id=pnr.id,
            first_name=pax_data.first_name,
            last_name=pax_data.last_name,
            passenger_type=pax_data.passenger_type.value,
            date_of_birth=datetime.combine(pax_data.date_of_birth, datetime.min.time()),
            gender=pax_data.gender or "U",
            nationality=pax_data.nationality,
            passport_number=pax_data.passport_number,
            passport_country=pax_data.passport_country,
            ffp_number=pax_data.ffp_number,
            ffp_airline=pax_data.ffp_airline,
            email=pax_data.email,
            phone=pax_data.phone,
        )
        db.add(pax)
        await db.flush()
        pax_map[idx] = pax

    # Résoudre les liens INF → ADT
    for idx, pax_data in enumerate(booking_data.passengers):
        if pax_data.passenger_type.value == "INF" and pax_data.associated_adult_id is not None:
            adult_db_idx = pax_data.associated_adult_id - 1  # 1-indexed dans la requête
            if adult_db_idx in pax_map:
                pax_map[idx].associated_adult_id = pax_map[adult_db_idx].id

    # 7. Créer les booking_items (segment × passager)
    for seg_idx, (seg, flight) in enumerate(zip(booking_data.segments, flights)):
        base_price = float(getattr(flight, price_attr, 0) or 0)
        fr = fare_rule_index.get((flight.airline_code, cabin_val))
        child_discount = float(fr.child_discount_pct) / 100.0 if fr else 0.33
        infant_fee     = float(fr.infant_flat_fee)             if fr else 52000.0

        for pax_idx, pax_data in enumerate(booking_data.passengers):
            ptype = pax_data.passenger_type.value
            if ptype == "INF":
                fare = infant_fee
            elif ptype == "CHD":
                fare = round(base_price * (1 - child_discount), 2)
            else:  # ADT
                fare = base_price
            tax = round(fare * 0.12, 2)

            item = BookingItem(
                pnr_id=pnr.id,
                passenger_id=pax_map[pax_idx].id,
                flight_id=flight.id,
                segment_index=seg_idx,
                cabin_class=cabin_val,
                fare_class=fare_class,
                origin=flight.origin.upper(),
                destination=flight.destination.upper(),
                departure_time=flight.departure_time,
                arrival_time=flight.arrival_time,
                fare_amount=fare,
                tax_amount=tax,
                total_amount=round(fare + tax, 2),
                status=BookingStatus.HELD.value,
            )
            db.add(item)

    await db.commit()
    await db.refresh(pnr)

    # 8. Poser le verrou Redis HOLD avec TTL
    redis = await get_redis()
    ttl_seconds = settings.hold_ttl_hours * 3600
    await redis.setex(
        RedisKeys.pnr_hold(pnr_code),
        ttl_seconds,
        json.dumps({"pnr_code": pnr_code, "status": "HELD", "user_id": user_id}),
    )

    return pnr


def _calculate_pricing(
    booking_data: BookingCreate,
    flights: list[Flight],
    fare_rule_index: dict,
    cabin_val: str,
) -> tuple[float, float]:
    """
    Calcule total_base et total_tax de façon cohérente avec /flights/search.
    Utilise les FareRule chargées depuis la DB pour child_discount et infant_fee.
    """
    _, price_attr = _CABIN_MAP[cabin_val]
    total_base = 0.0

    for flight in flights:
        base = float(getattr(flight, price_attr, 0) or 0)
        fr = fare_rule_index.get((flight.airline_code, cabin_val))
        child_discount = float(fr.child_discount_pct) / 100.0 if fr else 0.33
        infant_fee     = float(fr.infant_flat_fee)             if fr else 52000.0

        for pax in booking_data.passengers:
            ptype = pax.passenger_type.value
            if ptype == "ADT":
                total_base += base
            elif ptype == "CHD":
                total_base += round(base * (1 - child_discount), 2)
            else:  # INF
                total_base += infant_fee

    tax = round(total_base * 0.12, 2)
    return round(total_base, 2), tax


# ── Payment Service ───────────────────────────────────────────────────────────

async def create_payment_intent(
    pmt: PaymentInitRequest,
    db: AsyncSession,
) -> Payment:
    result = await db.execute(select(PNR).where(PNR.pnr_code == pmt.pnr))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")
    if pnr.status != PNRStatus.HELD.value:
        raise HTTPException(400, f"PNR en statut {pnr.status}, paiement impossible")

    # Vérification idempotence
    if pmt.idempotency_key:
        existing = await db.execute(
            select(Payment).where(Payment.idempotency_key == pmt.idempotency_key)
        )
        if existing.scalar_one_or_none():
            raise HTTPException(409, "Clé d'idempotence déjà utilisée")

    # Créer le PaymentIntent Stripe (sandbox)
    try:
        zero_decimal_currencies = {"bif", "djf", "jpy", "krw", "pyg", "vnd", "xaf", "xpf", "clp", "gnf", "kmf", "mga", "rwf", "vuv", "xof"}
        curr_lower = pnr.currency.lower()
        stripe_amount = int(pnr.total_amount) if curr_lower in zero_decimal_currencies else int(pnr.total_amount * 100)
        
        intent = stripe.PaymentIntent.create(
            amount=stripe_amount,
            currency=curr_lower,
            metadata={"pnr": pmt.pnr},
            idempotency_key=pmt.idempotency_key,
            automatic_payment_methods={"enabled": True, "allow_redirects": "never"},
        )
        intent_id = intent.id
        client_secret = intent.client_secret    
        print("✅ Stripe PaymentIntent created: ", intent_id)
        print("✅ Stripe PaymentIntent client_secret: ", client_secret)
    except stripe.error.StripeError as e:
        # En sandbox/dev : intent simulé
        print("⚠️  Stripe error - simulating PaymentIntent: ", e)
        intent_id = f"pi_mock_{pnr.pnr_code}_{int(datetime.utcnow().timestamp())}"
        client_secret = f"secret_{intent_id}"

    payment = Payment(
        pnr_id=pnr.id,
        payment_provider="stripe",
        provider_intent_id=intent_id,
        idempotency_key=pmt.idempotency_key,
        amount=pnr.total_amount,
        currency=pnr.currency,
        payment_method=pmt.payment_method,
        status=PaymentStatus.PENDING.value,
    )
    db.add(payment)
    await db.commit()
    await db.refresh(payment)

    # Cacher le client_secret dans Redis
    redis = await get_redis()
    await redis.setex(
        RedisKeys.payment_intent(intent_id),
        3600,
        json.dumps({"pnr": pmt.pnr, "client_secret": client_secret}),
    )

    return payment


# ── Ticketing Service ─────────────────────────────────────────────────────────

async def issue_tickets(pnr: PNR, payment: Payment, db: AsyncSession) -> list[Ticket]:
    """Issue e-tickets for all booking items after payment confirmation."""
    result = await db.execute(
        select(BookingItem).where(BookingItem.pnr_id == pnr.id)
    )
    items = result.scalars().all()

    tickets = []
    for item in items:
        ticket_num = _generate_ticket_number(settings.ticket_prefix, pnr.id, item.id)
        ticket = Ticket(
            pnr_id=pnr.id,
            passenger_id=item.passenger_id,
            booking_item_id=item.id,
            payment_id=payment.id,
            ticket_number=ticket_num,
            coupon_number=item.segment_index + 1,
            status=TicketStatus.ISSUED.value,
        )
        db.add(ticket)
        item.status = BookingStatus.TICKETED.value
        tickets.append(ticket)

    pnr.status = PNRStatus.TICKETED.value
    pnr.ticketed_at = datetime.now(timezone.utc)

    await db.commit()
    return tickets


def _generate_ticket_number(prefix: str, pnr_id: int, item_id: int) -> str:
    """Generate IATA-style ticket number: prefix + 10-digit serial."""
    serial = f"{pnr_id:05d}{item_id:05d}"
    return f"{prefix}-{serial}"


async def release_inventory_async(pnr_id: int, db: AsyncSession):
    """
    Release inventory for a cancelled or failed PNR.
    Increments the available seats on the respective flights.
    """
    result = await db.execute(select(BookingItem).where(BookingItem.pnr_id == pnr_id))
    items = result.scalars().all()
    
    for item in items:
        # Ignorer les bébés car ils n'occupent généralement pas de siège
        # ou nous comptons simplement tous les articles ?
        # En fait, booking_items sont créés par passager (y compris INF). 
        # Mais attendez ! Dans create_booking, nous ne décrémentons que par `paid_pax` (ADT + CHD).
        # Nous ne devons incrémenter que pour les passagers qui sont ADT ou CHD.
        # Nous devons donc joindre avec Passenger pour vérifier le type de passager.
        pax_result = await db.execute(select(Passenger).where(Passenger.id == item.passenger_id))
        pax = pax_result.scalar_one_or_none()
        
        if pax and pax.passenger_type.value in ["ADT", "CHD"]:
            flight_res = await db.execute(select(Flight).where(Flight.id == item.flight_id))
            flight = flight_res.scalar_one_or_none()
            if flight:
                avail_attr, _ = _CABIN_MAP[item.cabin_class.value]
                current_avail = int(getattr(flight, avail_attr, 0) or 0)
                setattr(flight, avail_attr, current_avail + 1)

