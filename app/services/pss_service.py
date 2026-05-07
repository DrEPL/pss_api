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
        # SELECT FOR UPDATE: Verrouille la ligne du vol pour éviter le surbooking concurrent
        result = await db.execute(
            select(Flight).where(Flight.id == seg.flight_id).with_for_update()
        )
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



# ── After-Sales : Refund ──────────────────────────────────────────────────────

async def calculate_refund_quote(pnr_code: str, db: AsyncSession) -> dict:
    """Calcule le devis de remboursement pour un PNR."""
    from models.pss import Payment, PaymentStatus
    from schemas.pss import RefundQuoteOut, RefundLineItem

    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")
    if pnr.status == PNRStatus.CANCELLED.value:
        raise HTTPException(400, "Ce PNR est deja annule")
    if pnr.status == PNRStatus.EXPIRED.value:
        raise HTTPException(400, "Ce PNR a expire")

    pay_res = await db.execute(
        select(Payment).where(Payment.pnr_id == pnr.id, Payment.status == PaymentStatus.SUCCESS.value)
    )
    payment = pay_res.scalar_one_or_none()
    total_paid = float(payment.amount) if payment else float(pnr.total_amount)

    items_res = await db.execute(select(BookingItem).where(BookingItem.pnr_id == pnr.id))
    items = items_res.scalars().all()

    now = datetime.now(timezone.utc)
    lines = []
    conditions = []
    total_fees = 0.0
    total_refundable = 0.0
    fr_cache: dict = {}

    for item in items:
        pax_res = await db.execute(select(Passenger).where(Passenger.id == item.passenger_id))
        pax = pax_res.scalar_one_or_none()
        if not pax:
            continue

        fl_res = await db.execute(select(Flight).where(Flight.id == item.flight_id))
        flight = fl_res.scalar_one_or_none()
        if not flight:
            continue

        cabin_val = item.cabin_class.value if hasattr(item.cabin_class, "value") else str(item.cabin_class)
        fr_key = (flight.airline_code, cabin_val)

        if fr_key not in fr_cache:
            fr_q = await db.execute(
                select(FareRule).where(
                    FareRule.airline_code == flight.airline_code,
                    FareRule.cabin_class == cabin_val,
                )
            )
            best = None
            for fr in fr_q.scalars().all():
                if best is None or _PRIORITY.get(fr.fare_class, 99) < _PRIORITY.get(best.fare_class, 99):
                    best = fr
            fr_cache[fr_key] = best

        fr = fr_cache[fr_key]
        fare_paid = float(item.fare_amount)
        tax_paid = float(item.tax_amount)

        dep = flight.departure_time
        if dep.tzinfo is None:
            dep = dep.replace(tzinfo=timezone.utc)
        after_departure = now >= dep
        note_parts = []

        if fr is None:
            cancel_fee = fare_paid + tax_paid
            refund = 0.0
            note_parts.append("Aucune regle tarifaire trouvee - non remboursable par defaut")
        elif not fr.refundable:
            cancel_fee = fare_paid
            refund = tax_paid
            note_parts.append(f"Tarif {fr.name} non remboursable (frais = {cancel_fee:,.0f} XOF)")
            conditions.append(f"Segment {item.segment_index + 1} : tarif non remboursable")
        else:
            if after_departure:
                cancel_fee = float(fr.cancellation_fee_after_dept)
                note_parts.append(f"Annulation apres depart (penalite {cancel_fee:,.0f} XOF)")
                conditions.append(f"Segment {item.segment_index + 1} : vol deja passe, penalite maximale")
            else:
                cancel_fee = float(fr.cancellation_fee_before_dept)
                note_parts.append(f"Annulation avant depart (penalite {cancel_fee:,.0f} XOF)")
            refund = max(0.0, round(fare_paid + tax_paid - cancel_fee, 2))

        total_fees += cancel_fee
        total_refundable += refund

        ptype = pax.passenger_type.value if hasattr(pax.passenger_type, "value") else pax.passenger_type
        passenger_name = f"{pax.first_name} {pax.last_name} ({ptype})"
        lines.append(RefundLineItem(
            flight_number=flight.flight_number,
            origin=item.origin,
            destination=item.destination,
            departure_time=flight.departure_time,
            passenger_name=passenger_name,
            fare_paid=fare_paid,
            tax_paid=tax_paid,
            cancellation_fee=cancel_fee,
            refund_amount=refund,
            note=" | ".join(note_parts) if note_parts else "Standard",
        ))

    if pnr.status == PNRStatus.HELD.value:
        conditions.insert(0, "PNR HELD (non paye) : annulation sans frais")
        total_refundable = 0.0
        total_fees = 0.0

    return RefundQuoteOut(
        pnr_code=pnr_code.upper(),
        pnr_status=pnr.status,
        total_paid=total_paid,
        total_cancellation_fees=round(total_fees, 2),
        total_refundable=round(total_refundable, 2),
        currency=pnr.currency,
        lines=lines,
        conditions=conditions,
    )


