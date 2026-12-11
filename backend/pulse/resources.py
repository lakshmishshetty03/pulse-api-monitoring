import secrets
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from pydantic import ValidationError
from sqlalchemy import and_, delete, exists, func, insert, select, true, update

from .api import DB, WORKSPACE, Limit, bump, create_once, fail, log, one, paginate, role_for
from .auth import Identity, Login, create_workspace, csrf_required, digest
from .contracts import Input, Monitor, MonitorInput, MonitorPatch, Named, Pause, ProbeConfig
from .db import db_now
from .monitoring import (
    CLEAR_LEASE,
    CONFIG_FIELDS,
    RESET_STREAK,
    archive_monitor,
    maintenance_at,
    schedule_start,
)
from .outputs import (
    CheckOutput,
    CursorPage,
    InvitationOutput,
    MemberOutput,
    ProjectOutput,
    WorkspaceOutput,
)
from .schema import (
    configs,
    incidents,
    invites,
    members,
    monitors,
    projects,
    results,
    users,
    workspaces,
)
from .settings import FIXTURES

router = APIRouter()
ADMINS = {"owner", "admin"}
OWNER = {"owner"}


async def authorize_write(request, session, wid, user, roles=ADMINS):
    csrf_required(request)
    await role_for(session, wid, user.id, roles)


def lock_workspace(wid):
    return select(workspaces).where(workspaces.c.id == wid).with_for_update(key_share=True)


def project_query(wid, pid):
    return select(projects).where(
        projects.c.workspace_id == wid, projects.c.id == pid, projects.c.archived_at.is_(None)
    )


def monitor_query(wid, mid):
    return select(monitors).where(
        monitors.c.workspace_id == wid, monitors.c.id == mid, monitors.c.archived_at.is_(None)
    )


def monitor_projection(now):
    latest = (
        select(
            results.c.outcome,
            results.c.latency_ms,
            results.c.config_version,
            results.c.scheduled_at,
        )
        .where(results.c.monitor_id == monitors.c.id)
        .order_by(results.c.scheduled_at.desc())
        .limit(1)
        .lateral()
    )
    return (
        select(
            monitors.c.id,
            monitors.c.workspace_id,
            monitors.c.project_id,
            monitors.c.name,
            monitors.c.target_key,
            monitors.c.config_version,
            monitors.c.health,
            monitors.c.phase_at,
            monitors.c.next_due_at,
            monitors.c.last_evaluated_slot,
            monitors.c.created_at,
            monitors.c.paused_at,
            monitors.c.archived_at,
            *[configs.c[field] for field in CONFIG_FIELDS],
            latest.c.scheduled_at.label("latest_slot"),
            latest.c.outcome.label("latest_outcome"),
            latest.c.config_version.label("latest_version"),
            latest.c.latency_ms.label("latest_latency_ms"),
            maintenance_at(monitors.c.id, now).label("maintenance"),
        )
        .join(
            configs,
            and_(
                configs.c.monitor_id == monitors.c.id,
                configs.c.version == monitors.c.config_version,
            ),
        )
        .outerjoin(latest, true())
    )


def monitored(row, now):
    value = dict(row)
    slot = value.pop("latest_slot")
    outcome = value.pop("latest_outcome")
    version = value.pop("latest_version")
    maintenance = value.pop("maintenance")
    if value["paused_at"]:
        status = "paused"
    elif maintenance:
        status = "maintenance"
    elif slot is None and now <= value["next_due_at"] + timedelta(seconds=15):
        status = "pending"
    elif (
        slot is None
        or outcome == "unknown"
        or version != value["config_version"]
        or now > slot + timedelta(seconds=value["interval_s"] + 15)
    ):
        status = "unknown"
    else:
        status = value["health"]
    value["status"] = status
    return value


async def get_monitor_view(session, wid, mid):
    now = await db_now(session)
    row = await one(
        session,
        monitor_projection(now).where(
            monitors.c.workspace_id == wid, monitors.c.id == mid, monitors.c.archived_at.is_(None)
        ),
    )
    return monitored(row, now)


@router.get("/workspaces", response_model=CursorPage[WorkspaceOutput])
async def list_workspaces(
    user: Identity, session: DB, cursor: str | None = None, limit: Limit = 50
):
    query = (
        select(workspaces, members.c.role)
        .join(members, members.c.workspace_id == workspaces.c.id)
        .where(members.c.user_id == user.id, workspaces.c.archived_at.is_(None))
    )
    return await paginate(session, query, (workspaces.c.created_at, workspaces.c.id), cursor, limit)


