"""
Async SQLAlchemy session factory and engine.

Connection pool: pool_size=10, max_overflow=20, pool_timeout=30.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


async def init_engine() -> AsyncEngine:
    """Create and cache the async engine."""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.DATABASE_URL,
            echo=False,
            pool_size=10,
            max_overflow=20,
            pool_timeout=30,
            pool_pre_ping=True,
        )
        logger.info("db_engine_created", extra={"detail": {"url": "***masked***"}})
    return _engine


async def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the cached session factory, creating the engine if needed."""
    global _session_factory
    if _session_factory is None:
        engine = await init_engine()
        _session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency-injectable async session generator.
    Yields a session and ensures cleanup.
    """
    factory = await get_session_factory()
    async with factory() as session:
        try:
            yield session
        finally:
            await session.close()


async def dispose_engine() -> None:
    """Shut down the engine and release connection pool."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
        logger.info("db_engine_disposed")
