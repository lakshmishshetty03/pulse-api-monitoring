import asyncio
import json
import logging
import signal
import smtplib
from datetime import timedelta
from email.message import EmailMessage
from time import monotonic
from uuid import uuid4

import httpx
from sqlalchemy import delete, exists, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError

from .api import bump
from .db import connect, db_now
from .monitoring import claim, finalize
from .probe import canary, probe
from .runtime import loop_factory
from .schema import (
    attempts,
    audit,
    channels,
    deliveries,
    events,
    heartbeats,
    idempotency,
    invites,
    results,
)
from .settings import Settings

log = logging.getLogger("pulse.worker")
DELAYS = (30, 120, 600)


def send_mail(settings, job):
    message = EmailMessage()
    message["From"] = "pulse@example.test"
    message["To"] = "operator@example.test"
    message["Subject"] = f"Pulse incident {job.kind}"
    message["Message-ID"] = f"<{job.id}@pulse.local>"
    message.set_content(f"Incident {job.incident_id} was {job.kind}. View its evidence in Pulse.")
    with smtplib.SMTP(settings.mailpit_host, settings.mailpit_port, timeout=5) as smtp:
        smtp.send_message(message)


async def dispatch(sessions, settings):
    if not settings.mailpit_enabled:
        return
    async with sessions.begin() as session:
        now = await db_now(session)
        job = (
            (
                await session.execute(
                    select(
                        deliveries,
                        events.c.kind,
                        events.c.incident_id,
                        channels.c.enabled,
                        channels.c.archived_at,
                    )
                    .join(events, events.c.id == deliveries.c.event_id)
                    .join(channels, channels.c.id == deliveries.c.channel_id)
                    .where(
                        deliveries.c.state == "queued",
                        deliveries.c.next_attempt_at <= now,
                        or_(
                            deliveries.c.lease_expires_at.is_(None),
                            deliveries.c.lease_expires_at <= now,
                        ),
                    )
                    .order_by(deliveries.c.next_attempt_at, deliveries.c.id)
                    .limit(1)
                    .with_for_update(of=deliveries, skip_locked=True)
                )
            )
            .mappings()
            .one_or_none()
        )
        if not job:
            return
        if not job.enabled or job.archived_at:
            await session.execute(
                update(deliveries).where(deliveries.c.id == job.id).values(state="suppressed")
            )
            return
        if job.kind == "recovered":
            opening = await session.scalar(
                select(deliveries.c.state)
                .join(events, events.c.id == deliveries.c.event_id)
                .where(
                    events.c.incident_id == job.incident_id,
                    events.c.kind == "opened",
                    deliveries.c.channel_id == job.channel_id,
                )
            )
            if opening == "queued":
                await session.execute(
                    update(deliveries)
                    .where(deliveries.c.id == job.id)
                    .values(next_attempt_at=now + timedelta(seconds=15))
                )
                return
            if opening != "sent":
                await session.execute(
                    update(deliveries).where(deliveries.c.id == job.id).values(state="suppressed")
                )
                return
        lease = uuid4()
        await session.execute(
            update(deliveries)
            .where(deliveries.c.id == job.id)
            .values(lease_token=lease, lease_expires_at=now + timedelta(seconds=30))
        )

    error = None
    retryable = True
    try:
        await asyncio.to_thread(send_mail, settings, job)
    except smtplib.SMTPResponseException as exc:
        retryable = exc.smtp_code < 500
        error = "smtp_temporary" if retryable else "smtp_permanent"
    except (OSError, smtplib.SMTPException):
        error = "smtp_unavailable"

    async with sessions.begin() as session:
        now = await db_now(session)
        attempt = job.attempt_count + 1
        retry = error is not None and retryable and attempt <= len(DELAYS)
        state = "queued" if retry else ("failed" if error else "sent")
        applied = await session.scalar(
            update(deliveries)
            .where(
                deliveries.c.id == job.id,
                deliveries.c.lease_token == lease,
                deliveries.c.lease_expires_at > now,
            )
            .values(
                state=state,
                attempt_count=attempt,
                lease_token=None,
                lease_expires_at=None,
                next_attempt_at=now + timedelta(seconds=DELAYS[attempt - 1]) if retry else now,
                sent_at=None if error else now,
            )
            .returning(deliveries.c.id)
        )
        if applied:
            await session.execute(
                insert(attempts).values(
                    delivery_id=job.id,
                    attempt_no=attempt,
                    attempted_at=now,
                    result="failed" if error else "sent",
                    error_code=error,
                )
            )
            await bump(session, job.workspace_id)


