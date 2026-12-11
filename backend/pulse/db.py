from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .settings import Settings


def connect(settings: Settings):
    engine = create_async_engine(
        settings.database_url,
        pool_size=settings.pool_size,
        max_overflow=0,
        pool_timeout=3,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def db_now(session):
    return await session.scalar(select(func.clock_timestamp()))
