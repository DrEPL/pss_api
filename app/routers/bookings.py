from fastapi import APIRouter, Depends, HTTPException, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from datetime import datetime, timezone

from core.database import get_db
from core.security import get_current_user
from core.redis_client import get_redis, RedisKeys
from models.user import User
from models.pss import PNR, Passenger, BookingItem, PNRStatus
from schemas.pss import BookingCreate, BookingOut, BookingItemOut, PassengerOut, PassengerUpdate
from schemas.responses import StandardResponse
from services.pss_service import create_booking

router = APIRouter(prefix="/bookings", tags=["Bookings"])


# ── Helper : construit un BookingOut complet ──────────────────────────────────

async def _build_booking_out(pnr: PNR, db: AsyncSession) -> BookingOut:
    """
    Charge passagers et segments depuis la DB, puis construit le schéma de réponse.
    Les segments sont dédupliqués par (segment_index, flight_id) pour ne retourner
    qu'un résumé par vol (et non un par passager × vol).
    """
    pax_result = await db.execute(select(Passenger).where(Passenger.pnr_id == pnr.id))
    passengers = pax_result.scalars().all()

    items_result = await db.execute(
        select(BookingItem)
        .where(BookingItem.pnr_id == pnr.id)
        .order_by(BookingItem.segment_index, BookingItem.id)
    )
    all_items = items_result.scalars().all()

    # Dédupliquer : un seul résumé par segment (prend le premier passager ADT/CHD)
    seen: set[tuple] = set()
    segment_summaries: list[BookingItemOut] = []
    for item in all_items:
        key = (item.segment_index, item.flight_id)
        if key not in seen:
            seen.add(key)
            segment_summaries.append(BookingItemOut.model_validate(item))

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
        segments=segment_summaries,
        created_at=pnr.created_at,
    )


# ── Endpoints ─────────────────────────────────────────────────────────────────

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

    output = [await _build_booking_out(pnr, db) for pnr in pnrs]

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
    response_description="Le PNR créé avec son statut initial, la liste des passagers et les segments réservés",
    responses={
        400: {"description": "Données invalides ou non-respect de l'idempotence"},
        404: {"description": "Vol ou classe cabine introuvable"},
        409: {"description": "Nombre de sièges insuffisant pour créer la réservation"},
        422: {"description": "Erreur de validation des segments (RT/MC) ou des passagers"}
    }
)
async def create_booking_endpoint(
    booking_data: BookingCreate,
    idempotency_key: Optional[str] = Header(
        None,
        alias="Idempotency-Key",
        description="Clé d'idempotence pour éviter les doubles réservations."
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Crée un nouveau PNR (Passenger Name Record) en statut **HELD**.

    - Vérifie la disponibilité des vols dans la cabine demandée
    - Valide la structure des segments selon le `type_trip` (OW/RT/MC)
    - Crée les passagers associés
    - Génère un code PNR unique (IATA-style 6 caractères)
    - Pose un verrou temporaire Redis (TTL configurable, défaut 12h)
    - Utilise les **mêmes FareRule** que la recherche pour la cohérence des prix

    **Exemples par type de voyage :**

    OW (Aller simple — 1 segment) :
    ```json
    {"type_trip": "OW", "segments": [{"flight_id": 1, "origin": "ADD", "destination": "DXB"}],
     "passengers": [{"first_name": "Alice", "last_name": "Dupont", "passenger_type": "ADT", "date_of_birth": "1985-05-14"}],
     "cabin_class": "Economy"}
    ```

    RT (Aller-Retour — 2 segments) :
    ```json
    {"type_trip": "RT",
     "segments": [{"flight_id": 1, "origin": "ADD", "destination": "DXB"}, {"flight_id": 2, "origin": "DXB", "destination": "ADD"}],
     "passengers": [{"first_name": "Alice", "last_name": "Dupont", "passenger_type": "ADT", "date_of_birth": "1985-05-14"}],
     "cabin_class": "Business"}
    ```

    MC (Multi-City — ≥2 segments enchaînés) :
    ```json
    {"type_trip": "MC",
     "segments": [{"flight_id": 1, "origin": "ADD", "destination": "DXB"}, {"flight_id": 3, "origin": "DXB", "destination": "LHR"}],
     "passengers": [{"first_name": "Alice", "last_name": "Dupont", "passenger_type": "ADT", "date_of_birth": "1985-05-14"}],
     "cabin_class": "Economy"}
    ```
    """
    if idempotency_key:
        booking_data.idempotency_key = idempotency_key

    pnr = await create_booking(booking_data, str(current_user.id), db)
    data = await _build_booking_out(pnr, db)

    return StandardResponse(success=True, message="Réservation créée avec succès", data=data)


@router.get(
    "/{pnr_code}",
    response_model=StandardResponse[BookingOut],
    summary="Récupérer un PNR",
    response_description="Les détails complets du PNR, y compris ses segments et passagers",
    responses={
        404: {"description": "Aucun PNR trouvé avec ce code."}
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

    data = await _build_booking_out(pnr, db)
    return StandardResponse(success=True, message="Réservation récupérée", data=data)


@router.delete(
    "/{pnr_code}",
    response_model=StandardResponse,
    status_code=200,
    summary="Annuler un PNR",
    responses={
        400: {"description": "Un PNR dont les billets sont émis (TICKETED) ne peut pas être annulé."},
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

    - Libère immédiatement les verrous posés dans Redis pour libérer l'inventaire.
    - Met à jour le statut du PNR à `CANCELLED`.
    - Les PNRs au statut `TICKETED` doivent suivre un flux d'annulation spécifique.
    """
    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")
    if pnr.status == PNRStatus.TICKETED.value:
        raise HTTPException(400, "Un PNR TICKETED ne peut être annulé directement")

    pnr.status = PNRStatus.CANCELLED.value
    pnr.cancelled_at = datetime.now(timezone.utc)
    pnr.cancellation_reason = "Annulation manuelle"
    
    # Release inventory
    from services.pss_service import release_inventory_async
    await release_inventory_async(pnr.id, db)
    
    await db.commit()

    redis = await get_redis()
    await redis.delete(RedisKeys.pnr_hold(pnr_code.upper()))

    return StandardResponse(success=True, message="Réservation annulée avec succès")


@router.patch(
    "/{pnr_code}/passengers/{passenger_id}",
    response_model=StandardResponse[PassengerOut],
    summary="Modifier les informations d'un passager",
    response_description="Les détails du passager mis à jour",
    responses={
        404: {"description": "PNR ou passager introuvable."}
    }
)
async def update_passenger(
    pnr_code: str,
    passenger_id: int,
    pax_data: PassengerUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Permet de mettre à jour les informations APIS (nom, passeport, etc.) d'un passager.
    Le type de passager (ADT, CHD, INF) ne peut pas être modifié.
    """
    # Verify PNR
    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")

    # Verify Passenger
    pax_res = await db.execute(
        select(Passenger).where(Passenger.id == passenger_id, Passenger.pnr_id == pnr.id)
    )
    pax = pax_res.scalar_one_or_none()
    if not pax:
        raise HTTPException(404, "Passager introuvable pour ce PNR")
    
    # Update fields
    update_data = pax_data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        if key == 'date_of_birth' and value is not None:
            # model uses DateTime
            setattr(pax, key, datetime.combine(value, datetime.min.time()))
        else:
            setattr(pax, key, value)
            
    pax.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(pax)
    
    return StandardResponse(
        success=True, 
        message="Informations du passager mises à jour avec succès", 
        data=PassengerOut.model_validate(pax)
    )