@router.post("/workspaces", status_code=201, response_model=WorkspaceOutput)
async def new_workspace(body: Named, request: Request, user: Identity, session: DB):
    csrf_required(request)
    await one(session, select(users.c.id).where(users.c.id == user.id).with_for_update())
    count = await session.scalar(
        select(func.count())
        .select_from(members)
        .where(members.c.user_id == user.id, members.c.role == "owner")
    )
    if count >= 10:
        fail(409, "quota_reached")
    return await create_workspace(session, user.id, body.name)


@router.get(WORKSPACE, response_model=WorkspaceOutput)
async def get_workspace(wid: UUID, user: Identity, session: DB):
    role = await role_for(session, wid, user.id)
    row = await one(session, select(workspaces).where(workspaces.c.id == wid))
    return {**row, "role": role}


@router.patch(WORKSPACE, response_model=WorkspaceOutput)
async def edit_workspace(wid: UUID, body: Named, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user, OWNER)
    await one(session, lock_workspace(wid))
    await role_for(session, wid, user.id, OWNER)
    row = await one(
        session,
        update(workspaces)
        .where(workspaces.c.id == wid)
        .values(name=body.name, revision=workspaces.c.revision + 1)
        .returning(workspaces),
    )
    await log(session, wid, user.id, "renamed", "workspace", wid)
    return dict(row)


class InviteInput(Input):
    email: str
    role: Literal["admin", "viewer"]


class RoleInput(Input):
    role: Literal["owner", "admin", "viewer"]


@router.get(WORKSPACE + "/members", response_model=CursorPage[MemberOutput])
async def list_members(
    wid: UUID, user: Identity, session: DB, cursor: str | None = None, limit: Limit = 50
):
    await role_for(session, wid, user.id)
    query = select(
        members.c.user_id, members.c.role, members.c.created_at, users.c.email, users.c.display_name
    ).join(users, users.c.id == members.c.user_id)
    return await paginate(
        session,
        query.where(members.c.workspace_id == wid),
        (members.c.created_at, members.c.user_id),
        cursor,
        limit,
    )


