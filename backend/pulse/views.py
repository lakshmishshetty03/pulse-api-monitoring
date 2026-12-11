from collections import Counter
from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Request
from pydantic import Field, ValidationError
from sqlalchemy import delete, func, insert, select, update

from .analytics import report
from .api import DB, WORKSPACE, Limit, bump, create_once, fail, log, one, paginate, role_for
from .auth import Identity
from .contracts import Input, Name, Severity, SeverityInput, WindowInput, WindowPatch
from .db import db_now
from .monitoring import append_event
from .outputs import (
    AnalyticsOutput,
    ChannelOutput,
    CursorPage,
    DashboardOutput,
    DeliveryDetails,
    DeliveryOutput,
    EventOutput,
    IncidentOutput,
    PublicDemo,
    PublicStatus,
    StatusPageOutput,
    WindowOutput,
)
from .resources import authorize_write, lock_workspace, monitor_projection, monitor_query, monitored
from .schema import (
    attempts,
    channels,
    components,
    deliveries,
    events,
    heartbeats,
    incidents,
    monitors,
    pages,
    results,
    windows,
    workspaces,
)

router = APIRouter()


@router.get("/targets")
async def allowed_targets(user: Identity):
    from .settings import FIXTURES

    return {"items": list(FIXTURES)}


@router.get(WORKSPACE + "/dashboard", response_model=DashboardOutput)
async def dashboard(wid: UUID, user: Identity, session: DB, project_id: UUID | None = None):
    await role_for(session, wid, user.id)
    now = await db_now(session)
    query = monitor_projection(now).where(
        monitors.c.workspace_id == wid, monitors.c.archived_at.is_(None)
    )
    if project_id:
        query = query.where(monitors.c.project_id == project_id)
    monitor_rows = [monitored(row, now) for row in (await session.execute(query)).mappings()]
    ids = [row["id"] for row in monitor_rows]
    recent = (
        await session.execute(
            select(incidents)
            .where(incidents.c.workspace_id == wid, incidents.c.monitor_id.in_(ids))
            .order_by(incidents.c.opened_at.desc())
            .limit(8)
        )
    ).mappings()
    revision = await session.scalar(select(workspaces.c.revision).where(workspaces.c.id == wid))
    heartbeat = (
        (
            await session.execute(
                select(heartbeats.c.seen_at, heartbeats.c.canary_ok)
                .order_by(heartbeats.c.seen_at.desc())
                .limit(1)
            )
        )
        .mappings()
        .first()
    )
    return {
        "counts": dict(Counter(row["status"] for row in monitor_rows)),
        "monitors": monitor_rows,
        "recent_incidents": [dict(row) for row in recent],
        "revision": revision,
        "observed_at": now,
        "worker": dict(heartbeat) if heartbeat else None,
    }


@router.get(WORKSPACE + "/monitors/{mid}/analytics", response_model=AnalyticsOutput)
async def analytics(
    wid: UUID,
    mid: UUID,
    user: Identity,
    session: DB,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
    bucket: int = 60,
    availability_target: Annotated[float | None, Query(gt=0, le=100)] = None,
):
    await role_for(session, wid, user.id)
    monitor = await one(
        session, select(monitors).where(monitors.c.workspace_id == wid, monitors.c.id == mid)
    )
    now = await db_now(session)
    if any(value is not None and value.utcoffset() is None for value in (start, end)):
        fail(422, "timezone_required")
    if bucket not in {5, 15, 30, 60, 240, 1440}:
        fail(422, "invalid_bucket")
    end = min(end or now, now)
    start = start or end - timedelta(days=1)
    if (
        end <= start
        or end - start > timedelta(days=30)
        or (end - start) / timedelta(minutes=bucket) > 720
    ):
        fail(422, "range_too_large")
    return await report(session, monitor, start, end, bucket, availability_target)


def incident_query(wid, iid):
    return select(incidents).where(incidents.c.workspace_id == wid, incidents.c.id == iid)


@router.get(WORKSPACE + "/incidents", response_model=CursorPage[IncidentOutput])
async def list_incidents(
    wid: UUID,
    user: Identity,
    session: DB,
    cursor: str | None = None,
    limit: Limit = 50,
    state: Literal["open", "resolved"] | None = None,
    severity: Severity | None = None,
    monitor_id: UUID | None = None,
):
    await role_for(session, wid, user.id)
    query = (
        select(incidents, monitors.c.name.label("monitor_name"))
        .join(monitors, monitors.c.id == incidents.c.monitor_id)
        .where(incidents.c.workspace_id == wid)
    )
    if state:
        query = query.where(
            incidents.c.resolved_at.is_(None)
            if state == "open"
            else incidents.c.resolved_at.is_not(None)
        )
    if severity:
        query = query.where(incidents.c.severity == severity)
    if monitor_id:
        query = query.where(incidents.c.monitor_id == monitor_id)
    return await paginate(session, query, (incidents.c.opened_at, incidents.c.id), cursor, limit)


