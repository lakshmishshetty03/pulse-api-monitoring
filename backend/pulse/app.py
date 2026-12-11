import asyncio
import logging
import secrets
from collections import OrderedDict
from contextlib import asynccontextmanager
from http import HTTPStatus
from pathlib import Path
from time import monotonic
from uuid import uuid4

import anyio
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from . import auth, events, resources, views
from .api import PREFIX
from .db import connect
from .fixture import fixture
from .settings import Settings

logger = logging.getLogger("pulse.api")
MAX_REQUEST = 64 * 1024


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not (
            scope["type"] == "http"
            and scope["path"].startswith(PREFIX + "/")
            and scope["method"] in {"POST", "PATCH", "PUT", "DELETE"}
        ):
            await self.app(scope, receive, send)
            return
        data = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            chunk = message.get("body", b"")
            if len(data) + len(chunk) > MAX_REQUEST:
                response = problem(Request(scope), 413, "body_too_large")
                await response(scope, receive, send)
                return
            data.extend(chunk)
            if not message.get("more_body", False):
                break

        async def replay():
            nonlocal data
            if data is not None:
                body, data = bytes(data), None
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


class RateLimit:
    def __init__(self):
        self.buckets = OrderedDict()

    def hit(self, request, scope, maximum, identity=None):
        key = (scope, identity or (request.client.host if request.client else "unknown"))
        now = monotonic()
        while self.buckets and next(iter(self.buckets.values()))[0] <= now:
            self.buckets.popitem(last=False)
        expiry, count = self.buckets.get(key, (now + 60, 0))
        if count >= maximum or (key not in self.buckets and len(self.buckets) >= 2048):
            raise HTTPException(429, "rate_limited", headers={"Retry-After": "60"})
        self.buckets[key] = (expiry, count + 1)


def problem(request, status, code, fields=None, headers=None):
    content = {
        "type": f"urn:pulse:problem:{code}",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "code": code,
        "request_id": getattr(request.state, "request_id", None),
    }
    if fields:
        content["errors"] = fields
    return JSONResponse(content, status, headers, "application/problem+json")


def create_app(settings=None):
    settings = settings or Settings()
    engine, sessions = connect(settings)
    feed = events.RevisionFeed(sessions)

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            await feed.close()
            await engine.dispose()

    local = settings.mode == "local"
    app = FastAPI(
        title="Pulse",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if local else None,
        openapi_url="/openapi.json" if local else None,
        redoc_url=None,
    )
    app.state.sessions, app.state.settings, app.state.feed = sessions, settings, feed
    app.state.rate_limit = RateLimit()
    app.state.signing_key = settings.secret.get_secret_value() or secrets.token_hex(32)
    app.state.problem = problem
    app.state.hash_limiter = anyio.CapacityLimiter(2)
    app.add_middleware(BodyLimitMiddleware)

    @app.middleware("http")
    async def request_guard(request, call_next):
        request.state.request_id = uuid4().hex
        path = request.url.path
        start = monotonic()
        is_api = path.startswith(PREFIX + "/")
        if (
            is_api
            and not local
            and not (request.method in {"GET", "HEAD"} and path.startswith(PREFIX + "/public/"))
        ):
            response = problem(request, 404, "not_found")
        elif not local and path.startswith("/_fixture"):
            if path not in {"/_fixture/healthy", "/_fixture/cycle"} or request.method not in {
                "GET",
                "HEAD",
            }:
                response = problem(request, 404, "not_found")
            else:
                try:
                    app.state.rate_limit.hit(request, "fixture", 90)
                except HTTPException as exc:
                    response = problem(request, exc.status_code, exc.detail, headers=exc.headers)
                else:
                    response = await call_next(request)
        else:
            response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        logger.info(
            "request id=%s method=%s status=%s duration_ms=%.1f",
            request.state.request_id,
            request.method,
            response.status_code,
            (monotonic() - start) * 1000,
        )
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        code = (
            "_".join(exc.detail.lower().split())
            if isinstance(exc.detail, str)
            else "request_failed"
        )
        return problem(request, exc.status_code, code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        fields = [{"path": list(error["loc"]), "type": error["type"]} for error in exc.errors()]
        return problem(request, 422, "invalid_input", fields)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, exc):
        logger.warning("database error %s request=%s", type(exc).__name__, request.state.request_id)
        return problem(request, 503, "database_unavailable")

    @app.get("/health/live", tags=["Health"])
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready", tags=["Health"])
    async def ready():
        try:
            async with asyncio.timeout(4), engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except (SQLAlchemyError, TimeoutError):
            raise HTTPException(503, "database_unavailable") from None
        return {"status": "ready"}

    for router in (auth.router, resources.router, views.router, events.router):
        app.include_router(router, prefix=PREFIX)
    if local:
        generate_openapi = app.openapi

        def document_browser_writes():
            schema = generate_openapi()
            for path, operations in schema["paths"].items():
                if not path.startswith(PREFIX) or path in {
                    f"{PREFIX}/auth/login",
                    f"{PREFIX}/auth/register",
                }:
                    continue
                for method in {"post", "put", "patch", "delete"} & operations.keys():
                    parameters = operations[method].setdefault("parameters", [])
                    if not any(item.get("name") == "X-CSRF-Token" for item in parameters):
                        parameters.append(
                            {
                                "name": "X-CSRF-Token",
                                "in": "header",
                                "required": True,
                                "description": "Value of the pulse_csrf cookie issued after sign-in.",
                                "schema": {"type": "string"},
                            }
                        )
            return schema

        app.openapi = document_browser_writes
    if settings.serve_fixture:
        app.mount("/_fixture", fixture)
    if settings.frontend_dir:
        directory = Path(settings.frontend_dir)
        app.mount("/assets", StaticFiles(directory=directory / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        async def index():
            return FileResponse(directory / "index.html")

    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "pulse.app:app",
        host="127.0.0.1",
        port=8000,
        loop="pulse.runtime:loop_factory",
        access_log=False,
    )