async def execute_refund(pnr_code: str, db: AsyncSession) -> dict:
    """Execute le remboursement d un PNR."""
    from models.pss import Payment, PaymentStatus, Ticket, TicketStatus

    quote = await calculate_refund_quote(pnr_code, db)
    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()

    stripe_refund_id = None

    if quote.total_refundable > 0 and pnr.status in (PNRStatus.CONFIRMED.value, PNRStatus.TICKETED.value):
        pay_res = await db.execute(
            select(Payment).where(Payment.pnr_id == pnr.id, Payment.status == PaymentStatus.SUCCESS.value)
        )
        payment = pay_res.scalar_one_or_none()
        if payment and payment.provider_intent_id:
            try:
                sr = stripe.Refund.create(
                    payment_intent=payment.provider_intent_id,
                    amount=int(round(quote.total_refundable)),
                    reason="requested_by_customer",
                )
                stripe_refund_id = sr.id
                payment.refunded_amount = float(payment.refunded_amount or 0) + quote.total_refundable
                payment.status = PaymentStatus.REFUNDED.value
            except stripe.StripeError as e:
                raise HTTPException(502, f"Erreur Stripe : {str(e)}")

    tickets_res = await db.execute(select(Ticket).where(Ticket.pnr_id == pnr.id))
    tickets = tickets_res.scalars().all()
    for t in tickets:
        t.status = TicketStatus.REFUNDED.value if quote.total_refundable > 0 else TicketStatus.VOID.value
        t.voided_at = datetime.now(timezone.utc)

    pnr.status = PNRStatus.CANCELLED.value
    pnr.cancelled_at = datetime.now(timezone.utc)
    pnr.cancellation_reason = "Annulation et remboursement client"

    await release_inventory_async(pnr.id, db)
    await db.commit()

    from core.redis_client import get_redis, RedisKeys
    redis = await get_redis()
    await redis.delete(RedisKeys.pnr_hold(pnr_code.upper()))

    return {
        "pnr_code": pnr_code.upper(),
        "status": "CANCELLED",
        "refund_amount": quote.total_refundable,
        "currency": quote.currency,
        "stripe_refund_id": stripe_refund_id,
        "message": (
            f"Remboursement de {quote.total_refundable:,.0f} {quote.currency} initie"
            if quote.total_refundable > 0
            else "PNR annule sans remboursement (tarif non remboursable)"
        ),
    }


# ── After-Sales : Exchange ────────────────────────────────────────────────────

