import json
import stripe
from fastapi import APIRouter, Depends, HTTPException, Request, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, timezone
from typing import Optional

from core.database import get_db
from core.security import get_current_user
from core.config import settings
from core.redis_client import get_redis, RedisKeys
from models.user import User
from models.pss import PNR, Payment, PNRStatus, PaymentStatus
from schemas.pss import PaymentInitRequest, PaymentIntentOut
from schemas.responses import StandardResponse
from services.pss_service import create_payment_intent, issue_tickets

router = APIRouter(prefix="/payments", tags=["Payments"])
stripe.api_key = settings.stripe_secret_key


@router.post(
    "/init", 
    response_model=StandardResponse[PaymentIntentOut], 
    status_code=201,
    summary="Créer un Payment Intent (Paiement)",
    response_description="Le client secret Stripe et l'identifiant du paiement interne",
    responses={
        404: {"description": "Le PNR n'existe pas ou est déjà payé"}
    }
)
async def init_payment(
    pmt: PaymentInitRequest,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Crée un Payment Intent Stripe pour le PNR donné.

    **Payload exemple :**
    ```json
    {"pnr": "ABC123", "payment_method": "card"}
    ```

    Retourne le `payment_intent_id` et le `client_secret` à utiliser côté client Stripe.js.
    """
    if idempotency_key:
        pmt.idempotency_key = idempotency_key

    payment = await create_payment_intent(pmt, db)
    redis = await get_redis()
    cached = await redis.get(RedisKeys.payment_intent(payment.provider_intent_id or ""))
    client_secret = None
    if cached:
        client_secret = json.loads(cached).get("client_secret")

    return StandardResponse(
        success=True,
        message="Payment intent créé avec succès",
        data=PaymentIntentOut(
            payment_id=payment.id,
            payment_intent_id=payment.provider_intent_id or "",
            client_secret=client_secret,
            amount=float(payment.amount),
            currency=payment.currency,
            status=payment.status,
        )
    )


@router.post("/webhook", summary="Webhook Stripe (callback paiement)")
async def stripe_webhook(
    request: Request,
    stripe_signature: Optional[str] = Header(None, alias="Stripe-Signature"),
    db: AsyncSession = Depends(get_db),
):
    """
    Endpoint pour recevoir les callbacks Stripe.

    Gère les événements :
    - `payment_intent.succeeded` → confirme le PNR, émet les billets
    - `payment_intent.payment_failed` → annule le PNR, libère le hold

    **Sécurité** : signature Stripe vérifiée via `STRIPE_WEBHOOK_SECRET`.
    En développement, la vérification peut être désactivée.
    """
    payload = await request.body()

    # Sécurité : vérifier la signature Stripe si un vrai secret est configuré.
    # whsec_ est le préfixe des secrets Stripe réels (CLI ou dashboard).
    event = None
    webhook_secret = settings.stripe_webhook_secret
    is_real_secret = (
        webhook_secret
        and webhook_secret not in ("whsec_placeholder", "")
        and webhook_secret.startswith("whsec_")
    )

    if is_real_secret:
        # Secret configuré : vérification HMAC obligatoire
        if not stripe_signature:
            raise HTTPException(400, "Stripe-Signature header manquant")
        try:
            event = stripe.Webhook.construct_event(
                payload, stripe_signature, webhook_secret
            )
        except stripe.error.SignatureVerificationError:
            logger.warning("Stripe webhook signature invalide", path="/payments/webhook")
            raise HTTPException(400, "Signature Stripe invalide")
        except ValueError:
            raise HTTPException(400, "Payload Stripe invalide")
    else:
        # Dev sans secret : parse JSON directement (jamais acceptable en production)
        if settings.environment != "development":
            raise HTTPException(
                403,
                "STRIPE_WEBHOOK_SECRET non configuré — impossible de traiter les webhooks en production"
            )
        try:
            event = json.loads(payload)
        except Exception:
            raise HTTPException(400, "Payload JSON invalide")

    event_type = event.get("type", "")
    event_data = event.get("data", {}).get("object", {})
    event_id = event.get("id", "")

    # Idempotency: check if already processed
    from models.pss import Payment as PaymentModel
    # In a full implementation, check webhook_events table here

    if event_type == "payment_intent.succeeded":
        await _handle_payment_success(event_data, db)
    elif event_type == "payment_intent.payment_failed":
        await _handle_payment_failed(event_data, db)
    else:
        # Unhandled event type, acknowledge
        pass

    return StandardResponse(
        success=True,
        message="Webhook traité avec succès",
        data={"received": True, "event": event_type}
    )


async def _handle_payment_success(data: dict, db: AsyncSession):
    intent_id = data.get("id")
    charge_id = data.get("latest_charge")
    pnr_code = data.get("metadata", {}).get("pnr")

    if not intent_id:
        raise HTTPException(400, "Webhook sans payment_intent_id")

    # Find the exact payment by provider_intent_id
    pay_result = await db.execute(
        select(Payment).where(Payment.provider_intent_id == intent_id)
    )
    payment = pay_result.scalars().first()
    
    if not payment:
        print(f"⚠️ Webhook error: PaymentIntent {intent_id} introuvable en base de données.")
        raise HTTPException(404, f"PaymentIntent {intent_id} introuvable")
        
    if payment.status == PaymentStatus.SUCCESS.value:
        return  # Already processed

    # Find the associated PNR
    result = await db.execute(select(PNR).where(PNR.id == payment.pnr_id))
    pnr = result.scalar_one_or_none()
    
    if not pnr or pnr.status == PNRStatus.TICKETED.value:
        return  # Already processed

    # Update payment
    payment.status = PaymentStatus.SUCCESS.value
    if charge_id:
        payment.provider_payment_id = charge_id
    payment.webhook_received_at = datetime.now(timezone.utc)

    # Confirm PNR
    pnr.status = PNRStatus.CONFIRMED.value
    pnr.confirmed_at = datetime.now(timezone.utc)
    await db.flush()

    # Issue tickets
    await issue_tickets(pnr, payment, db)

    # Remove Redis hold
    if pnr_code:
        redis = await get_redis()
        await redis.delete(RedisKeys.pnr_hold(pnr_code))


async def _handle_payment_failed(data: dict, db: AsyncSession):
    intent_id = data.get("id")
    pnr_code = data.get("metadata", {}).get("pnr")
    failure_code = data.get("last_payment_error", {}).get("code")
    failure_msg = data.get("last_payment_error", {}).get("message")

    if not intent_id:
        raise HTTPException(400, "Webhook sans payment_intent_id")

    pay_result = await db.execute(
        select(Payment).where(Payment.provider_intent_id == intent_id)
    )
    payment = pay_result.scalars().first()
    
    if not payment:
        print(f"⚠️ Webhook error: PaymentIntent {intent_id} introuvable en base de données.")
        raise HTTPException(404, f"PaymentIntent {intent_id} introuvable")

    if payment.status in [PaymentStatus.SUCCESS.value, PaymentStatus.FAILED.value]:
        return  # Already processed

    result = await db.execute(select(PNR).where(PNR.id == payment.pnr_id))
    pnr = result.scalar_one_or_none()
    if not pnr:
        return

    payment.status = PaymentStatus.FAILED.value
    payment.failure_code = failure_code
    payment.failure_message = failure_msg

    # Cancel PNR
    pnr.status = PNRStatus.CANCELLED.value
    pnr.cancelled_at = datetime.now(timezone.utc)
    pnr.cancellation_reason = f"Paiement échoué: {failure_code}"
    
    # Release inventory
    from services.pss_service import release_inventory_async
    await release_inventory_async(pnr.id, db)
    
    await db.commit()

    if pnr_code:
        redis = await get_redis()
        await redis.delete(RedisKeys.pnr_hold(pnr_code))


@router.get(
    "/{pnr_code}", 
    summary="Statut de paiement d'un PNR",
    response_model=StandardResponse[dict],
    response_description="L'état du PNR et la liste de ses tentatives de paiement",
    responses={
        404: {"description": "PNR introuvable"}
    }
)
async def get_payment_status(
    pnr_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(PNR).where(PNR.pnr_code == pnr_code.upper()))
    pnr = result.scalar_one_or_none()
    if not pnr:
        raise HTTPException(404, "PNR introuvable")

    pay_result = await db.execute(
        select(Payment).where(Payment.pnr_id == pnr.id)
    )
    payments = pay_result.scalars().all()
    payments_data = [
        {"id": p.id, "amount": float(p.amount), "currency": p.currency,
         "status": p.status, "created_at": p.created_at}
        for p in payments
    ]
    return StandardResponse(
        success=True,
        message="Statut de paiement récupéré avec succès",
        data={
            "pnr": pnr_code,
            "pnr_status": pnr.status,
            "payments": payments_data
        },
        meta={"count": len(payments_data)}
    )
