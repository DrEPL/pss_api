import json
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, timedelta, timezone

from core.database import get_db
from core.security import get_current_user
from core.redis_client import get_redis, RedisKeys
from core.config import settings
from models.user import User
from models.pss import PNR, BookingItem, Passenger
from schemas.pss import SeatAssignRequest

router = APIRouter(prefix="/seats", tags=["Seats"])

SEAT_LOCK_TTL = 900  # 15 min lock while user selects seat


@router.patch(
    "/assign", 
    summary="Assigner un siège à un passager",
    response_description="Confirmation de l'assignation temporaire du siège (Lock Redis)",
    responses={
        404: {"description": "PNR introuvable ou passager non trouvé pour ce vol"},
        409: {"description": "Siège déjà réservé et verrouillé par une autre session"}
    }
)
async def assign_seat(
    req: SeatAssignRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Assigne (ou réassigne) un siège pour un passager sur un segment donné.
    Utilise un verrou Redis pour éviter les doubles réservations.

    **Payload exemple :**
    ```json
    {"pnr": "ABC123", "passenger_id": 1, "segment_index": 0, "seat_number": "12A"}
    ```
    """
    # Validate PNR
    result = await db.execute(select(PNR).where(PNR.pnr_code == req.pnr.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")

    # Find booking item
    bi_result = await db.execute(
        select(BookingItem).where(
            BookingItem.pnr_id == pnr.id,
            BookingItem.passenger_id == req.passenger_id,
            BookingItem.segment_index == req.segment_index,
        )
    )
    booking_item = bi_result.scalar_one_or_none()
    if not booking_item:
        raise HTTPException(404, "Segment de réservation introuvable pour ce passager")

    # Redis distributed lock on seat
    seat_key = RedisKeys.seat_lock(booking_item.flight_id, req.seat_number)
    redis = await get_redis()

    # Try to acquire seat lock (NX = only set if not exists)
    acquired = await redis.set(
        seat_key,
        json.dumps({"pnr": req.pnr, "passenger_id": req.passenger_id}),
        ex=SEAT_LOCK_TTL,
        nx=True,
    )

    if not acquired:
        # Check if already held by this PNR (allow reassign)
        current = await redis.get(seat_key)
        if current:
            current_data = json.loads(current)
            if current_data.get("pnr") != req.pnr:
                raise HTTPException(
                    409,
                    f"Le siège {req.seat_number} est déjà réservé par un autre voyageur"
                )

    return {
        "pnr": req.pnr,
        "passenger_id": req.passenger_id,
        "segment_index": req.segment_index,
        "seat_number": req.seat_number,
        "locked_until": (datetime.now(timezone.utc) + timedelta(seconds=SEAT_LOCK_TTL)).isoformat(),
        "status": "LOCKED",
        "message": f"Siège {req.seat_number} réservé temporairement",
    }


@router.get(
    "/{flight_id}/map", 
    summary="Plan de cabine d'un vol",
    response_description="Le plan de la cabine avec l'état actuel de chaque siège (AVAILABLE, LOCKED, OCCUPIED)",
    responses={
        404: {"description": "Vol introuvable"}
    }
)
async def get_seat_map(
    flight_id: int,
    cabin_class: str = "Economy",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne le plan de cabine d'un vol avec disponibilité des sièges.
    Les sièges verrouillés par Redis sont marqués LOCKED.
    """
    from models.pss import Flight
    result = await db.execute(select(Flight).where(Flight.id == flight_id))
    flight = result.scalar_one_or_none()
    if not flight:
        raise HTTPException(404, "Vol introuvable")

    # Generate mock seat map (in production: query seats table)
    redis = await get_redis()
    seat_map = _generate_mock_seat_map(flight_id, cabin_class)

    # Check Redis for locked seats
    for seat in seat_map:
        key = RedisKeys.seat_lock(flight_id, seat["seat_number"])
        lock = await redis.get(key)
        if lock:
            seat["status"] = "LOCKED"

    return {
        "flight_id": flight_id,
        "flight_number": flight.flight_number,
        "cabin_class": cabin_class,
        "seats": seat_map,
    }


def _generate_mock_seat_map(flight_id: int, cabin_class: str) -> list[dict]:
    """Generate a mock seat map for demonstration."""
    rows = range(1, 31) if cabin_class == "Economy" else range(1, 8)
    letters = ["A", "B", "C", "D", "E", "F"]
    seats = []
    for row in rows:
        for letter in letters:
            seats.append({
                "seat_number": f"{row}{letter}",
                "row_number": row,
                "seat_letter": letter,
                "cabin_class": cabin_class,
                "is_window": letter in ("A", "F"),
                "is_aisle": letter in ("C", "D"),
                "is_middle": letter in ("B", "E"),
                "is_extra_legroom": row in (1, 14, 15),
                "status": "AVAILABLE",
            })
    return seats
