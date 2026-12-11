import base64
import binascii
import hashlib
from datetime import datetime, timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from sqlalchemy import insert, select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .db import db_now
from .schema import audit, idempotency, members, workspaces

PREFIX = "/api/v1"
WORKSPACE = "/workspaces/{wid}"


def fail(status: int, code: str):
    raise HTTPException(status, code)


async def transaction(request: Request):
    async with request.app.state.sessions() as session:
        try:
            async with session.begin():
                yield session
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", "") == "23505":
                fail(409, "resource_conflict")
            raise


DB = Annotated[AsyncSession, Depends(transaction, scope="function")]
Limit = Annotated[int, Query(ge=1, le=100)]


async def one(session, statement, code="not_found"):
    row = (await session.execute(statement)).mappings().one_or_none()
    if row is None:
        fail(404, code)
    return row


async def role_for(session, wid, uid, roles=None):
    role = await session.scalar(
        select(members.c.role)
        .join(workspaces, workspaces.c.id == members.c.workspace_id)
        .where(
            members.c.workspace_id == wid,
            members.c.user_id == uid,
            workspaces.c.archived_at.is_(None),
        )
    )
    if role is None:
        fail(404, "workspace_not_found")
    if roles is not None and role not in roles:
        fail(403, "insufficient_role")
    return role


async def bump(session, wid):
    await session.execute(
        update(workspaces).where(workspaces.c.id == wid).values(revision=workspaces.c.revision + 1)
    )


async def log(session, wid, actor, action, entity, entity_id, **details):
    await session.execute(
        insert(audit).values(
            id=uuid4(),
            workspace_id=wid,
            actor_id=actor,
            action=action,
            entity_type=entity,
            entity_id=entity_id,
            details=details,
        )
    )


def encode_cursor(*values):
    raw = "|".join(str(value) for value in values).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(token, columns):
    if len(token) > 256:
        fail(422, "invalid_cursor")
    try:
        parts = (
            base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            .decode()
            .split("|")
        )
        if len(parts) != len(columns):
            raise ValueError
        values = [
            datetime.fromisoformat(value)
            if column.type.python_type is datetime
            else column.type.python_type(value)
            for column, value in zip(columns, parts)
        ]
        if any(isinstance(value, datetime) and value.utcoffset() is None for value in values):
            raise ValueError
        return values
    except (ValueError, UnicodeError, binascii.Error):
        fail(422, "invalid_cursor")


async def paginate(session, query, columns, cursor, limit):
    if cursor:
        values = decode_cursor(cursor, columns)
        condition = (
            columns[0] < values[0] if len(columns) == 1 else tuple_(*columns) < tuple(values)
        )
        query = query.where(condition)
    query = query.order_by(*(column.desc() for column in columns)).limit(limit + 1)
    rows = (await session.execute(query)).mappings().all()
    next_cursor = (
        encode_cursor(*(rows[limit - 1][col] for col in columns)) if len(rows) > limit else None
    )
    return {"items": [dict(row) for row in rows[:limit]], "next_cursor": next_cursor}


async def create_once(session, request, wid, uid, operation, payload, create):
    key = request.headers.get("Idempotency-Key")
    if key is None:
        return await create()
    if not 1 <= len(key) <= 128 or not key.isascii():
        fail(422, "invalid_idempotency_key")
    # Callers lock the workspace before invoking this helper.
    digest = hashlib.sha256(payload.model_dump_json().encode()).digest()
    where = (
        idempotency.c.workspace_id == wid,
        idempotency.c.user_id == uid,
        idempotency.c.operation == operation,
        idempotency.c.key == key,
    )
    now = await db_now(session)
    existing = (await session.execute(select(idempotency).where(*where))).mappings().one_or_none()
    if existing and existing.expires_at > now:
        if existing.request_hash != digest:
            fail(409, "idempotency_conflict")
        return existing.response
    response = jsonable_encoder(await create())
    values = {"request_hash": digest, "response": response, "expires_at": now + timedelta(days=1)}
    if existing:
        await session.execute(update(idempotency).where(*where).values(**values))
    else:
        await session.execute(
            insert(idempotency).values(
                workspace_id=wid, user_id=uid, operation=operation, key=key, **values
            )
        )
    return response
