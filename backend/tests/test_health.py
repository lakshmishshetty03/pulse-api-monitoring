from fastapi.testclient import TestClient

from pulse.app import create_app
from pulse.settings import Settings


def test_liveness_and_unreachable_database():
    settings = Settings(database_url="postgresql+psycopg://test:test@127.0.0.1:1/test")
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        assert client.get("/health/ready").status_code == 503
        paths = client.get("/openapi.json").json()["paths"]
        create = paths["/api/v1/workspaces/{wid}/monitors"]["post"]
        assert any(parameter["name"] == "X-CSRF-Token" for parameter in create["parameters"])


def test_hosted_demo_only_exposes_approved_reads():
    settings = Settings(
        mode="demo",
        origin="https://pulse.example.test",
        fixture_origin="https://pulse.example.test",
        serve_fixture=True,
    )
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/v1/auth/register", json={}).status_code == 404
        assert client.get("/api/v1/workspaces").status_code == 404
        assert client.get("/docs").status_code == 404
        assert client.get("/_fixture/timeout").status_code == 404
        assert client.get("/_fixture/healthy").status_code == 200
