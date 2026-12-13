import logging
import time
from collections.abc import AsyncGenerator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db_rls import apply_rls_context
from app.db_url import sanitize_db_url

settings = get_settings()
logger = logging.getLogger("vylix.db")

def _async_url(url: str) -> str:
    url = sanitize_db_url(url)
    url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


def _connect_args() -> dict:
    args: dict = {"statement_cache_size": 0}
    if settings.db_statement_timeout_ms > 0:
        args["server_settings"] = {
            "statement_timeout": str(settings.db_statement_timeout_ms)
        }
    return args


engine = create_async_engine(
    _async_url(settings.database_url),
    echo=settings.environment == "development",
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout_seconds,
    pool_recycle=settings.db_pool_recycle_seconds,
    pool_pre_ping=True,
    connect_args=_connect_args(),
)


@event.listens_for(engine.sync_engine, "before_cursor_execute")
def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    context._query_start = time.perf_counter()


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    started = getattr(context, "_query_start", None)
    if started is None:
        return
    duration_ms = (time.perf_counter() - started) * 1000
    threshold = settings.db_slow_query_ms
    if threshold > 0 and duration_ms >= threshold:
        logger.warning(
            "slow query",
            extra={
                "duration_ms": round(duration_ms, 1),
                "statement": statement[:500],
                "executemany": executemany,
            },
        )


async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session() as session:
        try:
            await apply_rls_context(session)
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
