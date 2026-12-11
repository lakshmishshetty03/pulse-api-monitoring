import hmac
import re
import secrets
from datetime import timedelta
from hashlib import sha256
from typing import Annotated
from uuid import UUID, uuid4

import anyio
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, insert, select, update

from .api import DB, PREFIX, fail, one
from .db import db_now
from .schema import channels, invites, members, sessions, users, workspaces

router = APIRouter()
ACCESS = "pulse_access"
REFRESH = "pulse_refresh"
CSRF = "pulse_csrf"
ACCESS_SECONDS = 600
REFRESH_SECONDS = 7 * 86400
HASHER = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
DUMMY_HASH = HASHER.hash(secrets.token_hex(24))
EMAIL_PATTERN = re.compile(r"[^\s@]{1,64}@[^\s@.]+(?:\.[^\s@.]+)+")


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        value = value.strip().casefold()
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("Enter a valid email address")
        return value


class Register(Login):
    password: str = Field(min_length=12, max_length=256)
    display_name: str = Field(min_length=1, max_length=80)


class Profile(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    display_name: str = Field(min_length=1, max_length=80)


class User(BaseModel):
    id: UUID
    email: str
    display_name: str


class AcceptInvite(BaseModel):
    token: str = Field(min_length=24, max_length=128)


def digest(token):
    return sha256(token.encode()).digest()


def origin_required(request):
    if request.headers.get("origin") != request.app.state.settings.origin:
        fail(403, "invalid_origin")


def csrf_required(request):
    origin_required(request)
    value = request.cookies.get(CSRF, "")
    supplied = request.headers.get("x-csrf-token", "")
    if (
        not value
        or not value.isascii()
        or not supplied.isascii()
        or not hmac.compare_digest(value, supplied)
    ):
        fail(403, "invalid_csrf")


async def run_hash(request, function, *args):
    return await anyio.to_thread.run_sync(function, *args, limiter=request.app.state.hash_limiter)


async def create_workspace(session, uid, name):
    wid = uuid4()
    result = await one(session, insert(workspaces).values(id=wid, name=name).returning(workspaces))
    await session.execute(insert(members).values(workspace_id=wid, user_id=uid, role="owner"))
    await session.execute(
        insert(channels).values(id=uuid4(), workspace_id=wid, kind="in_app", label="In-app inbox")
    )
    return dict(result)


async def issue(session, request, response, uid, family=None, family_expiry=None):
    now = await db_now(session)
    secret = secrets.token_urlsafe(32)
    sid = uuid4()
    expiry = family_expiry or now + timedelta(seconds=REFRESH_SECONDS)
    await session.execute(
        insert(sessions).values(
            id=sid,
            user_id=uid,
            family_id=family or sid,
            token_digest=digest(secret),
            expires_at=expiry,
        )
    )
    token = jwt.encode(
        {
            "sub": str(uid),
            "sid": str(sid),
            "iss": "pulse",
            "aud": "pulse-browser",
            "exp": min(expiry, now + timedelta(seconds=ACCESS_SECONDS)),
        },
        request.app.state.signing_key,
        algorithm="HS256",
    )
    common = {"secure": request.app.state.settings.secure_cookies, "samesite": "lax"}
    max_age = max(0, int((expiry - now).total_seconds()))
    response.set_cookie(
        ACCESS, token, httponly=True, max_age=min(max_age, ACCESS_SECONDS), **common
    )
    response.set_cookie(
        REFRESH, secret, httponly=True, path=f"{PREFIX}/auth", max_age=max_age, **common
    )
    response.set_cookie(CSRF, secrets.token_urlsafe(24), max_age=max_age, **common)


def token_claims(request):
    try:
        return jwt.decode(
            request.cookies.get(ACCESS, ""),
            request.app.state.signing_key,
            algorithms=["HS256"],
            issuer="pulse",
            audience="pulse-browser",
            options={"require": ["sub", "sid", "exp"]},
        )
    except jwt.InvalidTokenError:
        fail(401, "invalid_session")


async def current_user(request: Request, session: DB):
    claims = token_claims(request)
    row = (
        (
            await session.execute(
                select(users.c.id, users.c.email, users.c.display_name)
                .join(sessions, users.c.id == sessions.c.user_id)
                .where(
                    users.c.id == UUID(claims["sub"]),
                    sessions.c.id == UUID(claims["sid"]),
                    sessions.c.revoked_at.is_(None),
                    sessions.c.expires_at > func.now(),
                    users.c.disabled_at.is_(None),
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        fail(401, "invalid_session")
    return User.model_validate(dict(row))


Identity = Annotated[User, Depends(current_user)]


@router.post("/auth/register", response_model=User, status_code=201)
async def register(body: Register, request: Request, response: Response, session: DB):
    origin_required(request)
    request.app.state.rate_limit.hit(request, "register", 12)
    if request.app.state.settings.mode != "local":
        fail(403, "registration_disabled")
    name = body.display_name.strip()
    if not name:
        fail(422, "invalid_display_name")
    uid = uuid4()
    password_hash = await run_hash(request, HASHER.hash, body.password)
    row = await one(
        session,
        insert(users)
        .values(
            id=uid,
            display_name=name,
            email=body.email,
            password_hash=password_hash,
        )
        .returning(users.c.id, users.c.email, users.c.display_name),
    )
    await create_workspace(session, uid, f"{name[:65]}'s workspace")
    await issue(session, request, response, uid)
    return dict(row)


@router.post("/auth/login", response_model=User)
async def login(body: Login, request: Request, response: Response, session: DB):
    origin_required(request)
    request.app.state.rate_limit.hit(request, "login", 20)
    request.app.state.rate_limit.hit(request, "login-account", 8, body.email)
    row = (
        (
            await session.execute(
                select(users).where(users.c.email == body.email, users.c.disabled_at.is_(None))
            )
        )
        .mappings()
        .one_or_none()
    )
    try:
        await run_hash(
            request, HASHER.verify, row.password_hash if row else DUMMY_HASH, body.password
        )
    except VerificationError:
        fail(401, "invalid_credentials")
    if row is None:
        fail(401, "invalid_credentials")
    if HASHER.check_needs_rehash(row.password_hash):
        hashed = await run_hash(request, HASHER.hash, body.password)
        await session.execute(
            update(users).where(users.c.id == row.id).values(password_hash=hashed)
        )
    await issue(session, request, response, row.id)
    return dict(row)


async def lock_refresh_family(session, token):
    family = await session.scalar(
        select(sessions.c.family_id).where(sessions.c.token_digest == token)
    )
    if family is None:
        return None
    # The first session row is the stable lock for all refreshes and revocations.
    await session.execute(select(sessions.c.id).where(sessions.c.id == family).with_for_update())
    return (
        (await session.execute(select(sessions).where(sessions.c.token_digest == token)))
        .mappings()
        .one_or_none()
    )


@router.post("/auth/refresh", status_code=204)
async def refresh(request: Request, session: DB):
    csrf_required(request)
    request.app.state.rate_limit.hit(request, "refresh", 35)
    row = await lock_refresh_family(session, digest(request.cookies.get(REFRESH, "")))
    now = await db_now(session)
    if row is None or row.revoked_at or row.expires_at <= now:
        fail(401, "invalid_session")
    if row.used_at:
        await session.execute(
            update(sessions).where(sessions.c.family_id == row.family_id).values(revoked_at=now)
        )
        return request.app.state.problem(request, 401, "invalid_session")
    disabled = await session.scalar(select(users.c.disabled_at).where(users.c.id == row.user_id))
    if disabled:
        fail(401, "invalid_session")
    await session.execute(update(sessions).where(sessions.c.id == row.id).values(used_at=now))
    response = Response(status_code=204)
    await issue(session, request, response, row.user_id, row.family_id, row.expires_at)
    return response


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, session: DB):
    csrf_required(request)
    row = await lock_refresh_family(session, digest(request.cookies.get(REFRESH, "")))
    if row:
        await session.execute(
            update(sessions)
            .where(sessions.c.family_id == row.family_id)
            .values(revoked_at=await db_now(session))
        )
    response = Response(status_code=204)
    response.delete_cookie(ACCESS)
    response.delete_cookie(REFRESH, path=f"{PREFIX}/auth")
    response.delete_cookie(CSRF)
    return response


@router.get("/users/me", response_model=User)
async def profile(user: Identity):
    return user


@router.patch("/users/me", response_model=User)
async def update_profile(body: Profile, request: Request, user: Identity, session: DB):
    csrf_required(request)
    await session.execute(
        update(users).where(users.c.id == user.id).values(display_name=body.display_name)
    )
    return user.model_copy(update={"display_name": body.display_name})


@router.post("/auth/accept-invite", status_code=204)
async def accept_invite(body: AcceptInvite, request: Request, user: Identity, session: DB):
    csrf_required(request)
    request.app.state.rate_limit.hit(request, "invite-accept", 15)
    invite = (
        (
            await session.execute(
                select(invites)
                .where(invites.c.token_digest == digest(body.token))
                .with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )
    now = await db_now(session)
    if not invite or invite.used_at or invite.revoked_at or invite.expires_at <= now:
        fail(422, "invalid_invite")
    if invite.email != user.email:
        fail(403, "invite_email_mismatch")
    exists = await session.scalar(
        select(members.c.role).where(
            members.c.workspace_id == invite.workspace_id, members.c.user_id == user.id
        )
    )
    if exists is None:
        await session.execute(
            insert(members).values(
                workspace_id=invite.workspace_id, user_id=user.id, role=invite.role
            )
        )
    await session.execute(update(invites).where(invites.c.id == invite.id).values(used_at=now))
