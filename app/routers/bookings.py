from fastapi import APIRouter, Depends, HTTPException, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional

from core.database import get_db
from core.security import get_current_user
from models.user import User
from models.pss import PNR, Passenger
from schemas.pss import BookingCreate, BookingOut, PassengerOut
from services.pss_service import create_booking

router = APIRouter(prefix="/bookings", tags=["Bookings"])


@router.post("", response_model=BookingOut, status_code=201, summary="Créer un PNR (booking)")
async def create_booking_endpoint(
    booking_data: BookingCreate,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Crée un nouveau PNR (Passenger Name Record) en statut **HELD**.

    - Vérifie la disponibilité des vols
    - Crée les passagers associés
    - Génère un code PNR unique
    - Pose un verrou temporaire Redis (TTL configurable, défaut 12h)

    **Payload exemple :**
    ```json
    {
      "type_trip": "RT",
      "segments": [
        {"flight_id": 1, "origin": "CDG", "destination": "JFK"},
        {"flight_id": 2, "origin": "JFK", "destination": "CDG"}
      ],
      "passengers": [
        {"first_name": "Alice", "last_name": "Dupont", "passenger_type": "ADT", "date_of_birth": "1980-05-14"},
        {"first_name": "Jean", "last_name": "Dupont", "passenger_type": "CHD", "date_of_birth": "2015-09-30"},
        {"first_name": "Marie", "last_name": "Dupont", "passenger_type": "INF", "date_of_birth": "2023-03-01", "associated_adult_id": 1}
      ],
      "cabin_class": "Economy"
    }
    ```
    """
    if idempotency_key:
        booking_data.idempotency_key = idempotency_key

    pnr = await create_booking(booking_data, str(current_user.id), db)

    # Load passengers for response
    pax_result = await db.execute(select(Passenger).where(Passenger.pnr_id == pnr.id))
    passengers = pax_result.scalars().all()

    return BookingOut(
        pnr=pnr.pnr_code,
        status=pnr.status,
        type_trip=pnr.type_trip,
        cabin_class=pnr.cabin_class,
        currency=pnr.currency,
        base_amount=float(pnr.base_amount),
        tax_amount=float(pnr.tax_amount),
        total_amount=float(pnr.total_amount),
        hold_expires_at=pnr.hold_expires_at,
        passengers=[PassengerOut.model_validate(p) for p in passengers],
        created_at=pnr.created_at,
    )


@router.get("/{pnr_code}", summary="Récupérer un PNR")
async def get_booking(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retourne les détails d'un PNR existant."""
    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")

    pax_result = await db.execute(select(Passenger).where(Passenger.pnr_id == pnr.id))
    passengers = pax_result.scalars().all()

    return BookingOut(
        pnr=pnr.pnr_code,
        status=pnr.status,
        type_trip=pnr.type_trip,
        cabin_class=pnr.cabin_class,
        currency=pnr.currency,
        base_amount=float(pnr.base_amount),
        tax_amount=float(pnr.tax_amount),
        total_amount=float(pnr.total_amount),
        hold_expires_at=pnr.hold_expires_at,
        passengers=[PassengerOut.model_validate(p) for p in passengers],
        created_at=pnr.created_at,
    )


@router.delete("/{pnr_code}", status_code=204, summary="Annuler un PNR")
async def cancel_booking(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Annule un PNR en statut HELD ou CONFIRMED. Libère les sièges."""
    from datetime import datetime, timezone
    from core.redis_client import get_redis, RedisKeys
    from models.pss import PNRStatus

    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")
    if pnr.status == PNRStatus.TICKETED.value:
        raise HTTPException(400, "Un PNR TICKETED ne peut être annulé directement")

    pnr.status = PNRStatus.CANCELLED.value
    pnr.cancelled_at = datetime.now(timezone.utc)
    pnr.cancellation_reason = "Annulation manuelle"
    await db.commit()

    redis = await get_redis()
    await redis.delete(RedisKeys.pnr_hold(pnr_code.upper()))
