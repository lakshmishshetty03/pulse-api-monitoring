from dataclasses import dataclass
from datetime import datetime, timedelta
from time import monotonic
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    Uuid,
    and_,
    case,
    column,
    exists,
    insert,
    or_,
    select,
    update,
    values,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .api import bump
from .db import db_now
from .schema import channels, configs, deliveries, events, incidents, monitors, results, windows

CLEAR_LEASE = {"lease_token": None, "lease_expires_at": None, "claimed_slot": None}
RESET_STREAK = {"fail_streak": 0, "success_streak": 0, "streak_started_at": None}


def schedule_start(mid, now, interval):
    return now + timedelta(seconds=mid.int % interval)


def latest_slot(first, now, interval):
    step = timedelta(seconds=interval)
    return first + max(0, (now - first) // step) * step


def effective_end():
    return case(
        (
            windows.c.cancelled_at.is_not(None),
            case(
                (windows.c.cancelled_at < windows.c.ends_at, windows.c.cancelled_at),
                else_=windows.c.ends_at,
            ),
        ),
        else_=windows.c.ends_at,
    )


def maintenance_at(monitor_id, instant):
    return exists(
        select(windows.c.id).where(
            windows.c.monitor_id == monitor_id,
            windows.c.starts_at <= instant,
            effective_end() > instant,
        )
    )


@dataclass(frozen=True)
class ProbeResult:
    outcome: str
    reason: str
    started_at: datetime
    duration_ms: int
    status_code: int | None = None
    latency_ms: int | None = None


@dataclass(frozen=True)
class Evidence:
    health: str
    fail_streak: int = 0
    success_streak: int = 0
    streak_started_at: datetime | None = None
    event: str | None = None


def advance(monitor, *, outcome, slot, fail_threshold, recover_threshold, opened, reset):
    previous_fail = 0 if reset else monitor.fail_streak
    previous_success = 0 if reset else monitor.success_streak
    previous_start = None if reset else monitor.streak_started_at
    if outcome == "unknown":
        health = (
            "down" if opened else ("pending" if monitor.health == "suspected" else monitor.health)
        )
        return Evidence(health)
    if outcome == "fail":
        count = previous_fail + 1
        first = previous_start if previous_fail else slot
        if opened:
            return Evidence(
                "down",
                count,
                streak_started_at=first,
                event="recovery_interrupted" if previous_success else None,
            )
        if count >= fail_threshold:
            return Evidence("down", count, streak_started_at=first, event="opened")
        return Evidence("suspected", count, streak_started_at=first)
    health = "degraded" if outcome == "slow" else "healthy"
    if not opened:
        return Evidence(health)
    count = previous_success + 1
    first = previous_start if previous_success else slot
    if count >= recover_threshold:
        return Evidence(health, success_streak=count, streak_started_at=first, event="recovered")
    return Evidence(
        "recovering",
        success_streak=count,
        streak_started_at=first,
        event="recovery_started" if count == 1 else None,
    )


async def append_event(session, wid, iid, kind, at, actor=None, **details):
    event_id = uuid4()
    await session.execute(
        insert(events).values(
            id=event_id,
            workspace_id=wid,
            incident_id=iid,
            kind=kind,
            occurred_at=at,
            actor_id=actor,
            details=details,
        )
    )
    if kind not in {"opened", "recovered"}:
        return event_id
    preference = channels.c.on_open if kind == "opened" else channels.c.on_recover
    recipients = (
        await session.execute(
            select(channels.c.id, channels.c.kind).where(
                channels.c.workspace_id == wid,
                channels.c.enabled,
                channels.c.archived_at.is_(None),
                preference,
            )
        )
    ).all()
    if recipients:
        await session.execute(
            insert(deliveries),
            [
                {
                    "id": uuid4(),
                    "workspace_id": wid,
                    "event_id": event_id,
                    "channel_id": channel.id,
                    "state": "sent" if channel.kind == "in_app" else "queued",
                    "sent_at": at if channel.kind == "in_app" else None,
                    "next_attempt_at": at,
                }
                for channel in recipients
            ],
        )
    return event_id


async def claim(session, limit):
    now = await db_now(session)
    sampled_clock = monotonic()
    query = (
        select(monitors, *[configs.c[name] for name in CONFIG_FIELDS])
        .join(
            configs,
            and_(
                configs.c.monitor_id == monitors.c.id,
                configs.c.version == monitors.c.config_version,
            ),
        )
        .where(
            monitors.c.archived_at.is_(None),
            monitors.c.paused_at.is_(None),
            monitors.c.next_due_at <= now,
            or_(monitors.c.lease_expires_at.is_(None), monitors.c.lease_expires_at <= now),
        )
        .order_by(monitors.c.next_due_at, monitors.c.id)
        .limit(limit)
        .with_for_update(of=monitors, skip_locked=True)
    )
    claimed = []
    for row in (await session.execute(query)).mappings():
        slot = latest_slot(row.next_due_at, now, row.interval_s)
        token = uuid4()
        claimed.append(
            {
                **row,
                "lease_token": token,
                "claimed_slot": slot,
                "claimed_at": now,
                "claim_clock": sampled_clock,
            }
        )
    if claimed:
        leases = values(
            column("monitor_id", Uuid),
            column("token", Uuid),
            column("slot", DateTime(timezone=True)),
            name="leases",
        ).data([(job["id"], job["lease_token"], job["claimed_slot"]) for job in claimed])
        await session.execute(
            update(monitors)
            .where(monitors.c.id == leases.c.monitor_id)
            .values(
                lease_token=leases.c.token,
                lease_expires_at=now + timedelta(seconds=30),
                claimed_slot=leases.c.slot,
            )
        )
    return claimed


CONFIG_FIELDS = (
    "method",
    "interval_s",
    "timeout_ms",
    "expected_codes",
    "slow_ms",
    "fail_threshold",
    "recover_threshold",
    "assertion",
    "headers",
)


async def finalize(session, job, observation: ProbeResult):
    monitor = (
        (
            await session.execute(
                select(monitors).where(monitors.c.id == job["id"]).with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )
    now = await db_now(session)
    if (
        not monitor
        or monitor.lease_token != job["lease_token"]
        or monitor.config_version != job["config_version"]
        or monitor.lease_expires_at <= now
    ):
        return False

    slot = job["claimed_slot"]
    interval = timedelta(seconds=job["interval_s"])
    omitted = (slot - monitor.next_due_at) // interval
    maintenance = await session.scalar(select(maintenance_at(monitor.id, slot)))
    inserted = await session.scalar(
        pg_insert(results)
        .values(
            workspace_id=monitor.workspace_id,
            monitor_id=monitor.id,
            scheduled_at=slot,
            config_version=monitor.config_version,
            started_at=observation.started_at,
            finished_at=max(now, observation.started_at),
            outcome=observation.outcome,
            reason=observation.reason,
            status_code=observation.status_code,
            latency_ms=observation.latency_ms,
            duration_ms=observation.duration_ms,
            omitted_slots=omitted,
            maintenance=maintenance,
        )
        .on_conflict_do_nothing()
        .returning(results.c.monitor_id)
    )
    if inserted is None:
        return False

    active = (
        (
            await session.execute(
                select(incidents)
                .where(
                    incidents.c.monitor_id == monitor.id,
                    incidents.c.resolved_at.is_(None),
                )
                .with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )
    interrupted = monitor.last_evaluated_slot is not None and await session.scalar(
        select(
            exists(
                select(windows.c.id).where(
                    windows.c.monitor_id == monitor.id,
                    windows.c.starts_at <= slot,
                    effective_end() > monitor.last_evaluated_slot,
                    effective_end() > windows.c.starts_at,
                )
            )
        )
    )
    evidence = advance(
        monitor,
        outcome="unknown" if maintenance else observation.outcome,
        slot=slot,
        fail_threshold=job["fail_threshold"],
        recover_threshold=job["recover_threshold"],
        opened=active is not None,
        reset=bool(
            omitted
            or interrupted
            or (monitor.last_evaluated_slot and monitor.last_evaluated_slot + interval != slot)
        ),
    )
    if evidence.event:
        iid = active.id if active else uuid4()
        if evidence.event == "opened":
            await session.execute(
                insert(incidents).values(
                    id=iid,
                    workspace_id=monitor.workspace_id,
                    monitor_id=monitor.id,
                    first_failure_at=evidence.streak_started_at,
                    opened_at=now,
                )
            )
        elif evidence.event == "recovered":
            await session.execute(
                update(incidents)
                .where(incidents.c.id == iid)
                .values(
                    first_recovery_at=evidence.streak_started_at,
                    resolved_at=now,
                    resolution_reason="recovered",
                )
            )
        await append_event(
            session,
            monitor.workspace_id,
            iid,
            evidence.event,
            now,
            slot=slot.isoformat(),
            reason=observation.reason,
            config_version=monitor.config_version,
            failures=evidence.fail_streak,
            successes=evidence.success_streak,
            failure_threshold=job["fail_threshold"],
            recovery_threshold=job["recover_threshold"],
        )
    next_slot = latest_slot(slot, now, job["interval_s"]) + interval
    await session.execute(
        update(monitors)
        .where(monitors.c.id == monitor.id)
        .values(
            health=evidence.health,
            fail_streak=evidence.fail_streak,
            success_streak=evidence.success_streak,
            streak_started_at=evidence.streak_started_at,
            last_evaluated_slot=slot,
            next_due_at=next_slot,
            **CLEAR_LEASE,
        )
    )
    await bump(session, monitor.workspace_id)
    return True


async def archive_monitor(session, monitor, actor, now):
    await session.execute(
        update(monitors)
        .where(monitors.c.id == monitor.id)
        .values(
            archived_at=now,
            paused_at=now,
            **CLEAR_LEASE,
            **RESET_STREAK,
        )
    )
    iid = await session.scalar(
        update(incidents)
        .where(
            incidents.c.monitor_id == monitor.id,
            incidents.c.resolved_at.is_(None),
        )
        .values(resolved_at=now, resolution_reason="archived")
        .returning(incidents.c.id)
    )
    if iid:
        await append_event(session, monitor.workspace_id, iid, "archived", now, actor)
