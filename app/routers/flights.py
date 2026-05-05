from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from datetime import datetime

from core.database import get_db
from core.security import get_current_user
from models.user import User
from models.pss import Flight, CabinClass
from schemas.pss import FlightSearchParams, FlightOut

router = APIRouter(prefix="/flights", tags=["Flights"])


@router.get(
    "/search", 
    response_model=list[FlightOut], 
    summary="Recherche de vols",
    response_description="Une liste des vols disponibles correspondant aux critères de recherche"
)
async def search_flights(
    params: FlightSearchParams = Depends(),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Recherche des vols disponibles selon l'origine, destination, date et classe cabine.
    Retourne une liste de vols avec disponibilité restante et tarifs calculés dynamiquement.
    
    Les tarifs des enfants sont calculés à 67% du tarif adulte, et ceux des bébés (INF) sont fixes.

    **Exemple**: `GET /flights/search?origin=CDG&destination=JFK&date=2026-07-01&cabin_class=Economy&adults=2`
    """
    query = select(Flight).options(
        joinedload(Flight.origin_airport),
        joinedload(Flight.destination_airport),
        joinedload(Flight.aircraft)
    ).where(
        Flight.origin == params.origin.upper(),
        Flight.destination == params.destination.upper(),
        Flight.departure_time >= datetime.combine(params.date, datetime.min.time()),
        Flight.departure_time < datetime.combine(params.date, datetime.max.time()),
        Flight.status == "SCHEDULED",
    )
    result = await db.execute(query)
    flights = result.scalars().all()

    if not flights:
        return []

    paid_pax = params.adults + params.children

    output = []
    for f in flights:
        available = _get_available(f, params.cabin_class.value)
        if available < paid_pax:
            continue  # skip flights without enough seats

        price_adult = _get_price(f, params.cabin_class.value)
        price_child = round(price_adult * 0.67, 2)
        price_infant = 80.0
        duration = int((f.arrival_time - f.departure_time).total_seconds() / 60)

        output.append(FlightOut(
            id=f.id,
            flight_number=f.flight_number,
            airline_code=f.airline_code,
            origin=f.origin,
            destination=f.destination,
            departure_time=f.departure_time,
            arrival_time=f.arrival_time,
            duration_minutes=duration,
            cabin_class=params.cabin_class.value,
            available_seats=available,
            price_per_adult=price_adult,
            price_per_child=price_child,
            price_per_infant=price_infant,
            currency="EUR",
            status=f.status,
            origin_airport=f.origin_airport,
            destination_airport=f.destination_airport,
            aircraft=f.aircraft
        ))

    return output


def _get_available(flight: Flight, cabin: str) -> int:
    return {
        "Economy": flight.eco_available,
        "PremiumEconomy": flight.eco_available,
        "Business": flight.biz_available,
        "First": flight.first_available,
    }.get(cabin, 0)


def _get_price(flight: Flight, cabin: str) -> float:
    return float({
        "Economy": flight.eco_base_price,
        "PremiumEconomy": flight.eco_base_price,
        "Business": flight.biz_base_price,
        "First": flight.first_base_price,
    }.get(cabin, 0))
