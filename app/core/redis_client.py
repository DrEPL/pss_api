import redis.asyncio as aioredis
from core.config import settings

_redis_pool: aioredis.Redis | None = None


async def get_redis() -> aioredis.Redis:
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            max_connections=50,
        )
    return _redis_pool


async def close_redis():
    global _redis_pool
    if _redis_pool:
        await _redis_pool.aclose()
        _redis_pool = None


class RedisKeys:
    """Centralized Redis key patterns."""

    @staticmethod
    def pnr_hold(pnr_code: str) -> str:
        return f"pss:hold:{pnr_code}"

    @staticmethod
    def seat_lock(flight_id: int, seat_number: str) -> str:
        return f"pss:seat:{flight_id}:{seat_number}"

    @staticmethod
    def idempotency(key: str) -> str:
        return f"pss:idem:{key}"

    @staticmethod
    def payment_intent(intent_id: str) -> str:
        return f"pss:pi:{intent_id}"

    @staticmethod
    def token_blacklist(jti: str) -> str:
        return f"pss:blacklist:{jti}"
