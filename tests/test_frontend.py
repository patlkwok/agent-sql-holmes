from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_sql_holmes.main import install_frontend


def test_frontend_serves_index_assets_and_spa_routes(tmp_path: Path) -> None:
    web_root = tmp_path / "web"
    assets_root = web_root / "assets"
    assets_root.mkdir(parents=True)
    (web_root / "index.html").write_text("<main>Agent SQL Holmes</main>", encoding="utf-8")
    (assets_root / "app.js").write_text("window.ready = true;", encoding="utf-8")

    application = FastAPI()
    install_frontend(application, web_root)

    with TestClient(application) as client:
        assert client.get("/").text == "<main>Agent SQL Holmes</main>"
        assert client.get("/history").text == "<main>Agent SQL Holmes</main>"
        assert client.get("/assets/app.js").text == "window.ready = true;"
        assert client.get("/api/not-a-route").status_code == 404


def test_frontend_reports_missing_build(tmp_path: Path) -> None:
    application = FastAPI()
    install_frontend(application, tmp_path / "missing")

    with TestClient(application) as client:
        response = client.get("/")

    assert response.status_code == 503
    assert "Frontend assets are missing" in response.json()["detail"]
