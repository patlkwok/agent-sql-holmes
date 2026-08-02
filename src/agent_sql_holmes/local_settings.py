from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from agent_sql_holmes.storage import RuntimePaths

DEFAULT_OPENROUTER_MODEL = "openai/gpt-5.6-sol"
_MODEL_ID_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+/[a-zA-Z0-9._:-]+$")


@dataclass(frozen=True)
class UserPreferences:
    default_agent_model: str = DEFAULT_OPENROUTER_MODEL
    default_validation_model: str = DEFAULT_OPENROUTER_MODEL
    semantic_validation_enabled: bool = False


@dataclass(frozen=True)
class PublicSettings:
    api_key_configured: bool
    api_key_source: str
    default_agent_model: str
    default_validation_model: str
    semantic_validation_enabled: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _validate_model_id(model_id: str) -> str:
    normalized = model_id.strip()
    if not _MODEL_ID_PATTERN.fullmatch(normalized):
        raise ValueError("OpenRouter model ID must use the author/model format")
    return normalized


class LocalSettingsStore:
    """Persist local preferences and a write-only OpenRouter secret."""

    def __init__(
        self,
        runtime_paths: RuntimePaths,
        *,
        environment_api_key: str | None = None,
    ) -> None:
        self._paths = runtime_paths
        self._environment_api_key = environment_api_key.strip() if environment_api_key else None

    def _atomic_write(self, path: Path, value: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = path.with_suffix(f"{path.suffix}.tmp")
        temporary_path.write_text(value, encoding="utf-8")
        try:
            os.chmod(temporary_path, 0o600)
        except OSError:
            pass
        temporary_path.replace(path)

    def load_preferences(self) -> UserPreferences:
        try:
            stored = json.loads(self._paths.settings_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return UserPreferences()
        except (json.JSONDecodeError, OSError, TypeError) as exc:
            raise ValueError("Local settings file is invalid") from exc

        semantic_validation_enabled = stored.get("semantic_validation_enabled", False)
        if not isinstance(semantic_validation_enabled, bool):
            raise ValueError("Local semantic-validation preference must be true or false")
        return UserPreferences(
            default_agent_model=_validate_model_id(
                stored.get("default_agent_model", DEFAULT_OPENROUTER_MODEL)
            ),
            default_validation_model=_validate_model_id(
                stored.get("default_validation_model", DEFAULT_OPENROUTER_MODEL)
            ),
            semantic_validation_enabled=semantic_validation_enabled,
        )

    def save_preferences(
        self,
        *,
        default_agent_model: str,
        default_validation_model: str,
        semantic_validation_enabled: bool = False,
    ) -> UserPreferences:
        preferences = UserPreferences(
            default_agent_model=_validate_model_id(default_agent_model),
            default_validation_model=_validate_model_id(default_validation_model),
            semantic_validation_enabled=semantic_validation_enabled,
        )
        self._atomic_write(
            self._paths.settings_file,
            json.dumps(asdict(preferences), indent=2, sort_keys=True) + "\n",
        )
        return preferences

    def store_openrouter_key(self, api_key: str) -> None:
        normalized = api_key.strip()
        if not normalized:
            raise ValueError("OpenRouter API key cannot be empty")
        if any(character.isspace() for character in normalized):
            raise ValueError("OpenRouter API key cannot contain whitespace")
        self._atomic_write(self._paths.openrouter_key_file, normalized + "\n")

    def remove_stored_openrouter_key(self) -> None:
        self._paths.openrouter_key_file.unlink(missing_ok=True)

    def resolve_openrouter_key(self) -> str | None:
        try:
            stored = self._paths.openrouter_key_file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            stored = ""
        if stored:
            return stored
        return self._environment_api_key

    def public_settings(self) -> PublicSettings:
        preferences = self.load_preferences()
        if self._paths.openrouter_key_file.is_file():
            source = "settings"
        elif self._environment_api_key:
            source = "environment"
        else:
            source = "none"
        return PublicSettings(
            api_key_configured=self.resolve_openrouter_key() is not None,
            api_key_source=source,
            default_agent_model=preferences.default_agent_model,
            default_validation_model=preferences.default_validation_model,
            semantic_validation_enabled=preferences.semantic_validation_enabled,
        )
