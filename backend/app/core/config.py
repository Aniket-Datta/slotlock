from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Values that must never sign tokens in production.
_KNOWN_WEAK_JWT_SECRETS = {
    "change-me-to-a-long-random-string",
    "dev-secret-change-me",
    "dev-only-change-me-please-set-a-real-64-char-secret",
    "replace-with-openssl-rand-hex-32",
    "test-secret-do-not-use-in-prod",
}


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env.

    ``jwt_secret`` has no default: the process refuses to start without one so a
    known placeholder can never silently leak into a running deployment.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "development"
    app_name: str = "slotlock"
    debug: bool = False

    # Async driver expected: postgresql+asyncpg://user:pass@host:5432/db
    database_url: str = "postgresql+asyncpg://slotlock:slotlock@localhost:5432/slotlock"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30

    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""

    hold_ttl_minutes: int = 10

    @model_validator(mode="after")
    def _require_strong_production_secrets(self) -> "Settings":
        if self.app_env != "production":
            return self
        if len(self.jwt_secret) < 32 or self.jwt_secret in _KNOWN_WEAK_JWT_SECRETS:
            raise ValueError("JWT_SECRET must be a unique random value of at least 32 characters")
        if "slotlock:slotlock" in self.database_url:
            raise ValueError("Set a non-default database password in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