async def calculate_exchange_quote(pnr_code: str, new_flight_ids: list, db: AsyncSession) -> dict:
    """Calcule le devis d echange de vol pour un PNR."""
    from schemas.pss import ExchangeQuoteOut, ExchangeLineItem

    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")
    if pnr.status in (PNRStatus.CANCELLED.value, PNRStatus.EXPIRED.value):
        raise HTTPException(400, f"PNR {pnr.status} - echange impossible")

    items_res = await db.execute(select(BookingItem).where(BookingItem.pnr_id == pnr.id))
    all_items = items_res.scalars().all()

    segments_by_idx: dict = {}
    for item in all_items:
        segments_by_idx.setdefault(item.segment_index, []).append(item)

    if len(new_flight_ids) != len(segments_by_idx):
        raise HTTPException(
            400,
            f"Nombre de nouveaux vols ({len(new_flight_ids)}) != segments PNR ({len(segments_by_idx)})"
        )

    cabin_val = pnr.cabin_class.value if hasattr(pnr.cabin_class, "value") else str(pnr.cabin_class)
    avail_attr, price_attr = _CABIN_MAP[cabin_val]
    now = datetime.now(timezone.utc)

    lines = []
    conditions = []
    total_fare_diff = 0.0
    total_fees = 0.0
    fr_cache: dict = {}

    for seg_idx, new_flight_id in enumerate(new_flight_ids):
        seg_items = segments_by_idx.get(seg_idx, [])
        if not seg_items:
            continue

        old_item = seg_items[0]
        old_fl_res = await db.execute(select(Flight).where(Flight.id == old_item.flight_id))
        old_flight = old_fl_res.scalar_one_or_none()

        new_fl_res = await db.execute(select(Flight).where(Flight.id == new_flight_id))
        new_flight = new_fl_res.scalar_one_or_none()
        if not new_flight:
            raise HTTPException(404, f"Vol {new_flight_id} introuvable")

        new_avail = int(getattr(new_flight, avail_attr, 0) or 0)
        if new_avail < len(seg_items):
            raise HTTPException(409, f"Places insuffisantes sur {new_flight.flight_number}")

        old_fare_per_pax = float(old_item.fare_amount)
        new_fare_per_pax = float(getattr(new_flight, price_attr, 0) or 0)
        fare_diff_per_pax = new_fare_per_pax - old_fare_per_pax

        airline = old_flight.airline_code if old_flight else new_flight.airline_code
        fr_key = (airline, cabin_val)
        if fr_key not in fr_cache:
            fr_q = await db.execute(
                select(FareRule).where(FareRule.airline_code == airline, FareRule.cabin_class == cabin_val)
            )
            best = None
            for fr in fr_q.scalars().all():
                if best is None or _PRIORITY.get(fr.fare_class, 99) < _PRIORITY.get(best.fare_class, 99):
                    best = fr
            fr_cache[fr_key] = best

        fr = fr_cache[fr_key]
        if fr is None or not fr.changeable:
            if fr and not fr.changeable:
                raise HTTPException(400, f"Segment {seg_idx+1} : tarif {fr.name} non modifiable")
            change_fee = 0.0
        else:
            dep = old_item.departure_time
            if dep.tzinfo is None:
                dep = dep.replace(tzinfo=timezone.utc)
            after_dep = now >= dep
            change_fee = float(fr.change_fee_after_dept if after_dep else fr.change_fee_before_dept)
            if after_dep:
                conditions.append(f"Segment {seg_idx+1} : changement apres depart - penalite maximale")

        total_for_seg = (fare_diff_per_pax * len(seg_items)) + change_fee
        total_fare_diff += fare_diff_per_pax * len(seg_items)
        total_fees += change_fee

        lines.append(ExchangeLineItem(
            segment_index=seg_idx,
            old_flight=f"{old_flight.flight_number} ({old_item.origin}->{old_item.destination})" if old_flight else "N/A",
            new_flight=f"{new_flight.flight_number} ({new_flight.origin}->{new_flight.destination})",
            old_fare=old_fare_per_pax,
            new_fare=new_fare_per_pax,
            fare_difference=fare_diff_per_pax,
            change_fee=change_fee,
            total_cost_for_segment=round(total_for_seg, 2),
        ))

    total_grand = total_fare_diff + total_fees
    total_due = max(0.0, round(total_grand, 2))
    total_refund = max(0.0, round(-total_grand, 2)) if total_grand < 0 else 0.0

    return ExchangeQuoteOut(
        pnr_code=pnr_code.upper(),
        currency=pnr.currency,
        total_fare_difference=round(total_fare_diff, 2),
        total_change_fees=round(total_fees, 2),
        total_amount_due=total_due,
        total_refund_due=total_refund,
        lines=lines,
        conditions=conditions,
        requires_payment=total_due > 0,
    )


