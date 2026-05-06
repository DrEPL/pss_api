import json
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, timedelta, timezone

from core.database import get_db
from core.security import get_current_user
from core.redis_client import get_redis, RedisKeys
from models.user import User
from models.pss import PNR, BookingItem, Passenger, Flight, Seat, CabinClass
from schemas.pss import SeatAssignRequest
from schemas.responses import StandardResponse

router = APIRouter(prefix="/seats", tags=["Seats"])

SEAT_LOCK_TTL = 900  # 15 min lock while user selects seat


@router.patch(
    "/assign",
    summary="Assigner un siège à un passager",
    response_model=StandardResponse[dict],
    response_description="Confirmation de l'assignation temporaire du siège (Lock Redis)",
    responses={
        404: {"description": "PNR introuvable ou passager non trouvé pour ce vol"},
        409: {"description": "Siège déjà réservé et verrouillé par une autre session"},
    },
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

    # Vérifier que le siège existe dans la DB pour ce vol/classe
    seat_result = await db.execute(
        select(Seat).where(
            Seat.flight_id == booking_item.flight_id,
            Seat.seat_number == req.seat_number,
            Seat.cabin_class == booking_item.cabin_class,
        )
    )
    seat = seat_result.scalar_one_or_none()
    if not seat:
        raise HTTPException(404, f"Siège {req.seat_number} introuvable pour ce vol/classe")

    if seat.status == "OCCUPIED":
        raise HTTPException(409, f"Le siège {req.seat_number} est définitivement occupé")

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
                    f"Le siège {req.seat_number} est déjà réservé par un autre voyageur",
                )

    return StandardResponse(
        success=True,
        message=f"Siège {req.seat_number} réservé temporairement",
        data={
            "pnr": req.pnr,
            "passenger_id": req.passenger_id,
            "segment_index": req.segment_index,
            "seat_number": req.seat_number,
            "locked_until": (datetime.now(timezone.utc) + timedelta(seconds=SEAT_LOCK_TTL)).isoformat(),
            "status": "LOCKED",
        }
    )


@router.get(
    "/{flight_id}/map",
    summary="Plan de cabine dynamique d'un vol",
    response_model=StandardResponse[dict],
    response_description="Plan de cabine avec l'état réel de chaque siège (AVAILABLE, LOCKED, OCCUPIED, BLOCKED)",
    responses={
        404: {"description": "Vol introuvable ou sièges non encore générés"},
    },
)
async def get_seat_map(
    flight_id: int,
    cabin_class: str = "Economy",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne le plan de cabine **réel** d'un vol à partir de la table `seats`.

    - Les sièges sont générés automatiquement via `generate_seats_for_flight()`
      lors du seed ou via l'endpoint admin.
    - Les verrous Redis sont superposés en temps réel (`LOCKED`).
    - Statuts possibles : `AVAILABLE`, `LOCKED`, `OCCUPIED`, `BLOCKED`.
    """
    # Vérifier que le vol existe
    flight_result = await db.execute(select(Flight).where(Flight.id == flight_id))
    flight = flight_result.scalar_one_or_none()
    if not flight:
        raise HTTPException(404, "Vol introuvable")

    # Valider la cabin_class
    try:
        cabin_enum = CabinClass(cabin_class)
    except ValueError:
        raise HTTPException(400, f"Classe cabine invalide : {cabin_class}. Valeurs : Economy, PremiumEconomy, Business, First")

    # Récupérer les sièges depuis la base de données
    seats_result = await db.execute(
        select(Seat).where(
            Seat.flight_id == flight_id,
            Seat.cabin_class == cabin_enum.value,
        ).order_by(Seat.row_number, Seat.seat_letter)
    )
    seats = seats_result.scalars().all()

    if not seats:
        raise HTTPException(
            404,
            f"Aucun siège trouvé pour le vol {flight_id} en classe {cabin_class}. "
            "Appelez POST /admin/flights/{flight_id}/generate-seats pour initialiser le plan.",
        )

    # Superposer les verrous Redis en temps réel
    redis = await get_redis()
    seat_list = []
    for seat in seats:
        status = seat.status  # valeur DB : AVAILABLE / OCCUPIED / BLOCKED

        if status == "AVAILABLE":
            # Vérifier si un verrou Redis actif existe
            key = RedisKeys.seat_lock(flight_id, seat.seat_number)
            lock = await redis.get(key)
            if lock:
                status = "LOCKED"

        seat_list.append({
            "seat_number": seat.seat_number,
            "row_number": seat.row_number,
            "seat_letter": seat.seat_letter,
            "cabin_class": seat.cabin_class,
            "is_window": seat.is_window,
            "is_aisle": seat.is_aisle,
            "is_middle": seat.is_middle,
            "is_extra_legroom": seat.is_extra_legroom,
            "is_blocked": seat.is_blocked,
            "status": status,
        })

    total = len(seat_list)
    available = sum(1 for s in seat_list if s["status"] == "AVAILABLE")
    locked = sum(1 for s in seat_list if s["status"] == "LOCKED")
    occupied = sum(1 for s in seat_list if s["status"] == "OCCUPIED")

    return StandardResponse(
        success=True,
        message="Plan de cabine récupéré avec succès",
        data={
            "flight_id": flight_id,
            "flight_number": flight.flight_number,
            "cabin_class": cabin_class,
            "summary": {
                "total_seats": total,
                "available": available,
                "locked": locked,
                "occupied": occupied,
            },
            "seats": seat_list,
        },
        meta={
            "total_seats": total,
            "available": available,
            "locked": locked,
            "occupied": occupied
        }
    )


@router.post(
    "/admin/flights/{flight_id}/generate-seats",
    summary="[Admin] Générer le plan de sièges d'un vol",
    response_model=StandardResponse[dict],
    response_description="Nombre de sièges générés",
    responses={
        404: {"description": "Vol introuvable"},
        403: {"description": "Accès réservé aux administrateurs"},
    },
)
async def generate_seats(
    flight_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Génère (ou régénère) le plan de sièges d'un vol à partir de la configuration
    de l'avion associé. Appelle la fonction SQL `generate_seats_for_flight()`.

    **Idempotent** : supprime et recrée les sièges existants.
    ⚠️ Réservé aux administrateurs.
    """
    if not current_user.is_admin:
        raise HTTPException(403, "Accès réservé aux administrateurs")

    flight_result = await db.execute(select(Flight).where(Flight.id == flight_id))
    flight = flight_result.scalar_one_or_none()
    if not flight:
        raise HTTPException(404, "Vol introuvable")

    from sqlalchemy import text
    result = await db.execute(text("SELECT generate_seats_for_flight(:fid)"), {"fid": flight_id})
    count = result.scalar()
    await db.commit()

    return StandardResponse(
        success=True,
        message=f"{count} sièges générés pour le vol {flight.flight_number}",
        data={
            "flight_id": flight_id,
            "flight_number": flight.flight_number,
            "seats_generated": count,
        }
    )
