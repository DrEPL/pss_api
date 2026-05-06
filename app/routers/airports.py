from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional

from core.database import get_db
from core.security import get_current_user
from models.user import User
from models.pss import Airport
from schemas.pss import AirportOut
from schemas.responses import StandardResponse

router = APIRouter(prefix="/airports", tags=["Airports"])


@router.get("", response_model=StandardResponse[list[AirportOut]], summary="Lister les aéroports", response_description="Liste de tous les aéroports correspondants")
async def list_airports(
    country: Optional[str] = None,
    city: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne la liste des aéroports disponibles dans le système.
    
    - **country**: (Optionnel) Filtre par code pays ISO 3166-1 alpha-2 (ex: FR, US)
    - **city**: (Optionnel) Filtre par nom de ville partiel ou complet (insensible à la casse)
    """
    query = select(Airport)
    if country:
        query = query.where(Airport.country == country.upper())
    if city:
        query = query.where(Airport.city.ilike(f"%{city}%"))
    
    result = await db.execute(query)
    data = result.scalars().all()
    return StandardResponse(
        success=True, 
        message="Aéroports récupérés", 
        data=data, 
        meta={"count": len(data), "filters": {"country": country, "city": city}}
    )


@router.get(
    "/{iata_code}", 
    response_model=StandardResponse[AirportOut], 
    summary="Détails d'un aéroport",
    response_description="Les informations complètes de l'aéroport",
    responses={
        404: {"description": "Aéroport introuvable. Le code IATA n'existe pas dans la base de données."}
    }
)
async def get_airport(
    iata_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne les informations détaillées d'un aéroport via son code IATA à 3 lettres.
    
    - **iata_code**: Code IATA de l'aéroport (ex: CDG, JFK, LHR). Insensible à la casse.
    """
    result = await db.execute(select(Airport).where(Airport.iata_code == iata_code.upper()))
    airport = result.scalar_one_or_none()
    
    if not airport:
        raise HTTPException(status_code=404, detail="Aéroport introuvable")
    
    return StandardResponse(success=True, message="Aéroport trouvé", data=airport)
