"""
Context Manager — creates, loads, and updates execution contexts.

Maintains the data envelope passed between orchestrator, executor,
handler, and state machine throughout the execution lifecycle.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.enums import ExecutionState, PersonaType
from app.db.models import AgentExecution
from app.schemas.execution import ExecuteRequest, ExecutionContext
from app.services import cache as cache_svc

logger = get_logger(__name__)

# Immutable fields — never change after creation
_IMMUTABLE_FIELDS = {"tenant_id", "execution_id", "config_version_id", "definition_version_id"}

_CONFIRMATION_TTL_SECONDS = 15 * 60  # 15 minutes


class ContextManager:
    """Manages execution context lifecycle with DB persistence."""

    async def create_context(
        self,
        db: AsyncSession,
        request: ExecuteRequest,
        agent_id: str,
        config_version_id: UUID,
        definition_version_id: UUID,
    ) -> tuple[ExecutionContext, AgentExecution]:
        """
        Creates a new ExecutionContext and persists the
        agent_executions row in DB. Returns (context, execution).
        """
        execution_id = uuid.uuid4()
        now = datetime.now(timezone.utc)

        execution = AgentExecution(
            id=execution_id,
            tenant_id=request.tenant_id,
            agent_id=agent_id,
            persona=request.persona,
            query=request.query,
            state=ExecutionState.INIT,
            chain_depth=0,
            config_version_id=config_version_id,
            definition_version_id=definition_version_id,
            input_payload=request.metadata or {},
            started_at=now,
        )
        db.add(execution)
        await db.flush()

        context = ExecutionContext(
            execution_id=execution_id,
            tenant_id=request.tenant_id,
            persona=request.persona,
            query=request.query,
            config_version_id=config_version_id,
            definition_version_id=definition_version_id,
            chain_depth=0,
            confirmed=request.confirmed,
            metadata=request.metadata or {},
        )

        logger.info(
            "execution_context_created",
            extra={
                "detail": {
                    "execution_id": str(execution_id),
                    "tenant_id": str(request.tenant_id),
                    "agent_id": agent_id,
                    "persona": request.persona.value,
                }
            },
        )
        return context, execution

    async def load_context(
        self,
        db: AsyncSession,
        execution_id: UUID,
        tenant_id: UUID,
    ) -> tuple[ExecutionContext, AgentExecution] | None:
        """
        Load existing context from DB for resume/confirm flows.
        Validates tenant_id matches (INVARIANT_TENANT_ISOLATION).
        Returns None if not found or tenant mismatch.
        """
        stmt = select(AgentExecution).where(
            AgentExecution.id == execution_id,
            AgentExecution.tenant_id == tenant_id,
        )
        result = await db.execute(stmt)
        execution = result.scalar_one_or_none()

        if execution is None:
            logger.warning(
                "execution_context_not_found",
                extra={
                    "detail": {
                        "execution_id": str(execution_id),
                        "tenant_id": str(tenant_id),
                    }
                },
            )
            return None

        context = ExecutionContext(
            execution_id=execution.id,
            tenant_id=execution.tenant_id,
            persona=execution.persona,
            query=execution.query,
            config_version_id=execution.config_version_id,
            definition_version_id=execution.definition_version_id,
            chain_depth=execution.chain_depth,
            confirmed=execution.confirmed_at is not None,
            metadata=execution.input_payload or {},
        )
        return context, execution

    async def update_context(
        self,
        db: AsyncSession,
        execution: AgentExecution,
        updates: dict,
    ) -> AgentExecution:
        """
        Update execution fields and persist to DB.
        Never allows immutable fields to change.
        """
        for key, value in updates.items():
            if key in _IMMUTABLE_FIELDS:
                logger.warning(
                    "immutable_field_update_blocked",
                    extra={"detail": {"field": key, "execution_id": str(execution.id)}},
                )
                continue
            if hasattr(execution, key):
                setattr(execution, key, value)

        await db.flush()
        return execution

    async def set_confirmation_token(
        self,
        db: AsyncSession,
        execution: AgentExecution,
    ) -> UUID:
        """
        Generate confirmation token, store on execution row
        and in Redis with 15-minute TTL.
        """
        token = uuid.uuid4()
        execution.confirmation_token = token
        await db.flush()

        # Store in Redis: "confirm:{token}" → execution_id
        await cache_svc.set(
            f"confirm:{token}",
            {"execution_id": str(execution.id), "tenant_id": str(execution.tenant_id)},
            ttl_seconds=_CONFIRMATION_TTL_SECONDS,
        )

        logger.info(
            "confirmation_token_set",
            extra={
                "detail": {
                    "execution_id": str(execution.id),
                    "ttl_seconds": _CONFIRMATION_TTL_SECONDS,
                }
            },
        )
        return token

    async def validate_confirmation_token(
        self,
        db: AsyncSession,
        token: UUID,
        tenant_id: UUID,
    ) -> tuple[ExecutionContext, AgentExecution] | None:
        """
        Validate token exists in Redis, load execution context.
        Delete token from Redis after successful validation (single use).
        Returns None if token expired or invalid.
        """
        cached = await cache_svc.get(f"confirm:{token}")
        if cached is None:
            logger.warning("confirmation_token_expired_or_invalid")
            return None

        execution_id = UUID(cached["execution_id"])
        cached_tenant = UUID(cached["tenant_id"])

        # Tenant isolation check
        if cached_tenant != tenant_id:
            logger.error(
                "confirmation_token_tenant_mismatch",
                extra={
                    "detail": {
                        "token_tenant": str(cached_tenant),
                        "request_tenant": str(tenant_id),
                    }
                },
            )
            return None

        # Delete token (single use)
        await cache_svc.delete(f"confirm:{token}")

        return await self.load_context(db, execution_id, tenant_id)


# Module-level singleton
context_manager = ContextManager()


# Backward-compat alias
def build_execution_context(
    tenant_id: uuid.UUID,
    persona: PersonaType,
    query: str,
    config_version_id: uuid.UUID,
    chain_depth: int = 0,
    confirmed: bool = False,
    metadata: dict | None = None,
) -> ExecutionContext:
    """Synchronous context builder (Phase 1 compat)."""
    return ExecutionContext(
        execution_id=uuid.uuid4(),
        tenant_id=tenant_id,
        persona=persona,
        query=query,
        config_version_id=config_version_id,
        chain_depth=chain_depth,
        confirmed=confirmed,
        metadata=metadata or {},
    )
