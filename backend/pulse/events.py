import asyncio
from contextlib import suppress
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .api import DB, WORKSPACE, fail, role_for
from .auth import Identity, token_claims
from .schema import members, sessions, workspaces

router = APIRouter()


class RevisionFeed:
    def __init__(self, sessions_factory):
        self.sessions = sessions_factory
        self.clients = set()
        self.task = None

    async def close(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task

    async def poll(self):
        while self.clients:
            subscriptions = tuple(self.clients)
            try:
                async with self.sessions() as session:
                    rows = (
                        await session.execute(
                            select(workspaces.c.id, workspaces.c.revision).where(
                                workspaces.c.id.in_({client[0] for client in subscriptions})
                            )
                        )
                    ).all()
                revisions = dict(rows)
                for wid, queue in subscriptions:
                    if wid in revisions:
                        if queue.full():
                            queue.get_nowait()
                        queue.put_nowait(revisions[wid])
            except SQLAlchemyError:
                pass
            await asyncio.sleep(2)

    async def stream(self, wid, uid, sid, lifespan):
        queue = asyncio.Queue(maxsize=1)
        subscription = (wid, queue)
        self.clients.add(subscription)
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self.poll())
        last = None
        try:
            async with asyncio.timeout(max(0, lifespan)):
                while True:
                    try:
                        revision = await asyncio.wait_for(queue.get(), 12)
                    except TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    async with self.sessions() as session:
                        member = await session.scalar(
                            select(members.c.role).where(
                                members.c.workspace_id == wid, members.c.user_id == uid
                            )
                        )
                        active = await session.scalar(
                            select(sessions.c.id).where(
                                sessions.c.id == sid, sessions.c.revoked_at.is_(None)
                            )
                        )
                    if not member or not active:
                        return
                    if revision != last:
                        yield f"id: {revision}\nevent: revision\ndata: {revision}\n\n"
                        last = revision
        except (TimeoutError, SQLAlchemyError):
            return
        finally:
            self.clients.discard(subscription)


@router.get(WORKSPACE + "/events")
async def revision_stream(wid: UUID, request: Request, user: Identity, session: DB):
    from time import time

    await role_for(session, wid, user.id)
    claims = token_claims(request)
    feed = request.app.state.feed
    if len(feed.clients) >= 20:
        fail(429, "stream_capacity")
    return StreamingResponse(
        feed.stream(wid, user.id, UUID(claims["sid"]), claims["exp"] - time()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
