import random
import string
from datetime import datetime, timedelta, timezone
from typing import Optional
import json
import stripe
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from fastapi import HTTPException

from core.config import settings
from core.redis_client import get_redis, RedisKeys
from models.pss import (
    PNR, Passenger, BookingItem, Payment, Ticket,
    Flight, PNRStatus, PaymentStatus, TicketStatus, BookingStatus
)
from schemas.pss import BookingCreate, PaymentInitRequest

stripe.api_key = settings.stripe_secret_key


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
    1. Validate flights & availability
    2. Create PNR with HELD status
    3. Create passengers
    4. Create booking_items (one per passenger × segment)
    5. Set Redis HOLD with TTL
    """
    # 1. Validate each flight segment has availability
    flights = []
    for seg in booking_data.segments:
        result = await db.execute(select(Flight).where(Flight.id == seg.flight_id))
        flight = result.scalar_one_or_none()
        if not flight:
            raise HTTPException(404, f"Vol {seg.flight_id} introuvable")

        adults = sum(1 for p in booking_data.passengers if p.passenger_type.value == "ADT")
        children = sum(1 for p in booking_data.passengers if p.passenger_type.value == "CHD")
        paid_pax = adults + children

        available = _get_available(flight, booking_data.cabin_class.value)
        if available < paid_pax:
            raise HTTPException(409, f"Places insuffisantes sur le vol {flight.flight_number}")
        flights.append(flight)

    # 2. Calculate pricing
    total_base, total_tax = _calculate_pricing(booking_data, flights)

    # 3. Generate unique PNR code
    pnr_code = generate_pnr_code()
    while True:
        exists = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code))
        if not exists.scalar_one_or_none():
            break
        pnr_code = generate_pnr_code()

    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.hold_ttl_hours)

    # 4. Create PNR
    pnr = PNR(
        pnr_code=pnr_code,
        user_id=user_id,
        type_trip=booking_data.type_trip.value,
        status=PNRStatus.HELD.value,
        cabin_class=booking_data.cabin_class.value,
        currency=booking_data.currency,
        base_amount=total_base,
        tax_amount=total_tax,
        total_amount=total_base + total_tax,
        hold_expires_at=expires_at,
    )
    db.add(pnr)
    await db.flush()  # get pnr.id without committing

    # 5. Create passengers
    pax_map = {}  # temp index → DB id (for INF association)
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

    # Resolve INF → ADT links
    for idx, pax_data in enumerate(booking_data.passengers):
        if pax_data.passenger_type.value == "INF" and pax_data.associated_adult_id is not None:
            adult_db_idx = pax_data.associated_adult_id - 1  # 1-indexed in request
            if adult_db_idx in pax_map:
                pax_map[idx].associated_adult_id = pax_map[adult_db_idx].id

    # 6. Create booking items (segment × passenger, INF excluded from seating)
    for seg_idx, (seg, flight) in enumerate(zip(booking_data.segments, flights)):
        base_price = _get_base_price(flight, booking_data.cabin_class.value)
        for pax_idx, pax_data in enumerate(booking_data.passengers):
            if pax_data.passenger_type.value == "INF":
                fare = 80.00  # flat infant fee
            elif pax_data.passenger_type.value == "CHD":
                fare = round(base_price * 0.67, 2)
            else:
                fare = base_price
            tax = round(fare * 0.12, 2)

            item = BookingItem(
                pnr_id=pnr.id,
                passenger_id=pax_map[pax_idx].id,
                flight_id=flight.id,
                segment_index=seg_idx,
                cabin_class=booking_data.cabin_class.value,
                fare_class="Y",
                origin=seg.origin,
                destination=seg.destination,
                departure_time=flight.departure_time,
                arrival_time=flight.arrival_time,
                fare_amount=fare,
                tax_amount=tax,
                total_amount=fare + tax,
                status=BookingStatus.HELD.value,
            )
            db.add(item)

    await db.commit()
    await db.refresh(pnr)

    # 7. Set Redis HOLD with TTL
    redis = await get_redis()
    ttl_seconds = settings.hold_ttl_hours * 3600
    await redis.setex(
        RedisKeys.pnr_hold(pnr_code),
        ttl_seconds,
        json.dumps({"pnr_code": pnr_code, "status": "HELD", "user_id": user_id}),
    )

    return pnr


def _get_available(flight: Flight, cabin_class: str) -> int:
    mapping = {"Economy": flight.eco_available, "PremiumEconomy": flight.eco_available,
               "Business": flight.biz_available, "First": flight.first_available}
    return mapping.get(cabin_class, 0)


def _get_base_price(flight: Flight, cabin_class: str) -> float:
    mapping = {"Economy": float(flight.eco_base_price), "PremiumEconomy": float(flight.eco_base_price),
               "Business": float(flight.biz_base_price), "First": float(flight.first_base_price)}
    return mapping.get(cabin_class, 0.0)


def _calculate_pricing(booking_data: BookingCreate, flights: list[Flight]):
    total_base = 0.0
    for flight in flights:
        base = _get_base_price(flight, booking_data.cabin_class.value)
        for pax in booking_data.passengers:
            if pax.passenger_type.value == "ADT":
                total_base += base
            elif pax.passenger_type.value == "CHD":
                total_base += base * 0.67
            else:  # INF
                total_base += 80.0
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

    # Idempotency check
    if pmt.idempotency_key:
        existing = await db.execute(
            select(Payment).where(Payment.idempotency_key == pmt.idempotency_key)
        )
        if existing.scalar_one_or_none():
            raise HTTPException(409, "Clé d'idempotence déjà utilisée")

    # Create Stripe payment intent (sandbox)
    try:
        intent = stripe.PaymentIntent.create(
            amount=int(pmt.amount * 100),
            currency=pmt.currency.lower(),
            metadata={"pnr": pmt.pnr},
            idempotency_key=pmt.idempotency_key,
        )
        intent_id = intent.id
        client_secret = intent.client_secret
    except stripe.error.StripeError as e:
        # In sandbox/dev, create a mock intent
        intent_id = f"pi_mock_{pnr.pnr_code}_{int(datetime.utcnow().timestamp())}"
        client_secret = f"secret_{intent_id}"

    payment = Payment(
        pnr_id=pnr.id,
        payment_provider="stripe",
        provider_intent_id=intent_id,
        idempotency_key=pmt.idempotency_key,
        amount=pmt.amount,
        currency=pmt.currency,
        payment_method=pmt.payment_method,
        status=PaymentStatus.PENDING.value,
    )
    db.add(payment)
    await db.commit()
    await db.refresh(payment)

    # Cache client_secret in Redis
    redis = await get_redis()
    await redis.setex(
        RedisKeys.payment_intent(intent_id),
        3600,
        json.dumps({"pnr": pmt.pnr, "client_secret": client_secret}),
    )

    payment.provider_payment_id = client_secret  # store for retrieval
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

        # Update booking item status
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
