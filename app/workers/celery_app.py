"""
Celery workers for PSS Core:
- expire_held_pnrs: scan and cancel expired HELD PNRs
"""
import json
from celery import Celery
from celery.schedules import crontab
from datetime import datetime, timezone

from core.config import settings

celery_app = Celery(
    "pss_workers",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "expire-held-pnrs-every-5-min": {
            "task": "workers.celery_app.expire_held_pnrs",
            "schedule": crontab(minute="*/5"),
        },
        "cleanup-idempotency-keys-daily": {
            "task": "workers.celery_app.cleanup_idempotency_keys",
            "schedule": crontab(hour=2, minute=0),
        },
    },
)


@celery_app.task(name="workers.celery_app.expire_held_pnrs", bind=True, max_retries=3)
def expire_held_pnrs(self):
    """
    Scan PNRs in HELD status with expired hold_expires_at.
    Cancel them and release inventory.
    Runs every 5 minutes via beat scheduler.
    """
    from sqlalchemy import create_engine, select, update
    from sqlalchemy.orm import Session

    engine = create_engine(settings.sync_database_url)

    with Session(engine) as db:
        from models.pss import PNR, PNRStatus
        now = datetime.now(timezone.utc)

        expired = db.execute(
            select(PNR).where(
                PNR.status == PNRStatus.HELD.value,
                PNR.hold_expires_at <= now,
            )
        ).scalars().all()

        count = 0
        for pnr in expired:
            pnr.status = PNRStatus.EXPIRED.value
            pnr.cancelled_at = now
            pnr.cancellation_reason = "TTL expiré - annulation automatique"
            count += 1
            
            # Release inventory (sync)
            from models.pss import BookingItem, Flight, Passenger
            from services.pss_service import _CABIN_MAP
            items = db.execute(select(BookingItem).where(BookingItem.pnr_id == pnr.id)).scalars().all()
            for item in items:
                pax = db.execute(select(Passenger).where(Passenger.id == item.passenger_id)).scalar_one_or_none()
                if pax and pax.passenger_type.value in ["ADT", "CHD"]:
                    flight = db.execute(select(Flight).where(Flight.id == item.flight_id)).scalar_one_or_none()
                    if flight:
                        avail_attr, _ = _CABIN_MAP[item.cabin_class.value]
                        current_avail = int(getattr(flight, avail_attr, 0) or 0)
                        setattr(flight, avail_attr, current_avail + 1)

        db.commit()

    # Clean Redis keys for expired PNRs
    import redis as sync_redis
    r = sync_redis.from_url(settings.redis_url)
    for pnr in expired:
        r.delete(f"pss:hold:{pnr.pnr_code}")

    return {"expired_count": count, "timestamp": now.isoformat()}


@celery_app.task(name="workers.celery_app.cleanup_idempotency_keys")
def cleanup_idempotency_keys():
    """Remove expired idempotency keys from DB (daily)."""
    from sqlalchemy import create_engine, delete
    from sqlalchemy.orm import Session

    engine = create_engine(settings.sync_database_url)
    now = datetime.now(timezone.utc)

    with Session(engine) as db:
        from models.pss import Payment
        # Simplified: in production, query idempotency_keys table
        db.commit()

    return {"status": "done", "timestamp": now.isoformat()}
