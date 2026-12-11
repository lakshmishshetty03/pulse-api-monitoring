"""Create the explicitly public fixture workspace without provisioning a user."""

import asyncio
from uuid import uuid4

from sqlalchemy import insert, select

from .db import connect, db_now
from .monitoring import schedule_start
from .runtime import loop_factory
from .schema import channels, components, configs, monitors, pages, projects, workspaces
from .settings import Settings


async def seed(settings):
    engine, sessions = connect(settings)
    try:
        async with sessions.begin() as session:
            visible = await session.scalar(
                select(pages.c.id).where(pages.c.slug == settings.demo_slug)
            )
            if visible:
                print("Demo page already exists.")
                return
            wid, pid, page_id = uuid4(), uuid4(), uuid4()
            now = await db_now(session)
            await session.execute(insert(workspaces).values(id=wid, name="Pulse demo"))
            await session.execute(
                insert(projects).values(id=pid, workspace_id=wid, name="Demo services")
            )
            await session.execute(
                insert(channels).values(
                    id=uuid4(), workspace_id=wid, kind="in_app", label="Demo inbox"
                )
            )
            await session.execute(
                insert(pages).values(
                    id=page_id,
                    workspace_id=wid,
                    slug=settings.demo_slug,
                    title="Pulse demo service status",
                    description="Independent probes monitoring controlled HTTP fixtures.",
                    published_at=now,
                )
            )
            for position, (target, name) in enumerate(
                (("healthy", "Authentication"), ("cycle", "Gateway API"))
            ):
                mid = uuid4()
                phase = schedule_start(mid, now, 60)
                await session.execute(
                    insert(monitors).values(
                        id=mid,
                        workspace_id=wid,
                        project_id=pid,
                        name=name,
                        target_key=target,
                        phase_at=phase,
                        next_due_at=phase,
                    )
                )
                await session.execute(
                    insert(configs).values(
                        workspace_id=wid,
                        monitor_id=mid,
                        version=1,
                        expected_codes=[200],
                        effective_at=now,
                    )
                )
                await session.execute(
                    insert(components).values(
                        workspace_id=wid,
                        status_page_id=page_id,
                        monitor_id=mid,
                        display_name=name,
                        position=position,
                    )
                )
        print(
            "Created the read-only demo with two controlled monitors; let the worker collect observations."
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed(Settings()), loop_factory=loop_factory())
