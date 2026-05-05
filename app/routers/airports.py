from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional

from core.database import get_db
from core.security import get_current_user
from models.user import User
from models.pss import Airport
from schemas.pss import AirportOut

router = APIRouter(prefix="/airports", tags=["Airports"])


@router.get("", response_model=list[AirportOut], summary="Lister les aéroports")
async def list_airports(
    country: Optional[str] = None,
    city: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne la liste des aéroports disponibles dans le système.
    Possibilité de filtrer par pays ou par ville.
    """
    query = select(Airport)
    if country:
        query = query.where(Airport.country == country.upper())
    if city:
        query = query.where(Airport.city.ilike(f"%{city}%"))
    
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/{iata_code}", response_model=AirportOut, summary="Détails d'un aéroport")
async def get_airport(
    iata_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne les informations détaillées d'un aéroport via son code IATA (3 lettres).
    """
    result = await db.execute(select(Airport).where(Airport.iata_code == iata_code.upper()))
    airport = result.scalar_one_or_none()
    
    if not airport:
        raise HTTPException(status_code=404, detail="Aéroport introuvable")
    
    return airport
