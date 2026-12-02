"""Application settings, loaded from environment variables / a `.env` file.

Secrets are required and validated at startup so the app fails fast with a clear
message instead of running with an insecure default.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = BACKEND_DIR.parent

_DEFAULT_SQLITE = f"sqlite:///{(BACKEND_DIR / 'data' / 'algotrade.db').as_posix()}"


def _split_csv(value: object) -> object:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


CsvList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ALGO_",
        env_file=(PROJECT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- runtime ---------------------------------------------------------
    environment: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"

    # ---- secrets (required) ----------------------------------------------
    jwt_secret: SecretStr
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_minutes: int = Field(default=60, ge=5, le=24 * 60)
    encryption_key: SecretStr
    encryption_key_previous: CsvList = Field(default_factory=list)

    # ---- storage -----------------------------------------------------------
    database_url: str = _DEFAULT_SQLITE
    auto_migrate: bool = True
    redis_url: str | None = None

    # ---- HTTP security -------------------------------------------------------
    cors_origins: CsvList = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )
    allowed_hosts: CsvList = Field(default_factory=lambda: ["localhost", "127.0.0.1"])
    registration_open: bool = False
    login_max_failures: int = Field(default=5, ge=1)
    login_lockout_minutes: int = Field(default=15, ge=1)
    rate_limit_default_per_minute: int = Field(default=600, ge=1)
    rate_limit_auth_per_minute: int = Field(default=10, ge=1)
    max_ws_connections: int = Field(default=20, ge=1)

    # ---- market data -----------------------------------------------------------
    market_data_credential_mode: Literal["paper", "live"] = "paper"
    alpaca_default_feed: Literal["iex", "sip", "delayed_sip"] = "iex"
    alpaca_requests_per_minute: int = Field(default=180, ge=1)
    max_stream_symbols: int = Field(default=15, ge=1)
    status_push_interval_seconds: float = Field(default=5.0, gt=0)

    # ---- hard safety gate --------------------------------------------------------
    live_trading_enabled: bool = False

    # ---- validators -----------------------------------------------------------------
    _csv = field_validator("encryption_key_previous", "cors_origins", "allowed_hosts", mode="before")(
        _split_csv
    )

    @field_validator("redis_url", mode="before")
    @classmethod
    def _empty_redis_is_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("jwt_secret")
    @classmethod
    def _jwt_secret_strength(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError(
                "ALGO_JWT_SECRET must be at least 32 characters. "
                "Run scripts/setup.ps1 (Windows) or scripts/setup.sh to generate one."
            )
        return v

    @field_validator("encryption_key")
    @classmethod
    def _encryption_key_valid(cls, v: SecretStr) -> SecretStr:
        try:
            Fernet(v.get_secret_value().encode())
        except Exception as exc:
            raise ValueError(
                "ALGO_ENCRYPTION_KEY must be a valid Fernet key (32 url-safe base64 bytes). "
                'Generate with: python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"'
            ) from exc
        return v

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_cors(cls, v: list[str]) -> list[str]:
        if any(origin.strip() == "*" for origin in v):
            raise ValueError("ALGO_CORS_ORIGINS must list explicit origins; '*' is not allowed")
        return v

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


class DatabaseSettings(BaseSettings):
    """Only the database URL. Lets `alembic` run without the app's secrets being set."""

    model_config = SettingsConfigDict(
        env_prefix="ALGO_",
        env_file=(PROJECT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )
    database_url: str = _DEFAULT_SQLITE


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment


def clear_settings_cache() -> None:
    get_settings.cache_clear()
