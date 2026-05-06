from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from core.database import get_db
from core.security import get_current_user
from models.user import User
from models.pss import Ticket, PNR, PNRStatus
from schemas.pss import TicketOut
from schemas.responses import StandardResponse

router = APIRouter(prefix="/tickets", tags=["Tickets"])


@router.get("/{pnr_code}", response_model=StandardResponse[list[TicketOut]], summary="Billets d'un PNR")
async def get_tickets(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retourne tous les e-tickets émis pour un PNR TICKETED."""
    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")

    tickets_result = await db.execute(
        select(Ticket).where(Ticket.pnr_id == pnr.id)
    )
    tickets = tickets_result.scalars().all()
    if not tickets:
        raise HTTPException(404, "Aucun billet trouvé — PNR non ticketed ?")

    data_out = [
        TicketOut(
            id=t.id,
            ticket_number=t.ticket_number,
            pnr=pnr_code,
            passenger_id=t.passenger_id,
            booking_item_id=t.booking_item_id,
            status=t.status,
            issued_at=t.issued_at,
        )
        for t in tickets
    ]

    return StandardResponse(
        success=True,
        message="Billets récupérés avec succès",
        data=data_out,
        meta={"count": len(data_out)}
    )


@router.post("/issue/{pnr_code}", summary="Émettre les billets manuellement (admin)", response_model=StandardResponse[dict])
async def issue_tickets_manual(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Émet manuellement les billets pour un PNR CONFIRMED (cas de paiement alternatif).
    Normalement déclenché automatiquement via le webhook Stripe.
    """
    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")
    if pnr.status not in (PNRStatus.CONFIRMED.value, PNRStatus.HELD.value):
        raise HTTPException(400, f"PNR en statut {pnr.status}, émission impossible")

    from models.pss import Payment, PaymentStatus
    pay_result = await db.execute(
        select(Payment).where(
            Payment.pnr_id == pnr.id,
            Payment.status == PaymentStatus.SUCCESS.value
        )
    )
    payment = pay_result.scalar_one_or_none()
    if not payment:
        raise HTTPException(400, "Aucun paiement SUCCESS trouvé pour ce PNR")

    from services.pss_service import issue_tickets
    tickets = await issue_tickets(pnr, payment, db)

    return StandardResponse(
        success=True,
        message="Billets émis avec succès",
        data={
            "pnr": pnr_code,
            "status": "TICKETED",
            "tickets_issued": len(tickets),
            "ticket_numbers": [t.ticket_number for t in tickets],
        }
    )