async def prune(session, now, retention):
    expiry_columns = (
        (results, results.c.scheduled_at, retention),
        (audit, audit.c.occurred_at, 180),
        (idempotency, idempotency.c.expires_at, 0),
        (invites, invites.c.expires_at, 30),
        (heartbeats, heartbeats.c.seen_at, 1),
    )
    # PostgreSQL's physical tuple identity is used only within each bounded delete statement.
    from sqlalchemy import literal_column

    tid = literal_column("ctid")
    for table, column, days in expiry_columns:
        victims = (
            select(tid)
            .select_from(table)
            .where(column < now - timedelta(days=days))
            .limit(250)
            .with_for_update(skip_locked=True)
        )
        await session.execute(delete(table).where(tid.in_(victims)))
    old_deliveries = (
        select(deliveries.c.id)
        .where(deliveries.c.created_at < now - timedelta(days=90), deliveries.c.state != "queued")
        .limit(250)
        .with_for_update(skip_locked=True)
    )
    await session.execute(delete(deliveries).where(deliveries.c.id.in_(old_deliveries)))
    from .schema import incidents

    old_incidents = (
        select(incidents.c.id)
        .where(
            incidents.c.resolved_at < now - timedelta(days=180),
            ~exists(
                select(deliveries.c.id)
                .join(events, events.c.id == deliveries.c.event_id)
                .where(events.c.incident_id == incidents.c.id)
            ),
        )
        .limit(250)
        .with_for_update(skip_locked=True)
    )
    ids = list((await session.scalars(old_incidents)).all())
    if ids:
        await session.execute(delete(events).where(events.c.incident_id.in_(ids)))
        await session.execute(delete(incidents).where(incidents.c.id.in_(ids)))


async def sleep_or_stop(stop, seconds):
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


async def run(settings, stop):
    engine, sessions = connect(settings)
    worker_id = uuid4()
    tasks = set()
    concurrency = min(settings.worker_slots, settings.host_slots)
    health = False
    next_heartbeat = next_prune = 0.0

    async def execute(client, job, canary_ok):
        observation = await probe(client, settings, job, canary_ok)
        try:
            async with sessions.begin() as session:
                saved = await finalize(session, job, observation)
            log.info(
                json.dumps(
                    {
                        "event": "check_finished",
                        "monitor": str(job["id"]),
                        "outcome": observation.outcome,
                        "reason": observation.reason,
                        "duration_ms": observation.duration_ms,
                        "saved": saved,
                    }
                )
            )
        except SQLAlchemyError:
            log.warning('{"event":"check_commit_unavailable"}')

    async def deliver():
        while not stop.is_set():
            try:
                await dispatch(sessions, settings)
            except SQLAlchemyError:
                log.warning('{"event":"delivery_database_unavailable"}')
            await sleep_or_stop(stop, 1)

    delivery_task = asyncio.create_task(deliver()) if settings.mailpit_enabled else None
    try:
        async with httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            limits=httpx.Limits(
                max_connections=concurrency + 1, max_keepalive_connections=concurrency + 1
            ),
        ) as client:
            try:
                delay = 1
                while not stop.is_set():
                    completed = {task for task in tasks if task.done()}
                    for task in completed:
                        if task.exception():
                            log.error(
                                '{"event":"probe_failed_unexpectedly"}', exc_info=task.exception()
                            )
                    tasks.difference_update(completed)
                    try:
                        if monotonic() >= next_heartbeat:
                            health = await canary(client, settings)
                            async with sessions.begin() as session:
                                now = await db_now(session)
                                await session.execute(
                                    pg_insert(heartbeats)
                                    .values(
                                        id=worker_id,
                                        seen_at=now,
                                        canary_ok=health,
                                    )
                                    .on_conflict_do_update(
                                        index_elements=[heartbeats.c.id],
                                        set_={"seen_at": now, "canary_ok": health},
                                    )
                                )
                            next_heartbeat = monotonic() + 15
                        if monotonic() >= next_prune:
                            async with sessions.begin() as session:
                                await prune(session, await db_now(session), settings.retention_days)
                            next_prune = monotonic() + 300
                        capacity = concurrency - len(tasks)
                        if capacity:
                            async with sessions.begin() as session:
                                jobs = await claim(session, capacity)
                            for job in jobs:
                                tasks.add(asyncio.create_task(execute(client, job, health)))
                            delay = 1 if jobs or tasks else min(delay + 1, 5)
                        else:
                            delay = 1
                    except SQLAlchemyError:
                        delay = 5
                        log.warning('{"event":"scheduler_database_unavailable"}')
                    await sleep_or_stop(stop, delay)
            finally:
                draining = tasks | ({delivery_task} if delivery_task else set())
                if draining:
                    _, pending = await asyncio.wait(draining, timeout=15)
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*draining, return_exceptions=True)
    finally:
        await engine.dispose()


async def main():
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if sig := getattr(signal, name, None):
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    await run(Settings(), stop)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(main(), loop_factory=loop_factory())
