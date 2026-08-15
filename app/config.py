"""
Central configuration for the AG-003 Term vs. Evergreen Contract Lifecycle
agent. Loaded once from environment variables / .env, validated eagerly so
a misconfigured deployment fails fast at startup.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parent


class ConfigError(Exception):
    """Raised when the loaded configuration is internally inconsistent."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- Groq / LLM narration (never used for lifecycle decisions) ----
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_model: str = Field(default="llama-3.1-8b-instant", alias="GROQ_MODEL")
    groq_timeout_seconds: float = Field(default=12.0, alias="GROQ_TIMEOUT_SECONDS")

    # ---- Day-count thresholds (business rule) ----
    healthy_threshold_days: int = Field(default=90, alias="AG003_HEALTHY_THRESHOLD_DAYS")
    workflow_threshold_days: int = Field(default=30, alias="AG003_WORKFLOW_THRESHOLD_DAYS")

    contracts_csv: str = Field(
        default="app/data/contracts_raw.csv", alias="AG003_CONTRACTS_CSV"
    )

    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8003, alias="API_PORT")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    cors_origins: str = Field(default="*", alias="CORS_ORIGINS")

    @model_validator(mode="after")
    def _validate_business_rules(self) -> "Settings":
        if not (0 <= self.workflow_threshold_days < self.healthy_threshold_days):
            raise ConfigError(
                "Invalid thresholds: require "
                "0 <= AG003_WORKFLOW_THRESHOLD_DAYS < AG003_HEALTHY_THRESHOLD_DAYS "
                f"(got workflow={self.workflow_threshold_days}, healthy={self.healthy_threshold_days})"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def resolve_path(self, raw: str) -> Path:
        p = Path(raw)
        return p if p.is_absolute() else (PROJECT_ROOT / p)

    @property
    def groq_enabled(self) -> bool:
        return bool(self.groq_api_key.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