async def execute_exchange(pnr_code: str, new_flight_ids: list, db: AsyncSession) -> dict:
    """Execute l echange de vol apres validation du devis."""
    quote = await calculate_exchange_quote(pnr_code, new_flight_ids, db)

    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()

    cabin_val = pnr.cabin_class.value if hasattr(pnr.cabin_class, "value") else str(pnr.cabin_class)
    avail_attr, price_attr = _CABIN_MAP[cabin_val]

    items_res = await db.execute(select(BookingItem).where(BookingItem.pnr_id == pnr.id))
    all_items = items_res.scalars().all()

    segments_by_idx: dict = {}
    for item in all_items:
        segments_by_idx.setdefault(item.segment_index, []).append(item)

    for seg_idx, new_flight_id in enumerate(new_flight_ids):
        seg_items = segments_by_idx.get(seg_idx, [])

        # SELECT FOR UPDATE: Verrouille le nouveau vol pour sécuriser la prise de place
        new_fl_res = await db.execute(
            select(Flight).where(Flight.id == new_flight_id).with_for_update()
        )
        new_flight = new_fl_res.scalar_one_or_none()
        new_fare = float(getattr(new_flight, price_attr, 0) or 0)

        # SELECT FOR UPDATE: Verrouille l'ancien vol pour sécuriser la remise en stock
        old_fl_res = await db.execute(
            select(Flight).where(Flight.id == seg_items[0].flight_id).with_for_update()
        )
        old_flight = old_fl_res.scalar_one_or_none()
        if old_flight:
            old_avail = int(getattr(old_flight, avail_attr, 0) or 0)
            setattr(old_flight, avail_attr, old_avail + len(seg_items))

        new_avail = int(getattr(new_flight, avail_attr, 0) or 0)
        setattr(new_flight, avail_attr, new_avail - len(seg_items))

        for item in seg_items:
            pax_res = await db.execute(select(Passenger).where(Passenger.id == item.passenger_id))
            pax = pax_res.scalar_one_or_none()
            ptype = pax.passenger_type.value if pax and hasattr(pax.passenger_type, "value") else (pax.passenger_type if pax else "ADT")

            if ptype == "INF":
                fare = 52000.0
            elif ptype == "CHD":
                fare = round(new_fare * 0.67, 2)
            else:
                fare = new_fare
            tax = round(fare * 0.12, 2)

            item.flight_id = new_flight_id
            item.origin = new_flight.origin.upper()
            item.destination = new_flight.destination.upper()
            item.departure_time = new_flight.departure_time
            item.arrival_time = new_flight.arrival_time
            item.fare_amount = fare
            item.tax_amount = tax
            item.total_amount = round(fare + tax, 2)

    all_res = await db.execute(select(BookingItem).where(BookingItem.pnr_id == pnr.id))
    all_upd = all_res.scalars().all()
    new_base = sum(float(i.fare_amount) for i in all_upd)
    new_tax = sum(float(i.tax_amount) for i in all_upd)
    pnr.base_amount = round(new_base, 2)
    pnr.tax_amount = round(new_tax, 2)
    pnr.total_amount = round(new_base + new_tax, 2)
    pnr.updated_at = datetime.now(timezone.utc)

    await db.commit()

    payload = {
        "pnr_code": pnr_code.upper(),
        "status": "EXCHANGED",
        "new_total_amount": pnr.total_amount,
        "currency": pnr.currency,
        "amount_due": quote.total_amount_due,
        "refund_due": quote.total_refund_due,
        "payment_intent_id": None,
        "message": "Echange effectue avec succes.",
    }

    if quote.total_amount_due > 0:
        intent = stripe.PaymentIntent.create(
            amount=int(round(quote.total_amount_due)),
            currency=pnr.currency.lower(),
            metadata={"pnr": pnr_code.upper(), "type": "exchange_supplement"},
            automatic_payment_methods={"enabled": True, "allow_redirects": "never"},
        )
        payload["payment_intent_id"] = intent.id
        payload["client_secret"] = intent.client_secret
        payload["message"] = f"Echange effectue. Supplement de {quote.total_amount_due:,.0f} {pnr.currency} a payer."

    return payload