@router.get(WORKSPACE + "/incidents/{iid}", response_model=IncidentOutput)
async def get_incident(wid: UUID, iid: UUID, user: Identity, session: DB):
    await role_for(session, wid, user.id)
    return dict(await one(session, incident_query(wid, iid)))


@router.get(WORKSPACE + "/incidents/{iid}/events", response_model=CursorPage[EventOutput])
async def incident_events(
    wid: UUID, iid: UUID, user: Identity, session: DB, cursor: str | None = None, limit: Limit = 50
):
    await role_for(session, wid, user.id)
    await one(session, incident_query(wid, iid))
    query = select(events).where(events.c.workspace_id == wid, events.c.incident_id == iid)
    return await paginate(session, query, (events.c.occurred_at, events.c.id), cursor, limit)


@router.put(WORKSPACE + "/incidents/{iid}/acknowledgement", response_model=IncidentOutput)
async def acknowledge(wid: UUID, iid: UUID, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    row = await one(session, incident_query(wid, iid).with_for_update())
    if row.acknowledged_at:
        return dict(row)
    if row.resolved_at:
        fail(409, "incident_resolved")
    now = await db_now(session)
    await append_event(session, wid, iid, "acknowledged", now, user.id)
    await bump(session, wid)
    return dict(
        await one(
            session,
            update(incidents)
            .where(incidents.c.id == iid)
            .values(acknowledged_at=now, acknowledged_by=user.id)
            .returning(incidents),
        )
    )


@router.patch(WORKSPACE + "/incidents/{iid}/severity", response_model=IncidentOutput)
async def set_severity(
    wid: UUID, iid: UUID, body: SeverityInput, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    row = await one(session, incident_query(wid, iid).with_for_update())
    if row.severity == body.severity:
        return dict(row)
    await append_event(
        session,
        wid,
        iid,
        "severity_changed",
        await db_now(session),
        user.id,
        severity=body.severity,
    )
    await bump(session, wid)
    return dict(
        await one(
            session,
            update(incidents)
            .where(incidents.c.id == iid)
            .values(severity=body.severity)
            .returning(incidents),
        )
    )


@router.get(WORKSPACE + "/maintenance-windows", response_model=CursorPage[WindowOutput])
async def list_windows(
    wid: UUID,
    user: Identity,
    session: DB,
    cursor: str | None = None,
    limit: Limit = 50,
    monitor_id: UUID | None = None,
):
    await role_for(session, wid, user.id)
    query = (
        select(windows, monitors.c.name.label("monitor_name"))
        .join(monitors, monitors.c.id == windows.c.monitor_id)
        .where(windows.c.workspace_id == wid)
    )
    if monitor_id:
        query = query.where(windows.c.monitor_id == monitor_id)
    return await paginate(session, query, (windows.c.starts_at, windows.c.id), cursor, limit)


@router.post(WORKSPACE + "/maintenance-windows", status_code=201, response_model=WindowOutput)
async def create_window(
    wid: UUID, body: WindowInput, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    await one(session, monitor_query(wid, body.monitor_id).with_for_update())
    await one(session, lock_workspace(wid))

    async def create():
        if body.starts_at < await db_now(session):
            fail(422, "maintenance_must_start_in_future")
        row = await one(
            session,
            insert(windows)
            .values(id=uuid4(), workspace_id=wid, **body.model_dump())
            .returning(windows),
        )
        await log(session, wid, user.id, "scheduled", "maintenance", row.id)
        await bump(session, wid)
        return dict(row)

    return await create_once(session, request, wid, user.id, "create_window", body, create)


async def lock_window(session, wid, window_id):
    query = select(windows).where(windows.c.workspace_id == wid, windows.c.id == window_id)
    window = await one(session, query)
    await one(session, monitor_query(wid, window.monitor_id).with_for_update())
    return await one(session, query.with_for_update())


@router.patch(WORKSPACE + "/maintenance-windows/{window_id}", response_model=WindowOutput)
async def edit_window(
    wid: UUID, window_id: UUID, body: WindowPatch, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    row = await lock_window(session, wid, window_id)
    now = await db_now(session)
    if row.starts_at <= now or row.cancelled_at:
        fail(409, "past_window")
    try:
        replacement = WindowInput.model_validate(
            {
                **{key: row[key] for key in WindowInput.model_fields},
                **body.model_dump(exclude_unset=True),
            }
        )
    except ValidationError:
        fail(422, "invalid_window")
    if replacement.starts_at < now:
        fail(422, "maintenance_must_start_in_future")
    await log(session, wid, user.id, "updated", "maintenance", window_id)
    await bump(session, wid)
    return dict(
        await one(
            session,
            update(windows)
            .where(windows.c.id == window_id)
            .values(**replacement.model_dump())
            .returning(windows),
        )
    )


@router.delete(WORKSPACE + "/maintenance-windows/{window_id}", status_code=204)
async def cancel_window(wid: UUID, window_id: UUID, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    row = await lock_window(session, wid, window_id)
    now = await db_now(session)
    if row.cancelled_at:
        return
    if row.ends_at <= now:
        fail(409, "past_window")
    await session.execute(update(windows).where(windows.c.id == window_id).values(cancelled_at=now))
    await log(session, wid, user.id, "cancelled", "maintenance", window_id)
    await bump(session, wid)


class ComponentInput(Input):
    monitor_id: UUID
    display_name: Name


class PageInput(Input):
    slug: str = Field(min_length=3, max_length=48, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    title: Name
    description: str = Field("", max_length=320)
    accent: Literal["cobalt", "teal", "violet"] = "cobalt"
    components: list[ComponentInput] = Field(default_factory=list, max_length=15)


class Publication(Input):
    published: bool


async def replace_components(session, wid, page_id, definitions):
    ids = [component.monitor_id for component in definitions]
    if len(set(ids)) != len(ids):
        fail(422, "duplicate_components")
    found = await session.scalar(
        select(func.count())
        .select_from(monitors)
        .where(
            monitors.c.workspace_id == wid, monitors.c.id.in_(ids), monitors.c.archived_at.is_(None)
        )
    )
    if found != len(ids):
        fail(404, "monitor_not_found")
    await session.execute(delete(components).where(components.c.status_page_id == page_id))
    if definitions:
        await session.execute(
            insert(components),
            [
                dict(workspace_id=wid, status_page_id=page_id, position=i, **row.model_dump())
                for i, row in enumerate(definitions)
            ],
        )


async def page_query(session, wid, page_id, lock=False):
    query = select(pages).where(
        pages.c.workspace_id == wid, pages.c.id == page_id, pages.c.archived_at.is_(None)
    )
    return await one(session, query.with_for_update() if lock else query)


async def page_view(session, row):
    attached = (
        await session.execute(
            select(components.c.monitor_id, components.c.display_name)
            .where(components.c.status_page_id == row.id)
            .order_by(components.c.position)
        )
    ).mappings()
    return {**row, "components": [dict(component) for component in attached]}


@router.get(WORKSPACE + "/status-pages", response_model=CursorPage[StatusPageOutput])
async def list_pages(
    wid: UUID, user: Identity, session: DB, cursor: str | None = None, limit: Limit = 50
):
    await role_for(session, wid, user.id)
    query = select(pages).where(pages.c.workspace_id == wid, pages.c.archived_at.is_(None))
    return await paginate(session, query, (pages.c.created_at, pages.c.id), cursor, limit)


@router.post(WORKSPACE + "/status-pages", status_code=201, response_model=StatusPageOutput)
async def create_page(wid: UUID, body: PageInput, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    await one(session, lock_workspace(wid))

    async def create():
        row = await one(
            session,
            insert(pages)
            .values(id=uuid4(), workspace_id=wid, **body.model_dump(exclude={"components"}))
            .returning(pages),
        )
        await replace_components(session, wid, row.id, body.components)
        await bump(session, wid)
        return await page_view(session, row)

    return await create_once(session, request, wid, user.id, "create_page", body, create)


@router.get(WORKSPACE + "/status-pages/{page_id}", response_model=StatusPageOutput)
async def get_page(wid: UUID, page_id: UUID, user: Identity, session: DB):
    await role_for(session, wid, user.id)
    return await page_view(session, await page_query(session, wid, page_id))


@router.patch(WORKSPACE + "/status-pages/{page_id}", response_model=StatusPageOutput)
async def edit_page(
    wid: UUID, page_id: UUID, body: PageInput, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    row = await page_query(session, wid, page_id, lock=True)
    if row.published_at and not body.components:
        fail(422, "no_components")
    await replace_components(session, wid, page_id, body.components)
    await bump(session, wid)
    return await page_view(
        session,
        await one(
            session,
            update(pages)
            .where(pages.c.id == page_id)
            .values(**body.model_dump(exclude={"components"}))
            .returning(pages),
        ),
    )


@router.put(WORKSPACE + "/status-pages/{page_id}/publication", response_model=StatusPageOutput)
async def publish_page(
    wid: UUID, page_id: UUID, body: Publication, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    row = await page_query(session, wid, page_id, lock=True)
    if body.published and not await session.scalar(
        select(components.c.monitor_id)
        .join(monitors, monitors.c.id == components.c.monitor_id)
        .where(components.c.status_page_id == page_id, monitors.c.archived_at.is_(None))
        .limit(1)
    ):
        fail(422, "no_components")
    if bool(row.published_at) != body.published:
        row = await one(
            session,
            update(pages)
            .where(pages.c.id == page_id)
            .values(published_at=await db_now(session) if body.published else None)
            .returning(pages),
        )
        await log(
            session,
            wid,
            user.id,
            "published" if body.published else "unpublished",
            "status_page",
            page_id,
        )
        await bump(session, wid)
    return await page_view(session, row)


@router.delete(WORKSPACE + "/status-pages/{page_id}", status_code=204)
async def archive_page(wid: UUID, page_id: UUID, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    await page_query(session, wid, page_id, lock=True)
    await session.execute(
        update(pages)
        .where(pages.c.id == page_id)
        .values(archived_at=await db_now(session), published_at=None)
    )
    await log(session, wid, user.id, "archived", "status_page", page_id)
    await bump(session, wid)


async def public_data(slug, session, demo=False):
    page = await one(
        session,
        select(pages).where(
            pages.c.slug == slug, pages.c.published_at.is_not(None), pages.c.archived_at.is_(None)
        ),
        "status_page_not_found",
    )
    now = await db_now(session)
    entries = (
        await session.execute(
            monitor_projection(now)
            .join(components, components.c.monitor_id == monitors.c.id)
            .add_columns(components.c.display_name)
            .where(components.c.status_page_id == page.id, monitors.c.archived_at.is_(None))
            .order_by(components.c.position)
        )
    ).mappings()
    safe_components, summaries = [], []
    for internal in entries:
        row = monitored(internal, now)
        label = row["display_name"]
        safe = {
            "name": label,
            "status": row["status"],
            "last_observed_at": row["last_evaluated_slot"],
        }
        if demo:
            observations = (
                await session.execute(
                    select(
                        results.c.scheduled_at,
                        results.c.latency_ms,
                        results.c.outcome,
                        results.c.status_code,
                        results.c.reason,
                    )
                    .where(results.c.monitor_id == row["id"])
                    .order_by(results.c.scheduled_at.desc())
                    .limit(80)
                )
            ).mappings()
            safe.update(
                checks=[dict(item) for item in observations],
                latency_ms=row["latest_latency_ms"],
                interval_s=row["interval_s"],
            )
        episodes = (
            await session.execute(
                select(
                    incidents.c.id,
                    incidents.c.opened_at,
                    incidents.c.first_failure_at,
                    incidents.c.first_recovery_at,
                    incidents.c.resolved_at,
                    incidents.c.severity,
                    incidents.c.resolution_reason,
                )
                .where(incidents.c.monitor_id == row["id"])
                .order_by(incidents.c.opened_at.desc())
                .limit(5)
            )
        ).mappings()
        for episode in episodes:
            summary = {key: value for key, value in episode.items() if key != "id"}
            summary["name"] = label
            if demo:
                timeline = (
                    await session.execute(
                        select(events.c.kind, events.c.occurred_at, events.c.details)
                        .where(
                            events.c.incident_id == episode.id,
                            events.c.kind.in_(
                                ["opened", "recovered", "recovery_started", "recovery_interrupted"]
                            ),
                        )
                        .order_by(events.c.occurred_at)
                        .limit(30)
                    )
                ).mappings()
                summary["timeline"] = [dict(item) for item in timeline]
            summaries.append(summary)
        safe_components.append(safe)
    summaries.sort(key=lambda item: item["opened_at"], reverse=True)
    observed = max(
        (row["last_observed_at"] for row in safe_components if row["last_observed_at"]),
        default=None,
    )
    return {
        "title": page.title,
        "description": page.description,
        "accent": page.accent,
        "components": safe_components,
        "incidents": summaries[:10],
        "observed_at": observed,
        "sampled_at": now,
    }


@router.get(
    "/public/status-pages/{slug}", response_model=PublicStatus, response_model_exclude_unset=True
)
async def public_status(slug: str, request: Request, session: DB):
    request.app.state.rate_limit.hit(request, "public", 90)
    return await public_data(slug, session)


@router.get("/public/demo", response_model=PublicDemo, response_model_exclude_unset=True)
async def public_demo(request: Request, session: DB):
    request.app.state.rate_limit.hit(request, "public", 90)
    return {
        "mode": "live",
        **await public_data(request.app.state.settings.demo_slug, session, demo=True),
    }


class ChannelInput(Input):
    kind: Literal["in_app", "mailpit"]
    label: Name
    enabled: bool = True
    on_open: bool = True
    on_recover: bool = True


class ChannelPatch(Input):
    label: Name | None = None
    enabled: bool | None = None
    on_open: bool | None = None
    on_recover: bool | None = None


@router.get(WORKSPACE + "/notification-channels", response_model=CursorPage[ChannelOutput])
async def list_channels(
    wid: UUID, user: Identity, session: DB, cursor: str | None = None, limit: Limit = 50
):
    await role_for(session, wid, user.id, {"admin", "owner"})
    return await paginate(
        session,
        select(channels).where(channels.c.workspace_id == wid, channels.c.archived_at.is_(None)),
        (channels.c.created_at, channels.c.id),
        cursor,
        limit,
    )


@router.post(WORKSPACE + "/notification-channels", status_code=201, response_model=ChannelOutput)
async def create_channel(
    wid: UUID, body: ChannelInput, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    if body.kind == "mailpit" and not request.app.state.settings.mailpit_enabled:
        fail(422, "mailpit_disabled")
    await one(session, lock_workspace(wid))

    async def create():
        return dict(
            await one(
                session,
                insert(channels)
                .values(id=uuid4(), workspace_id=wid, **body.model_dump())
                .returning(channels),
            )
        )

    return await create_once(session, request, wid, user.id, "create_channel", body, create)


@router.patch(WORKSPACE + "/notification-channels/{cid}", response_model=ChannelOutput)
async def edit_channel(
    wid: UUID, cid: UUID, body: ChannelPatch, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    where = (channels.c.workspace_id == wid, channels.c.id == cid, channels.c.archived_at.is_(None))
    changes = body.model_dump(exclude_none=True)
    if not changes:
        return dict(await one(session, select(channels).where(*where)))
    return dict(
        await one(session, update(channels).where(*where).values(**changes).returning(channels))
    )


@router.delete(WORKSPACE + "/notification-channels/{cid}", status_code=204)
async def delete_channel(wid: UUID, cid: UUID, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    await one(
        session,
        update(channels)
        .where(
            channels.c.workspace_id == wid, channels.c.id == cid, channels.c.archived_at.is_(None)
        )
        .values(enabled=False, archived_at=await db_now(session))
        .returning(channels.c.id),
    )


@router.get(WORKSPACE + "/notifications", response_model=CursorPage[DeliveryOutput])
async def inbox(
    wid: UUID,
    user: Identity,
    session: DB,
    unread: bool = False,
    cursor: str | None = None,
    limit: Limit = 50,
):
    await role_for(session, wid, user.id)
    query = (
        select(deliveries, events.c.kind, events.c.incident_id)
        .join(events, events.c.id == deliveries.c.event_id)
        .join(channels, channels.c.id == deliveries.c.channel_id)
        .where(deliveries.c.workspace_id == wid, channels.c.kind == "in_app")
    )
    if unread:
        query = query.where(deliveries.c.read_at.is_(None))
    return await paginate(session, query, (deliveries.c.created_at, deliveries.c.id), cursor, limit)


@router.get(WORKSPACE + "/notification-deliveries/{delivery_id}", response_model=DeliveryDetails)
async def delivery_details(wid: UUID, delivery_id: UUID, user: Identity, session: DB):
    await role_for(session, wid, user.id, {"owner", "admin"})
    delivery = await one(
        session,
        select(deliveries).where(deliveries.c.id == delivery_id, deliveries.c.workspace_id == wid),
    )
    rows = (
        await session.execute(
            select(attempts)
            .where(attempts.c.delivery_id == delivery_id)
            .order_by(attempts.c.attempt_no)
        )
    ).mappings()
    return {"delivery": dict(delivery), "attempts": [dict(row) for row in rows]}


@router.put(WORKSPACE + "/notifications/{delivery_id}/read", status_code=204)
async def read_notification(
    wid: UUID, delivery_id: UUID, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    await one(
        session,
        update(deliveries)
        .where(
            deliveries.c.workspace_id == wid,
            deliveries.c.id == delivery_id,
            deliveries.c.channel_id.in_(select(channels.c.id).where(channels.c.kind == "in_app")),
        )
        .values(read_at=func.coalesce(deliveries.c.read_at, func.now()))
        .returning(deliveries.c.id),
    )
