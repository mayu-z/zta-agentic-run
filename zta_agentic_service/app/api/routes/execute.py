"""
Execute endpoint — POST /execute, POST /confirm, GET /executions status.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db_session, require_tenant_id
from app.core.logging import get_logger, trace_id_ctx
from app.db.enums import ExecutionState
from app.db.models import AgentExecution, ExecutionAuditLog, ExecutionStep
from app.schemas.execution import (
    ExecuteRequest,
    ExecutionStatusResponse,
    StepStatusResponse,
)
from app.services.orchestrator import orchestrator

logger = get_logger(__name__)

router = APIRouter(tags=["execution"])


# ═══════════════════════════════════════════════════════════════════════
# POST /execute — main execution endpoint
# ═══════════════════════════════════════════════════════════════════════


@router.post("/execute")
async def execute_workflow(
    request: ExecuteRequest,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """
    Execute a workflow based on the incoming request.
    The orchestrator resolves intent, enforces invariants, and dispatches.
    """
    # Override tenant_id from header (header is authoritative)
    request = request.model_copy(update={"tenant_id": UUID(tenant_id)})

    logger.info(
        "execute_endpoint_called",
        extra={
            "detail": {
                "tenant_id": tenant_id,
                "persona": request.persona.value,
                "query_preview": request.query[:80],
            }
        },
    )

    result = await orchestrator.execute(db, request)
    return result


# ═══════════════════════════════════════════════════════════════════════
# POST /confirm/{token} — resume after user confirmation
# ═══════════════════════════════════════════════════════════════════════


@router.post("/confirm/{token}")
async def confirm_execution(
    token: UUID,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Confirm a pending risky action and resume execution."""
    logger.info(
        "confirm_endpoint_called",
        extra={"detail": {"token": str(token), "tenant_id": tenant_id}},
    )
    result = await orchestrator.resume_after_confirmation(db, token, UUID(tenant_id))
    return result


# ═══════════════════════════════════════════════════════════════════════
# DELETE /confirm/{token} — cancel confirmation
# ═══════════════════════════════════════════════════════════════════════


@router.delete("/confirm/{token}")
async def cancel_confirmation(
    token: UUID,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Cancel a pending confirmation and fail the execution."""
    logger.info(
        "cancel_confirm_endpoint_called",
        extra={"detail": {"token": str(token), "tenant_id": tenant_id}},
    )
    result = await orchestrator.cancel_confirmation(db, token, UUID(tenant_id))
    return result


# ═══════════════════════════════════════════════════════════════════════
# GET /executions/{execution_id}/status — execution status
# ═══════════════════════════════════════════════════════════════════════


@router.get("/executions/{execution_id}/status")
async def execution_status(
    execution_id: UUID,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """
    Full execution status with step-level detail and audit trail.
    Validates tenant_id matches the execution.
    """
    # Load execution
    stmt = select(AgentExecution).where(
        AgentExecution.id == execution_id,
        AgentExecution.tenant_id == UUID(tenant_id),
    )
    result = await db.execute(stmt)
    execution = result.scalar_one_or_none()

    if execution is None:
        raise HTTPException(status_code=404, detail="Execution not found.")

    # Load steps
    steps_stmt = (
        select(ExecutionStep)
        .where(ExecutionStep.execution_id == execution_id)
        .order_by(ExecutionStep.step_index.asc())
    )
    steps_result = await db.execute(steps_stmt)
    steps = list(steps_result.scalars().all())

    # Load last 10 audit entries
    audit_stmt = (
        select(ExecutionAuditLog)
        .where(ExecutionAuditLog.execution_id == execution_id)
        .order_by(ExecutionAuditLog.created_at.desc())
        .limit(10)
    )
    audit_result = await db.execute(audit_stmt)
    audit_entries = list(audit_result.scalars().all())

    return {
        "execution_id": str(execution.id),
        "agent_id": execution.agent_id,
        "state": execution.state.value,
        "persona": execution.persona.value,
        "query": execution.query,
        "output_summary": execution.output_summary,
        "error_detail": execution.error_detail,
        "started_at": execution.started_at.isoformat() if execution.started_at else None,
        "completed_at": execution.completed_at.isoformat() if execution.completed_at else None,
        "duration_ms": execution.duration_ms,
        "chain_depth": execution.chain_depth,
        "steps": [
            {
                "step_name": s.step_name,
                "step_index": s.step_index,
                "state": s.state.value,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "completed_at": s.completed_at.isoformat() if s.completed_at else None,
                "duration_ms": s.duration_ms,
                "error_detail": s.error_detail,
            }
            for s in steps
        ],
        "audit_trail": [
            {
                "event_type": a.event_type,
                "actor": a.actor,
                "outcome": a.outcome,
                "payload_hash": a.payload_hash,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in audit_entries
        ],
    }


# Backward-compat aliases
ExecutionRequest = ExecuteRequest
