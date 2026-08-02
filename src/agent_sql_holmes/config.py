from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _discover_project_root() -> Path:
    """Find the source checkout without assuming the package is imported from it."""
    working_directory = Path.cwd().resolve()
    for candidate in (working_directory, *working_directory.parents):
        if (candidate / "pyproject.toml").is_file() and (
            candidate / "src" / "agent_sql_holmes"
        ).is_dir():
            return candidate

    source_candidate = Path(__file__).resolve().parents[2]
    if (source_candidate / "pyproject.toml").is_file():
        return source_candidate
    return working_directory


PROJECT_ROOT = _discover_project_root()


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
    allowed_openrouter_models: str | None = Field(
        default=None,
        validation_alias="ASH_ALLOWED_OPENROUTER_MODELS",
    )

    @property
    def allowed_openrouter_model_ids(self) -> frozenset[str]:
        if not self.allowed_openrouter_models:
            return frozenset()
        return frozenset(
            model_id.strip()
            for model_id in self.allowed_openrouter_models.split(",")
            if model_id.strip()
        )


settings = Settings()