@router.post(WORKSPACE + "/invitations", status_code=201, response_model=InvitationOutput)
async def invite(wid: UUID, body: InviteInput, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user, OWNER)
    request.app.state.rate_limit.hit(request, "invite", 12)
    try:
        email = Login.normalize_email(body.email)
    except ValueError:
        fail(422, "invalid_email")
    await one(session, lock_workspace(wid))
    await role_for(session, wid, user.id, OWNER)
    now = await db_now(session)
    await session.execute(
        update(invites)
        .where(
            invites.c.workspace_id == wid,
            invites.c.email == email,
            invites.c.used_at.is_(None),
            invites.c.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    token, invite_id = secrets.token_urlsafe(32), uuid4()
    expiry = now + timedelta(days=2)
    await session.execute(
        insert(invites).values(
            id=invite_id,
            workspace_id=wid,
            email=email,
            role=body.role,
            token_digest=digest(token),
            expires_at=expiry,
        )
    )
    await log(session, wid, user.id, "invited", "invitation", invite_id, role=body.role)
    return {
        "id": invite_id,
        "expires_at": expiry,
        "invite_link": f"{request.app.state.settings.origin}/#/invite/{token}",
    }


async def change_role(wid, uid, desired, request, user, session):
    await authorize_write(request, session, wid, user, OWNER)
    await one(session, lock_workspace(wid))
    await role_for(session, wid, user.id, OWNER)
    where = (members.c.workspace_id == wid, members.c.user_id == uid)
    previous = await one(session, select(members).where(*where))
    if previous.role == "owner" and desired != "owner":
        total = await session.scalar(
            select(func.count())
            .select_from(members)
            .where(members.c.workspace_id == wid, members.c.role == "owner")
        )
        if total == 1:
            fail(409, "last_owner")
    await log(
        session,
        wid,
        user.id,
        "role_changed" if desired else "removed",
        "membership",
        uid,
        previous=previous.role,
        role=desired,
    )
    await bump(session, wid)
    if desired:
        return dict(
            await one(
                session, update(members).where(*where).values(role=desired).returning(members)
            )
        )
    await session.execute(delete(members).where(*where))


@router.patch(WORKSPACE + "/members/{uid}", response_model=MemberOutput)
async def edit_member(
    wid: UUID, uid: UUID, body: RoleInput, request: Request, user: Identity, session: DB
):
    return await change_role(wid, uid, body.role, request, user, session)


@router.delete(WORKSPACE + "/members/{uid}", status_code=204)
async def delete_member(wid: UUID, uid: UUID, request: Request, user: Identity, session: DB):
    await change_role(wid, uid, None, request, user, session)


@router.get(WORKSPACE + "/projects", response_model=CursorPage[ProjectOutput])
async def list_projects(
    wid: UUID, user: Identity, session: DB, cursor: str | None = None, limit: Limit = 50
):
    await role_for(session, wid, user.id)
    query = select(projects).where(projects.c.workspace_id == wid, projects.c.archived_at.is_(None))
    return await paginate(session, query, (projects.c.created_at, projects.c.id), cursor, limit)


@router.post(WORKSPACE + "/projects", status_code=201, response_model=ProjectOutput)
async def new_project(wid: UUID, body: Named, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    await one(session, lock_workspace(wid))

    async def create():
        count = await session.scalar(
            select(func.count())
            .select_from(projects)
            .where(projects.c.workspace_id == wid, projects.c.archived_at.is_(None))
        )
        if count >= 20:
            fail(409, "quota_reached")
        row = await one(
            session,
            insert(projects)
            .values(id=uuid4(), workspace_id=wid, name=body.name)
            .returning(projects),
        )
        await bump(session, wid)
        return dict(row)

    return await create_once(session, request, wid, user.id, "create_project", body, create)


@router.get(WORKSPACE + "/projects/{pid}", response_model=ProjectOutput)
async def get_project(wid: UUID, pid: UUID, user: Identity, session: DB):
    await role_for(session, wid, user.id)
    return dict(await one(session, project_query(wid, pid)))


@router.patch(WORKSPACE + "/projects/{pid}", response_model=ProjectOutput)
async def edit_project(
    wid: UUID, pid: UUID, body: Named, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    await one(session, project_query(wid, pid).with_for_update())
    row = await one(
        session,
        update(projects).where(projects.c.id == pid).values(name=body.name).returning(projects),
    )
    await bump(session, wid)
    return dict(row)


@router.delete(WORKSPACE + "/projects/{pid}", status_code=204)
async def delete_project(wid: UUID, pid: UUID, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    await one(session, project_query(wid, pid).with_for_update())
    now = await db_now(session)
    rows = (
        await session.execute(
            select(monitors)
            .where(
                monitors.c.workspace_id == wid,
                monitors.c.project_id == pid,
                monitors.c.archived_at.is_(None),
            )
            .order_by(monitors.c.id)
            .with_for_update()
        )
    ).mappings()
    for monitor in rows:
        await archive_monitor(session, monitor, user.id, now)
    await session.execute(update(projects).where(projects.c.id == pid).values(archived_at=now))
    await log(session, wid, user.id, "archived", "project", pid)
    await bump(session, wid)


@router.get(WORKSPACE + "/monitors", response_model=CursorPage[Monitor])
async def list_monitors(
    wid: UUID,
    user: Identity,
    session: DB,
    project_id: UUID | None = None,
    cursor: str | None = None,
    limit: Limit = 50,
):
    await role_for(session, wid, user.id)
    now = await db_now(session)
    query = monitor_projection(now).where(
        monitors.c.workspace_id == wid, monitors.c.archived_at.is_(None)
    )
    if project_id:
        query = query.where(monitors.c.project_id == project_id)
    result = await paginate(session, query, (monitors.c.created_at, monitors.c.id), cursor, limit)
    result["items"] = [monitored(row, now) for row in result["items"]]
    return result


@router.post(WORKSPACE + "/monitors", status_code=201, response_model=Monitor)
async def new_monitor(wid: UUID, body: MonitorInput, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    await one(session, project_query(wid, body.project_id).with_for_update(key_share=True))
    await one(session, lock_workspace(wid))

    async def create():
        if body.target_key not in FIXTURES:
            fail(422, "target_not_allowed")
        count = await session.scalar(
            select(func.count())
            .select_from(monitors)
            .where(monitors.c.workspace_id == wid, monitors.c.archived_at.is_(None))
        )
        if count >= 100:
            fail(409, "quota_reached")
        mid, now = uuid4(), await db_now(session)
        first = schedule_start(mid, now, body.interval_s)
        await session.execute(
            insert(monitors).values(
                id=mid,
                workspace_id=wid,
                project_id=body.project_id,
                name=body.name,
                target_key=body.target_key,
                phase_at=first,
                next_due_at=first,
            )
        )
        await session.execute(
            insert(configs).values(
                workspace_id=wid,
                monitor_id=mid,
                version=1,
                effective_at=now,
                **body.model_dump(mode="json", include=set(CONFIG_FIELDS)),
            )
        )
        await log(session, wid, user.id, "created", "monitor", mid, config_version=1)
        await bump(session, wid)
        return await get_monitor_view(session, wid, mid)

    return await create_once(session, request, wid, user.id, "create_monitor", body, create)


@router.get(WORKSPACE + "/monitors/{mid}", response_model=Monitor)
async def get_monitor(wid: UUID, mid: UUID, user: Identity, session: DB):
    await role_for(session, wid, user.id)
    return await get_monitor_view(session, wid, mid)


@router.patch(WORKSPACE + "/monitors/{mid}", response_model=Monitor)
async def edit_monitor(
    wid: UUID, mid: UUID, body: MonitorPatch, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    row = await one(session, monitor_query(wid, mid).with_for_update())
    if body.version != row.config_version:
        fail(409, "stale_version")
    changes = body.model_dump(mode="json", exclude_unset=True, exclude={"version"})
    target = changes.pop("target_key", row.target_key)
    name = changes.pop("name", row.name)
    if target not in FIXTURES:
        fail(422, "target_not_allowed")
    if target != row.target_key and (row.last_evaluated_slot is not None or row.lease_token):
        fail(409, "target_immutable")
    if name is None:
        fail(422, "invalid_name")
    current = await one(
        session,
        select(configs).where(configs.c.monitor_id == mid, configs.c.version == row.config_version),
    )
    try:
        probe = ProbeConfig.model_validate(
            {**{field: current[field] for field in CONFIG_FIELDS}, **changes}
        )
    except ValidationError:
        fail(422, "invalid_probe_config")
    version, now = row.config_version + 1, await db_now(session)
    phase = schedule_start(mid, now, probe.interval_s)
    active = await session.scalar(
        select(
            exists(
                select(incidents.c.id).where(
                    incidents.c.monitor_id == mid, incidents.c.resolved_at.is_(None)
                )
            )
        )
    )
    await session.execute(
        insert(configs).values(
            workspace_id=wid,
            monitor_id=mid,
            version=version,
            effective_at=now,
            **probe.model_dump(mode="json"),
        )
    )
    await session.execute(
        update(monitors)
        .where(monitors.c.id == mid)
        .values(
            name=name,
            target_key=target,
            config_version=version,
            phase_at=phase,
            next_due_at=phase,
            health="down" if active else "pending",
            **CLEAR_LEASE,
            **RESET_STREAK,
        )
    )
    await log(session, wid, user.id, "configured", "monitor", mid, config_version=version)
    await bump(session, wid)
    return await get_monitor_view(session, wid, mid)


@router.put(WORKSPACE + "/monitors/{mid}/pause", response_model=Monitor)
async def set_pause(
    wid: UUID, mid: UUID, body: Pause, request: Request, user: Identity, session: DB
):
    await authorize_write(request, session, wid, user)
    row = await one(session, monitor_query(wid, mid).with_for_update())
    if bool(row.paused_at) != body.paused:
        now = await db_now(session)
        changes = {"paused_at": now if body.paused else None, **CLEAR_LEASE, **RESET_STREAK}
        if not body.paused:
            interval = await session.scalar(
                select(configs.c.interval_s).where(
                    configs.c.monitor_id == mid, configs.c.version == row.config_version
                )
            )
            start = schedule_start(mid, now, interval)
            changes.update(phase_at=start, next_due_at=start)
        await session.execute(update(monitors).where(monitors.c.id == mid).values(**changes))
        await log(session, wid, user.id, "paused" if body.paused else "resumed", "monitor", mid)
        await bump(session, wid)
    return await get_monitor_view(session, wid, mid)


@router.delete(WORKSPACE + "/monitors/{mid}", status_code=204)
async def delete_monitor(wid: UUID, mid: UUID, request: Request, user: Identity, session: DB):
    await authorize_write(request, session, wid, user)
    row = await one(session, monitor_query(wid, mid).with_for_update())
    await archive_monitor(session, row, user.id, await db_now(session))
    await log(session, wid, user.id, "archived", "monitor", mid)
    await bump(session, wid)


@router.get(WORKSPACE + "/monitors/{mid}/checks", response_model=CursorPage[CheckOutput])
async def check_history(
    wid: UUID,
    mid: UUID,
    user: Identity,
    session: DB,
    cursor: str | None = None,
    limit: Limit = 50,
    outcome: Literal["pass", "slow", "fail", "unknown"] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
):
    await role_for(session, wid, user.id)
    await one(
        session, select(monitors.c.id).where(monitors.c.workspace_id == wid, monitors.c.id == mid)
    )
    query = select(results).where(results.c.workspace_id == wid, results.c.monitor_id == mid)
    if outcome:
        query = query.where(results.c.outcome == outcome)
    if start:
        if start.utcoffset() is None:
            fail(422, "timezone_required")
        query = query.where(results.c.scheduled_at >= start)
    if end:
        if end.utcoffset() is None:
            fail(422, "timezone_required")
        query = query.where(results.c.scheduled_at < end)
    return await paginate(session, query, (results.c.scheduled_at,), cursor, limit)
