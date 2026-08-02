from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Local application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(default="127.0.0.1", validation_alias="ASH_HOST")
    port: int = Field(default=8000, ge=1, le=65535, validation_alias="ASH_PORT")
    runtime_root: Path = Field(
        default=PROJECT_ROOT / "runtime",
        validation_alias="ASH_RUNTIME_ROOT",
    )
    openrouter_api_key: str | None = Field(
        default=None,
        validation_alias="OPENROUTER_API_KEY",
        repr=False,
    )


settings = Settings()
