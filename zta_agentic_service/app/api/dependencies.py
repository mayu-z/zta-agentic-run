"""
FastAPI dependency injection for routes.
"""

from __future__ import annotations

from typing import AsyncGenerator

from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.invariants import InvariantContext, check_tenant_isolation
from app.core.logging import get_logger, tenant_id_ctx
from app.db.session import get_db

logger = get_logger(__name__)


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async DB session from the pool."""
    async for session in get_db():
        yield session


async def require_tenant_id(
    x_tenant_id: str = Header(..., alias="X-Tenant-ID"),
) -> str:
    """
    Extract and validate the tenant_id from the X-Tenant-ID header.
    Sets the contextvar for structured logging.
    """
    if not x_tenant_id or not x_tenant_id.strip():
        raise HTTPException(status_code=400, detail="X-Tenant-ID header is required.")

    # Set context var for logging
    tenant_id_ctx.set(x_tenant_id)

    # Validate via invariant
    ctx = InvariantContext(tenant_id=x_tenant_id)
    check_tenant_isolation(ctx)

    return x_tenant_id


async def require_persona(
    x_persona: str = Header(..., alias="X-Persona"),
) -> str:
    """Extract the persona from the X-Persona header."""
    if not x_persona or not x_persona.strip():
        raise HTTPException(status_code=400, detail="X-Persona header is required.")
    return x_persona
