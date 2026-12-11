import asyncio
import os
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from pulse.app import create_app
from pulse.db import connect, db_now
from pulse.fixture import app as fixture_app
from pulse.monitoring import claim, finalize
from pulse.probe import probe
from pulse.runtime import loop_factory
from pulse.schema import deliveries, incidents, monitors, results
from pulse.settings import Settings

pytestmark = pytest.mark.postgres
DATABASE = os.getenv("PULSE_TEST_DATABASE_URL")
ORIGIN = "http://localhost:5173"


@pytest.fixture
def settings():
    if not DATABASE:
        pytest.skip("Set PULSE_TEST_DATABASE_URL and apply the migrations first.")
    return Settings(
        database_url=DATABASE, secret="integration-tests-only-secret-32-chars", origin=ORIGIN
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings), backend_options={"loop_factory": loop_factory()}) as api:
        yield api


def credentials(client):
    return {"Origin": ORIGIN, "X-CSRF-Token": client.cookies.get("pulse_csrf", "")}


def register(client):
    user = {
        "email": f"{uuid4().hex}@example.test",
        "password": "fixture-password",
        "display_name": "Fixture operator",
    }
    response = client.post("/api/v1/auth/register", json=user, headers=credentials(client))
    assert response.status_code == 201, response.text
    wid = client.get("/api/v1/workspaces").json()["items"][0]["id"]
    return f"/api/v1/workspaces/{wid}"


def monitor(client, tenant, name="Fixture"):
    project = client.post(
        tenant + "/projects", json={"name": "Checks"}, headers=credentials(client)
    )
    assert project.status_code == 201, project.text
    body = {"name": name, "project_id": project.json()["id"], "target_key": "healthy"}
    response = client.post(tenant + "/monitors", json=body, headers=credentials(client))
    assert response.status_code == 201, response.text
    return response.json()


def test_api_workspace_boundaries_and_refresh_reuse(client, settings):
    assert client.get("/health/ready").status_code == 200
    first = register(client)
    record = monitor(client, first)
    old = client.cookies.get("pulse_refresh")
    response = client.post("/api/v1/auth/refresh", headers=credentials(client))
    assert response.status_code == 204
    assert client.cookies.get("pulse_refresh") != old
    rotated = client.cookies.get("pulse_refresh")
    client.cookies.set("pulse_refresh", old, domain="testserver.local", path="/api/v1/auth")
    response = client.post("/api/v1/auth/refresh", headers=credentials(client))
    assert response.status_code == 401
    client.cookies.set("pulse_refresh", rotated, domain="testserver.local", path="/api/v1/auth")
    assert client.get("/api/v1/users/me").status_code == 401

    with TestClient(
        create_app(settings), backend_options={"loop_factory": loop_factory()}
    ) as outsider:
        tenant = register(outsider)
        assert outsider.get(first + "/monitors/" + record["id"]).status_code == 404
        assert outsider.get(tenant + "/monitors/" + record["id"]).status_code == 404
    assert client.post("/api/v1/auth/login", content="x" * 70000).status_code == 413


def test_claim_recovery_and_result_commit(client, settings, monkeypatch):
    tenant = register(client)
    record = monitor(client, tenant)
    mid = UUID(record["id"])

    async def run():
        engine, sessions = connect(settings)
        from pulse import monitoring

        simulated = None

        async def clock(_session):
            return simulated

        monkeypatch.setattr(monitoring, "db_now", clock)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fixture_app)) as network:
            try:
                async with sessions.begin() as session:
                    now = await db_now(session)
                    simulated = now
                    await session.execute(
                        update(monitors)
                        .where(monitors.c.id == mid)
                        .values(next_due_at=now - timedelta(minutes=4))
                    )

                async def take():
                    async with sessions.begin() as session:
                        return await claim(session, 100)

                competing = await asyncio.gather(take(), take())
                jobs = [job for batch in competing for job in batch if job["id"] == mid]
                assert len(jobs) == 1
                stale = jobs[0]
                async with sessions.begin() as session:
                    await session.execute(
                        update(monitors)
                        .where(monitors.c.id == mid)
                        .values(lease_expires_at=now - timedelta(seconds=1))
                    )
                current = next(job for job in await take() if job["id"] == mid)
                observation = await probe(
                    network, settings, {**current, "target_key": "error"}, True
                )
                assert observation.status_code == 500
                async with sessions.begin() as session:
                    assert not await finalize(session, stale, observation)
                    assert await finalize(session, current, observation)
                    assert not await finalize(session, current, observation)

                for index, target in enumerate(("unavailable", "recovered", "recovered"), 1):
                    simulated = now + timedelta(minutes=index)
                    new_job = next(job for job in await take() if job["id"] == mid)
                    evidence = await probe(
                        network, settings, {**new_job, "target_key": target}, True
                    )
                    async with sessions.begin() as session:
                        assert await finalize(session, new_job, evidence)

                async with sessions() as session:
                    stored = (
                        (
                            await session.execute(
                                select(results)
                                .where(results.c.monitor_id == mid)
                                .order_by(results.c.scheduled_at)
                            )
                        )
                        .mappings()
                        .all()
                    )
                    assert [row.status_code for row in stored] == [500, 503, 200, 200]
                    episode = (
                        (
                            await session.execute(
                                select(incidents).where(incidents.c.monitor_id == mid)
                            )
                        )
                        .mappings()
                        .one()
                    )
                    assert episode.resolution_reason == "recovered"
                    inbox = (
                        await session.execute(
                            select(deliveries).where(
                                deliveries.c.workspace_id == UUID(record["workspace_id"])
                            )
                        )
                    ).all()
                    assert len(inbox) == 2
            finally:
                await engine.dispose()

    # Give the reclaimed slot a full two-check sequence in elapsed schedule time.
    asyncio.run(run(), loop_factory=loop_factory())
    response = client.get(f"{tenant}/monitors/{mid}/analytics?bucket=60&availability_target=99.9")
    assert response.status_code == 200, response.text
    assert response.json()["availability_objective"]["target_pct"] == 99.9


def test_public_projection_and_idempotency(client, settings):
    tenant = register(client)
    record = monitor(client, tenant)
    headers = {**credentials(client), "Idempotency-Key": "status-page-creation"}
    data = {
        "slug": "fixture-" + uuid4().hex[:10],
        "title": "Fixture status",
        "components": [{"monitor_id": record["id"], "display_name": "Public label"}],
    }
    first = client.post(tenant + "/status-pages", json=data, headers=headers)
    second = client.post(tenant + "/status-pages", json=data, headers=headers)
    assert first.status_code == second.status_code == 201, first.text
    assert first.json()["id"] == second.json()["id"]
    conflict = client.post(
        tenant + "/status-pages", json={**data, "title": "Changed"}, headers=headers
    )
    assert conflict.status_code == 409
    page_path = tenant + "/status-pages/" + first.json()["id"]
    assert (
        client.put(
            page_path + "/publication", json={"published": True}, headers=credentials(client)
        ).status_code
        == 200
    )
    output = client.get("/api/v1/public/status-pages/" + data["slug"]).json()
    assert output["components"][0]["name"] == "Public label"
    assert "target_key" not in str(output)
    assert (
        client.put(
            page_path + "/publication", json={"published": False}, headers=credentials(client)
        ).status_code
        == 200
    )
    assert client.get("/api/v1/public/status-pages/" + data["slug"]).status_code == 404
