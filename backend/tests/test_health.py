from fastapi.testclient import TestClient

from pulse.app import create_app
from pulse.settings import Settings


def test_liveness_and_unreachable_database():
    settings = Settings(database_url="postgresql+psycopg://test:test@127.0.0.1:1/test")
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        assert client.get("/health/ready").status_code == 503
