from fastapi import APIRouter, Depends, HTTPException, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional

from core.database import get_db
from core.security import get_current_user
from models.user import User
from models.pss import PNR, Passenger
from schemas.pss import BookingCreate, BookingOut, PassengerOut
from schemas.responses import StandardResponse
from services.pss_service import create_booking

router = APIRouter(prefix="/bookings", tags=["Bookings"])


@router.get(
    "", 
    response_model=StandardResponse[list[BookingOut]],
    summary="Lister mes réservations",
    response_description="Liste des PNR créés par l'utilisateur connecté"
)
async def list_bookings(
    skip: int = Query(0, ge=0, description="Nombre de résultats à sauter"),
    limit: int = Query(50, ge=1, le=100, description="Nombre maximum de résultats"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne la liste paginée des réservations (PNR) créées par l'utilisateur authentifié.
    
    - **skip**: (Optionnel) Nombre d'enregistrements à ignorer (pagination).
    - **limit**: (Optionnel) Nombre maximum d'enregistrements à retourner (max 100).
    """
    query = (
        select(PNR)
        .where(PNR.user_id == current_user.id)
        .order_by(PNR.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    result = await db.execute(query)
    pnrs = result.scalars().all()
    
    output = []
    for pnr in pnrs:
        pax_result = await db.execute(select(Passenger).where(Passenger.pnr_id == pnr.id))
        passengers = pax_result.scalars().all()
        
        output.append(BookingOut(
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
        ))
    
    return StandardResponse(
        success=True, 
        message="Réservations récupérées", 
        data=output, 
        meta={"count": len(output), "skip": skip, "limit": limit}
    )


@router.post(
    "", 
    response_model=StandardResponse[BookingOut], 
    status_code=201, 
    summary="Créer un PNR (Réservation)",
    response_description="Le PNR créé avec son statut initial et la liste des passagers",
    responses={
        400: {"description": "Données invalides ou non-respect de l'idempotence"},
        404: {"description": "Vol ou classe cabine introuvable"},
        409: {"description": "Nombre de sièges insuffisant pour créer la réservation"}
    }
)
async def create_booking_endpoint(
    booking_data: BookingCreate,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key", description="Clé d'idempotence pour éviter les doubles réservations. Doit être unique par tentative de réservation."),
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

    data = BookingOut(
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
    return StandardResponse(success=True, message="Réservation créée avec succès", data=data)


@router.get(
    "/{pnr_code}", 
    response_model=StandardResponse[BookingOut],
    summary="Récupérer un PNR",
    response_description="Les détails complets du PNR, y compris son statut de paiement et d'expiration",
    responses={
        404: {"description": "Aucun PNR trouvé avec ce code (ex: PNR inexistant ou mal orthographié)."}
    }
)
async def get_booking(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne les détails d'un PNR existant via son code alphanumérique unique (ex: `X9L2Q1`).
    
    - **pnr_code**: Code de réservation (insensible à la casse).
    """
    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")

    pax_result = await db.execute(select(Passenger).where(Passenger.pnr_id == pnr.id))
    passengers = pax_result.scalars().all()

    data = BookingOut(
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
    return StandardResponse(success=True, message="Réservation récupérée", data=data)


@router.delete(
    "/{pnr_code}", 
    response_model=StandardResponse,
    status_code=200, 
    summary="Annuler un PNR",
    responses={
        400: {"description": "Un PNR dont les billets sont émis (TICKETED) ne peut pas être annulé par cette API basique."},
        404: {"description": "PNR introuvable."}
    }
)
async def cancel_booking(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Annule un PNR en statut `HELD` ou `CONFIRMED`.
    
    - Libère immédiatement les verrous posés dans Redis pour libérer l'inventaire des vols.
    - Met à jour le statut du PNR à `CANCELLED`.
    - Les PNRs déjà au statut `TICKETED` doivent suivre un flux d'annulation / remboursement spécifique (non couvert ici).
    """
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

    return StandardResponse(success=True, message="Réservation annulée avec succès")
