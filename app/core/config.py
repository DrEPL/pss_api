import secrets
import warnings
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Database
    database_url: str = "postgresql+asyncpg://pss_user:pss_pass@localhost:5432/pss_db"
    sync_database_url: str = "postgresql://pss_user:pss_pass@localhost:5432/pss_db"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Auth
    jwt_secret: str = "change_me_in_production"
    jwt_algorithm: str = "HS256"  # Use RS256 in production with key rotation
    access_token_expire_minutes: int = 30   # Reduced from 60 — shorter window
    refresh_token_expire_days: int = 7

    # Business rules
    hold_ttl_hours: int = 12
    max_pax_per_booking: int = 9
    ticket_prefix: str = "074"

    # Stripe
    stripe_secret_key: str = "sk_test_placeholder"
    stripe_webhook_secret: str = "whsec_placeholder"
    stripe_mode: str = "sandbox"

    # App
    environment: str = "development"
    log_level: str = "INFO"
    # Comma-separated allowed origins.  Example: https://app.pss.com,https://admin.pss.com
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:8000"]

    class Config:
        env_file = ".env"
        case_sensitive = False
        extra = "ignore"

    def validate_security(self) -> None:
        """Raise or warn if insecure defaults are used outside development."""
        if self.environment != "development":
            if self.jwt_secret in ("change_me_in_production", "", "secret"):
                raise RuntimeError(
                    "[SECURITY] JWT_SECRET must be set to a strong random value in production. "
                    "Generate one with: python -c \"import secrets; print(secrets.token_hex(64))\""
                )
            if not self.stripe_secret_key.startswith("sk_live_"):
                warnings.warn(
                    "[SECURITY] STRIPE_SECRET_KEY does not look like a live key. "
                    "Make sure you are using the production Stripe key.",
                    stacklevel=2,
                )
            if self.stripe_webhook_secret == "whsec_placeholder":
                raise RuntimeError(
                    "[SECURITY] STRIPE_WEBHOOK_SECRET must be configured in production. "
                    "Run: stripe listen --print-secret"
                )
            if "*" in self.cors_origins:
                raise RuntimeError(
                    "[SECURITY] CORS_ORIGINS must not be '*' in production. "
                    "Set explicit allowed origins."
                )


@lru_cache()
def get_settings() -> Settings:
    s = Settings()
    s.validate_security()
    return s


settings = get_settings()
