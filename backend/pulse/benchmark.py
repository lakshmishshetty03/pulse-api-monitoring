"""Local HTTP benchmark against a dedicated PostgreSQL database."""

import argparse
import asyncio
import json
import os
import platform
import socket
from contextlib import closing
from datetime import UTC, datetime, timedelta
from time import monotonic, process_time
from uuid import uuid4

import httpx
import uvicorn
from sqlalchemy import func, insert, select
from sqlalchemy.engine import make_url

from .analytics import percentile
from .app import create_app
from .db import connect, db_now
from .fixture import app as fixture_app
from .monitoring import schedule_start
from .runtime import loop_factory
from .schema import configs, monitors, projects, results
from .settings import Settings
from .worker import run


def loopback_socket():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    return sock


async def ready(server):
    async with asyncio.timeout(20):
        while not server.started:
            await asyncio.sleep(0.1)


async def benchmark(options):
    database = os.environ["PULSE_DATABASE_URL"]
    if not (make_url(database).database or "").startswith("pulse_benchmark"):
        raise ValueError("Use a disposable database named pulse_benchmark or pulse_benchmark_*.")
    with closing(loopback_socket()) as site_sock, closing(loopback_socket()) as fixture_sock:
        origin = f"http://127.0.0.1:{site_sock.getsockname()[1]}"
        fixture = f"http://127.0.0.1:{fixture_sock.getsockname()[1]}"
        settings = Settings(
            database_url=database, origin=origin, fixture_origin=fixture, mode="local"
        )
        engine, sessions = connect(settings)
        servers = [
            uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
            for app in (create_app(settings), fixture_app)
        ]
        servers_tasks = [
            asyncio.create_task(server.serve(sockets=[sock]))
            for server, sock in zip(servers, (site_sock, fixture_sock), strict=True)
        ]
        stop = asyncio.Event()
        worker = None
        try:
            await asyncio.gather(*(ready(server) for server in servers))
            async with httpx.AsyncClient(
                base_url=origin,
                headers={"Origin": origin},
                limits=httpx.Limits(max_connections=max(10, options.readers + 1)),
            ) as client:
                email = uuid4().hex + "@benchmark.example.test"
                response = await client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": email,
                        "display_name": "Load test",
                        "password": "disposable-fixture-password",
                    },
                )
                response.raise_for_status()
                uid = response.json()["id"]
                wid = (await client.get("/api/v1/workspaces")).json()["items"][0]["id"]
                from uuid import UUID

                wid, pid = UUID(wid), uuid4()
                async with sessions.begin() as session:
                    now = await db_now(session)
                    await session.execute(
                        insert(projects).values(id=pid, workspace_id=wid, name="Fixture")
                    )
                    entities, settings_rows = [], []
                    for i in range(options.monitors):
                        mid = uuid4()
                        phase = schedule_start(mid, now, 60)
                        target = {
                            "healthy": "healthy",
                            "slow": "slow",
                            "mixed": "slow" if i % 5 == 0 else "healthy",
                        }[options.profile]
                        entities.append(
                            {
                                "id": mid,
                                "workspace_id": wid,
                                "project_id": pid,
                                "name": f"Fixture {i}",
                                "target_key": target,
                                "phase_at": phase,
                                "next_due_at": phase,
                            }
                        )
                        settings_rows.append(
                            {
                                "workspace_id": wid,
                                "monitor_id": mid,
                                "version": 1,
                                "expected_codes": [200],
                                "effective_at": now,
                            }
                        )
                    await session.execute(insert(monitors), entities)
                    await session.execute(insert(configs), settings_rows)
                worker = asyncio.create_task(run(settings, stop))
                started_at = datetime.now(UTC)
                deadline = monotonic() + options.seconds
                cpu_start = process_time()
                latencies = []
                errors = 0
                route = f"/api/v1/workspaces/{wid}/dashboard"

                async def read():
                    nonlocal errors
                    while monotonic() < deadline:
                        start = monotonic()
                        try:
                            response = await client.get(route)
                            if response.status_code == 401:
                                token = client.cookies.get("pulse_csrf", "")
                                async with rotation:
                                    if client.cookies.get("pulse_csrf") == token:
                                        await client.post(
                                            "/api/v1/auth/refresh", headers={"X-CSRF-Token": token}
                                        )
                                response = await client.get(route)
                            if response.is_success:
                                latencies.append((monotonic() - start) * 1000)
                            else:
                                errors += 1
                        except httpx.HTTPError:
                            errors += 1
                        await asyncio.sleep(1.0)

                rotation = asyncio.Lock()
                await asyncio.gather(*(read() for _ in range(options.readers)))
                stop.set()
                await worker
                elapsed = (datetime.now(UTC) - started_at).total_seconds()
                async with sessions() as session:
                    rows = (
                        await session.execute(
                            select(
                                results.c.started_at,
                                results.c.scheduled_at,
                                results.c.omitted_slots,
                                results.c.outcome,
                            ).where(results.c.workspace_id == wid)
                        )
                    ).all()
                    size = await session.scalar(
                        select(func.pg_total_relation_size("check_results"))
                    )
                expected = options.monitors * options.seconds / 60
                lags = sorted(
                    max(0.0, (row.started_at - row.scheduled_at) * 1000 / timedelta(seconds=1))
                    for row in rows
                )
                latencies.sort()
                print(
                    json.dumps(
                        {
                            "profile": options.profile,
                            "case": str(wid),
                            "operator": uid,
                            "platform": platform.platform(),
                            "logical_cpus": os.cpu_count(),
                            "duration_s": round(elapsed, 2),
                            "monitors": options.monitors,
                            "interval_s": 60,
                            "concurrent_api_readers": options.readers,
                            "expected_checks_approx": expected,
                            "recorded_checks": len(rows),
                            "unknown_checks": sum(row.outcome == "unknown" for row in rows),
                            "coalesced_slots": sum(row.omitted_slots for row in rows),
                            "p95_scheduler_lag_ms": percentile(lags, 0.95),
                            "p95_dashboard_http_ms": percentile(latencies, 0.95),
                            "dashboard_requests": len(latencies),
                            "dashboard_errors": errors,
                            "results_total_bytes": size,
                            "process_cpu_s": round(process_time() - cpu_start, 2),
                        },
                        indent=2,
                    )
                )
        finally:
            stop.set()
            if worker and not worker.done():
                await worker
            for server in servers:
                server.should_exit = True
            await asyncio.gather(*servers_tasks, return_exceptions=True)
            await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--monitors", type=int, default=100)
    parser.add_argument("--readers", type=int, default=10)
    parser.add_argument("--profile", choices=("healthy", "mixed", "slow"), default="healthy")
    options = parser.parse_args()
    if options.seconds < 60 or not 1 <= options.monitors <= 1000 or not 1 <= options.readers <= 50:
        parser.error("Use at least 60 seconds, 1–1000 monitors, and 1–50 readers.")
    asyncio.run(benchmark(options), loop_factory=loop_factory())
