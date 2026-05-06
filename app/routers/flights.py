from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from datetime import datetime
from typing import Optional

from core.database import get_db
from core.security import get_current_user
from models.user import User
from models.pss import Flight, FareRule, CabinClass
from schemas.pss import FlightSearchParams, FlightOut, CabinOffer
from schemas.responses import StandardResponse

router = APIRouter(prefix="/flights", tags=["Flights"])

# ── Mapping physique : cabin_class_db → (col_available, col_price) ────────────
_CABIN_MAP = {
    "Economy":        ("eco_available",          "eco_base_price"),
    "PremiumEconomy": ("premium_eco_available",  "premium_eco_base_price"),
    "Business":       ("biz_available",          "biz_base_price"),
    "First":          ("first_available",        "first_base_price"),
}

# ── Groupes exposés à l'API client ────────────────────────────────────────────
# cabin_class=Economy  → Economy + PremiumEconomy
# cabin_class=Business → Business + First
# cabin_class absent   → toutes les classes
CABIN_GROUPS = {
    "Economy":  ["Economy", "PremiumEconomy"],
    "Business": ["Business", "First"],
}


@router.get(
    "/search",
    response_model=StandardResponse[list[FlightOut]],
    summary="Recherche de vols",
    response_description="Liste des vols disponibles avec offres tarifaires par groupe de cabine.",
)
async def search_flights(
    params: FlightSearchParams = Depends(),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Recherche des vols disponibles.

    - `cabin_class=Economy`  → offres Economy + PremiumEconomy
    - `cabin_class=Business` → offres Business + First
    - absent                  → toutes les classes disponibles

    **Exemple** :
    `GET /flights/search?origin=ADD&destination=DXB&date=2026-05-07&cabin_class=Business&adults=1`
    """
    # 1. Déterminer les classes physiques à inclure selon le filtre
    if params.cabin_class and params.cabin_class in CABIN_GROUPS:
        active_cabins = CABIN_GROUPS[params.cabin_class]
    else:
        active_cabins = list(_CABIN_MAP.keys())  # toutes

    # 2. Récupérer les vols
    query = (
        select(Flight)
        .options(
            joinedload(Flight.origin_airport),
            joinedload(Flight.destination_airport),
            joinedload(Flight.aircraft),
        )
        .where(
            Flight.origin == params.origin.upper(),
            Flight.destination == params.destination.upper(),
            Flight.departure_time >= datetime.combine(params.date, datetime.min.time()),
            Flight.departure_time < datetime.combine(params.date, datetime.max.time()),
            Flight.status == "SCHEDULED",
        )
    )
    result = await db.execute(query)
    flights = result.scalars().unique().all()

    if not flights:
        return StandardResponse(success=True, message="Aucun vol trouvé", data=[], meta={"count": 0})

    # 3. Charger les fare_rules pour les compagnies & classes actives
    airline_codes = {f.airline_code for f in flights}

    fr_result = await db.execute(
        select(FareRule).where(
            FareRule.airline_code.in_(airline_codes),
            FareRule.cabin_class.in_(active_cabins),
        )
    )
    fare_rules_all = fr_result.scalars().all()

    # Index (airline_code, cabin_class_str) → FareRule
    PRIORITY = {"Y": 0, "J": 0, "W": 0, "F": 0, "Q": 1, "C": 1, "K": 2}
    fare_rule_index: dict[tuple, FareRule] = {}
    for fr in fare_rules_all:
        cabin_key = fr.cabin_class.value if hasattr(fr.cabin_class, "value") else str(fr.cabin_class)
        key = (fr.airline_code, cabin_key)
        existing = fare_rule_index.get(key)
        if existing is None or PRIORITY.get(fr.fare_class, 99) < PRIORITY.get(existing.fare_class, 99):
            fare_rule_index[key] = fr

    # 4. Construire les offres
    paid_pax = params.adults + params.children
    output: list[FlightOut] = []

    for f in flights:
        offers: list[CabinOffer] = []

        for cabin_val in active_cabins:
            avail_attr, price_attr = _CABIN_MAP[cabin_val]
            available = getattr(f, avail_attr, 0) or 0
            base_price = float(getattr(f, price_attr, 0) or 0)

            if available < paid_pax or base_price == 0:
                continue

            fr = fare_rule_index.get((f.airline_code, cabin_val))
            child_discount = float(fr.child_discount_pct) / 100.0 if fr else 0.33
            infant_fee    = float(fr.infant_flat_fee)              if fr else 52000.0

            price_adult = base_price
            price_child = round(base_price * (1 - child_discount), 2)
            price_infant = infant_fee
            total_price  = round(
                params.adults * price_adult
                + params.children * price_child
                + params.infants * price_infant,
                2,
            )

            offers.append(CabinOffer(
                offer_id=f"off_{f.id}_{cabin_val}",
                cabin_class=cabin_val,
                available_seats=available,
                price_per_adult=price_adult,
                price_per_child=price_child,
                price_per_infant=price_infant,
                total_price=total_price,
                currency="XOF",
            ))

        if not offers:
            continue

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
            status=f.status,
            offers=offers,
            origin_airport=f.origin_airport,
            destination_airport=f.destination_airport,
            aircraft=f.aircraft,
        ))

    return StandardResponse(
        success=True,
        message="Vols récupérés avec succès",
        data=output,
        meta={"count": len(output), "cabin_filter": params.cabin_class or "All"},
    )


@router.get(
    "",
    response_model=StandardResponse[list[FlightOut]],
    summary="Lister tous les vols",
    response_description="Liste paginée de tous les vols disponibles avec offres par défaut."
)
async def list_flights(
    skip: int = Query(0, ge=0, description="Nombre de résultats à sauter"),
    limit: int = Query(50, ge=1, le=100, description="Nombre maximum de résultats"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retourne la liste de tous les vols disponibles (avec pagination).
    Les offres sont calculées avec des paramètres par défaut : 1 adulte, et toutes les classes de cabines.
    """
    # 1. Récupérer les vols
    query = (
        select(Flight)
        .options(
            joinedload(Flight.origin_airport),
            joinedload(Flight.destination_airport),
            joinedload(Flight.aircraft),
        )
        .order_by(Flight.departure_time.asc())
        .offset(skip)
        .limit(limit)
    )
    result = await db.execute(query)
    flights = result.scalars().all()

    if not flights:
        return StandardResponse(success=True, message="Aucun vol trouvé", data=[])

    # 2. Récupérer les règles tarifaires
    airline_codes = list({f.airline_code for f in flights})
    
    cabin_values = ["Economy", "PremiumEconomy", "Business", "First"]

    fr_result = await db.execute(
        select(FareRule).where(
            FareRule.airline_code.in_(airline_codes),
            FareRule.cabin_class.in_(cabin_values),
        )
    )
    fare_rules_all = fr_result.scalars().all()

    # Index : (airline_code, cabin_class) → FareRule (priorité par fare_class)
    PRIORITY = {"Y": 0, "J": 0, "W": 0, "F": 0, "Q": 1, "C": 1, "K": 2}
    fare_rule_index: dict[tuple, FareRule] = {}
    for fr in fare_rules_all:
        key = (fr.airline_code, fr.cabin_class)
        existing = fare_rule_index.get(key)
        if existing is None or PRIORITY.get(fr.fare_class, 99) < PRIORITY.get(existing.fare_class, 99):
            fare_rule_index[key] = fr

    # 3. Construire la réponse (paramètres par défaut : 1 adulte)
    adults = 1
    children = 0
    infants = 0
    paid_pax = adults + children
    
    output: list[FlightOut] = []

    for f in flights:
        offers = []

        for cabin_enum_str in cabin_values:
            if cabin_enum_str not in _CABIN_MAP:
                continue

            available_col, price_col = _CABIN_MAP[cabin_enum_str]
            available_seats = getattr(f, available_col, 0)

            # Vérifier la disponibilité (au moins 1 siège pour l'adulte)
            if available_seats is None or available_seats < paid_pax:
                continue

            base_price = float(getattr(f, price_col) or 0)
            if not base_price:
                continue

            # Appliquer les règles tarifaires
            rule = fare_rule_index.get((f.airline_code, cabin_enum_str))
            
            # Par défaut si pas de règle
            child_discount_pct = float(rule.child_discount_pct if rule else 33.0)
            infant_fee = float(rule.infant_flat_fee if rule else 52000.0)

            price_adult = base_price
            price_child = round(base_price * (1.0 - (child_discount_pct / 100.0)), 2)
            price_infant = infant_fee
            
            total_price = (price_adult * adults) + (price_child * children) + (price_infant * infants)

            offers.append(CabinOffer(
                offer_id=f"off_{f.id}_{cabin_enum_str}",
                cabin_class=cabin_enum_str,
                available_seats=available_seats,
                price_per_adult=price_adult,
                price_per_child=price_child,
                price_per_infant=price_infant,
                total_price=round(total_price, 2),
                currency="XOF"
            ))

        if not offers:
            continue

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
            status=f.status,
            offers=offers,
            origin_airport=f.origin_airport,
            destination_airport=f.destination_airport,
            aircraft=f.aircraft,
        ))

    return StandardResponse(
        success=True, 
        message="Vols récupérés avec succès", 
        data=output, 
        meta={"count": len(output), "skip": skip, "limit": limit}
    )
