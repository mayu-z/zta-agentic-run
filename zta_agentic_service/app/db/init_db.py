"""
Database initialisation — creates tables on first run.
Called from app lifespan startup in main.py.
"""

from __future__ import annotations

from sqlalchemy import inspect, text

from app.core.logging import get_logger
from app.db.models import Base
from app.db.session import init_engine

logger = get_logger(__name__)


async def create_all_tables() -> None:
    """
    Create all tables that don't yet exist.
    Logs each table discovered by SQLAlchemy metadata.
    In production, prefer Alembic migrations; this is for bootstrap / dev.
    """
    engine = await init_engine()
    async with engine.begin() as conn:
        # Log tables that will be created
        def _inspect_and_create(sync_conn) -> None:  # type: ignore[no-untyped-def]
            inspector = inspect(sync_conn)
            existing = set(inspector.get_table_names())
            for table_name in Base.metadata.tables:
                if table_name not in existing:
                    logger.info(
                        "db_table_creating",
                        extra={"detail": {"table": table_name}},
                    )
            Base.metadata.create_all(sync_conn)

        await conn.run_sync(_inspect_and_create)
    logger.info("db_tables_created", extra={"detail": {
        "tables": list(Base.metadata.tables.keys()),
    }})


# Keep backward-compatible alias
init_db = create_all_tables


async def check_db_connection() -> bool:
    """Run a lightweight connectivity check (SELECT 1)."""
    try:
        engine = await init_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.error("db_connection_check_failed", extra={"detail": {"error": str(exc)}})
        return False
