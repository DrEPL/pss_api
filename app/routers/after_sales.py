"""
Router : After-Sales
Endpoints pour les opérations d'après-vente :
  - GET  /after-sales/{pnr}/refund-quote   → Devis d'annulation
  - POST /after-sales/{pnr}/refund         → Exécution du remboursement
  - POST /after-sales/{pnr}/exchange-quote → Devis d'échange
  - POST /after-sales/{pnr}/exchange       → Exécution de l'échange
"""
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.security import get_current_active_user
from models.pss import User
from schemas.pss import (
    RefundQuoteOut,
    ExchangeQuoteRequest,
    ExchangeQuoteOut,
    ExchangeConfirmRequest,
)
from services.pss_service import (
    calculate_refund_quote,
    execute_refund,
    calculate_exchange_quote,
    execute_exchange,
)
from schemas.response import StandardResponse

router = APIRouter(
    prefix="/after-sales",
    tags=["After-Sales"],
    dependencies=[Depends(get_current_active_user)],
)


@router.get(
    "/{pnr_code}/refund-quote",
    response_model=StandardResponse[RefundQuoteOut],
    summary="Obtenir un devis de remboursement",
    description=(
        "Calcule les pénalités d'annulation applicables à un PNR selon les règles "
        "tarifaires (date/heure, remboursabilité du tarif). Retourne le montant "
        "remboursable et le détail ligne par ligne. Aucune action irréversible n'est effectuée."
    ),
)
async def get_refund_quote(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
):
    quote = await calculate_refund_quote(pnr_code.upper(), db)
    return StandardResponse(
        success=True,
        message=f"Devis de remboursement pour le PNR {pnr_code.upper()}",
        data=quote,
    )


@router.post(
    "/{pnr_code}/refund",
    response_model=StandardResponse[dict],
    status_code=status.HTTP_200_OK,
    summary="Exécuter un remboursement",
    description=(
        "Annule définitivement le PNR, met à jour le statut des tickets (VOID ou REFUNDED), "
        "libère l'inventaire des vols concernés, et initie le remboursement Stripe "
        "si le montant remboursable est supérieur à 0. "
        "**Action irréversible — utilisez d'abord `/refund-quote` pour vérifier les montants.**"
    ),
)
async def execute_refund_endpoint(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
):
    result = await execute_refund(pnr_code.upper(), db)
    return StandardResponse(
        success=True,
        message=result.get("message", "Remboursement effectué"),
        data=result,
    )


@router.post(
    "/{pnr_code}/exchange-quote",
    response_model=StandardResponse[ExchangeQuoteOut],
    summary="Obtenir un devis d'échange de vol",
    description=(
        "Calcule le coût d'un échange de vol pour un PNR existant. "
        "Vérifie la disponibilité des nouveaux vols, calcule la différence tarifaire "
        "et les frais de modification selon les règles tarifaires. "
        "Si `requires_payment` est `true`, une confirmation de paiement sera nécessaire. "
        "Aucune action irréversible n'est effectuée."
    ),
)
async def get_exchange_quote(
    pnr_code: str,
    payload: ExchangeQuoteRequest,
    db: AsyncSession = Depends(get_db),
):
    quote = await calculate_exchange_quote(pnr_code.upper(), payload.new_flight_ids, db)
    return StandardResponse(
        success=True,
        message=f"Devis d'échange pour le PNR {pnr_code.upper()}",
        data=quote,
    )


@router.post(
    "/{pnr_code}/exchange",
    response_model=StandardResponse[dict],
    status_code=status.HTTP_200_OK,
    summary="Exécuter un échange de vol",
    description=(
        "Applique l'échange de vols sur le PNR. Met à jour les booking items, "
        "transfère l'inventaire des anciens vols vers les nouveaux, et recalcule "
        "le montant total. Si un supplément est requis, retourne un `payment_intent_id` "
        "et un `client_secret` Stripe pour la collecte du paiement additionnel. "
        "**Requiert `accept_fees: true` pour confirmer l'accord explicite du client.**"
    ),
)
async def execute_exchange_endpoint(
    pnr_code: str,
    payload: ExchangeConfirmRequest,
    db: AsyncSession = Depends(get_db),
):
    if not payload.accept_fees:
        from fastapi import HTTPException
        raise HTTPException(
            status_code=400,
            detail="Vous devez accepter explicitement les frais (accept_fees: true) pour confirmer l'échange."
        )

    result = await execute_exchange(pnr_code.upper(), payload.new_flight_ids, db)
    return StandardResponse(
        success=True,
        message=result.get("message", "Échange effectué avec succès"),
        data=result,
    )
