from pathlib import Path

from fastapi.testclient import TestClient

from agent_sql_holmes.main import app


def test_health_endpoint(tmp_path: Path) -> None:
    app.state.runtime_root_override = tmp_path / "runtime"
    try:
        with TestClient(app) as client:
            response = client.get("/api/health")
    finally:
        del app.state.runtime_root_override

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}
