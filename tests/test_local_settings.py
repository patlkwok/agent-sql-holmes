from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent_sql_holmes.local_settings import LocalSettingsStore
from agent_sql_holmes.main import app
from agent_sql_holmes.storage import RuntimePaths


def test_secret_is_write_only_and_preferences_are_persisted(tmp_path: Path) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    paths.ensure_directories()
    store = LocalSettingsStore(paths)

    store.store_openrouter_key("sk-or-test-secret")
    preferences = store.save_preferences(
        default_agent_model="example/tool-model",
        default_validation_model="example/validation-model",
        semantic_validation_enabled=True,
    )

    public_payload = json.dumps(store.public_settings().to_dict())
    assert "sk-or-test-secret" not in public_payload
    assert store.resolve_openrouter_key() == "sk-or-test-secret"
    assert preferences.default_agent_model == "example/tool-model"
    assert preferences.semantic_validation_enabled is True

    reloaded = LocalSettingsStore(paths).load_preferences()
    assert reloaded == preferences


def test_removing_saved_key_falls_back_to_environment(tmp_path: Path) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    paths.ensure_directories()
    store = LocalSettingsStore(paths, environment_api_key="environment-secret")
    store.store_openrouter_key("settings-secret")

    store.remove_stored_openrouter_key()

    snapshot = store.public_settings()
    assert snapshot.api_key_configured is True
    assert snapshot.api_key_source == "environment"
    assert store.resolve_openrouter_key() == "environment-secret"


@pytest.mark.parametrize(
    "agent_model,validation_model",
    (
        ("missing-slash", "example/model"),
        ("example/model", "bad model/name"),
        ("", "example/model"),
    ),
)
def test_preferences_reject_invalid_model_ids(
    tmp_path: Path,
    agent_model: str,
    validation_model: str,
) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    store = LocalSettingsStore(paths)

    with pytest.raises(ValueError):
        store.save_preferences(
            default_agent_model=agent_model,
            default_validation_model=validation_model,
        )


def test_settings_api_never_echoes_submitted_key(tmp_path: Path) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    paths.ensure_directories()
    store = LocalSettingsStore(paths)

    app.state.runtime_root_override = tmp_path / "app-runtime"
    try:
        with TestClient(app) as client:
            client.app.state.local_settings = store
            response = client.put(
                "/api/settings/openrouter-key",
                json={"api_key": "sk-or-browser-submission"},
            )
            get_response = client.get("/api/settings")
    finally:
        del app.state.runtime_root_override

    assert response.status_code == 200
    assert get_response.status_code == 200
    assert "sk-or-browser-submission" not in response.text
    assert "sk-or-browser-submission" not in get_response.text
    assert response.json()["api_key_configured"] is True
