"""
Admin endpoints — tenant-level agent config management (LEVEL 2).

All routes are tenant-scoped via X-Tenant-ID header.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db_session, require_tenant_id
from app.core.logging import get_logger
from app.schemas.execution import ExecuteRequest
from app.schemas.registry import (
    PublishRequest,
    RollbackRequest,
    TenantAgentConfigSchema,
    TenantConfigVersionSchema,
)
from app.services import registry_service

logger = get_logger(__name__)

router = APIRouter(tags=["admin"])


# ═══════════════════════════════════════════════════════════════════════
# Agent listing / detail
# ═══════════════════════════════════════════════════════════════════════


@router.get("/admin/agents")
async def list_agents(
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> list[TenantAgentConfigSchema]:
    """List all agent configurations for the tenant."""
    return await registry_service.list_agents_for_tenant(db, UUID(tenant_id))


@router.get("/admin/agents/{agent_id}")
async def get_agent(
    agent_id: str,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> TenantAgentConfigSchema:
    """Get a specific agent configuration for the tenant."""
    config = await registry_service.get_tenant_config(db, agent_id, UUID(tenant_id))
    if config is None:
        raise HTTPException(status_code=404, detail=f"No config for agent_id={agent_id}")
    return config


@router.get("/admin/agents/{agent_id}/config")
async def get_agent_config(
    agent_id: str,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Get the published config snapshot for this tenant+agent."""
    snapshot = await registry_service.get_agent_config_snapshot(
        db, agent_id, UUID(tenant_id)
    )
    if snapshot is None:
        raise HTTPException(
            status_code=404,
            detail=f"No published config for agent_id={agent_id}",
        )
    return {"agent_id": agent_id, "config_snapshot": snapshot}


# ═══════════════════════════════════════════════════════════════════════
# Enable / Disable
# ═══════════════════════════════════════════════════════════════════════


@router.put("/admin/agents/{agent_id}/enable")
async def enable_agent(
    agent_id: str,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Enable an agent for this tenant."""
    success = await registry_service.enable_agent_for_tenant(
        db, agent_id, UUID(tenant_id)
    )
    if not success:
        raise HTTPException(status_code=404, detail=f"No config for agent_id={agent_id}")
    return {"agent_id": agent_id, "is_enabled": True, "status": "enabled"}


@router.put("/admin/agents/{agent_id}/disable")
async def disable_agent(
    agent_id: str,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Disable an agent for this tenant."""
    success = await registry_service.disable_agent_for_tenant(
        db, agent_id, UUID(tenant_id)
    )
    if not success:
        raise HTTPException(status_code=404, detail=f"No config for agent_id={agent_id}")
    return {"agent_id": agent_id, "is_enabled": False, "status": "disabled"}


# ═══════════════════════════════════════════════════════════════════════
# Config versioning (draft / publish / rollback)
# ═══════════════════════════════════════════════════════════════════════


@router.put("/admin/agents/{agent_id}/config")
async def update_config_draft(
    agent_id: str,
    config_data: dict,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> TenantConfigVersionSchema:
    """Create or update a draft config version for this agent."""
    # Use a system actor for now (will use real auth in Phase 5)
    actor = UUID("00000000-0000-0000-0000-000000000000")
    try:
        return await registry_service.update_tenant_config_draft(
            db, agent_id, UUID(tenant_id), config_data, actor
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/admin/agents/{agent_id}/versions")
async def list_versions(
    agent_id: str,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> list[TenantConfigVersionSchema]:
    """List all config versions for this tenant's agent."""
    return await registry_service.list_tenant_config_versions(
        db, agent_id, UUID(tenant_id)
    )


@router.post("/admin/agents/{agent_id}/publish")
async def publish_config(
    agent_id: str,
    body: PublishRequest,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> TenantConfigVersionSchema:
    """Publish the latest draft config version."""
    try:
        return await registry_service.publish_tenant_config(
            db, agent_id, UUID(tenant_id), body.actor_user_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/admin/agents/{agent_id}/rollback")
async def rollback_config(
    agent_id: str,
    body: RollbackRequest,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> TenantConfigVersionSchema:
    """Rollback to a previous published config version."""
    try:
        return await registry_service.rollback_tenant_config(
            db, agent_id, UUID(tenant_id), body.actor_user_id, body.target_version
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


# ═══════════════════════════════════════════════════════════════════════
# Diagnostic bypass — execute by agent_id directly
# ═══════════════════════════════════════════════════════════════════════


@router.post("/admin/execute/by-agent/{agent_id}")
async def execute_by_agent_debug(
    agent_id: str,
    body: ExecuteRequest,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """
    Diagnostic endpoint: skips intent_resolver entirely.
    Validates registry can find the agent + resolve versions.
    Does NOT execute — just returns what would be used.
    """
    tid = UUID(tenant_id)

    # 1. Can registry find the agent?
    agent = await registry_service.get_agent_by_id(db, agent_id, tid)
    if agent is None:
        raise HTTPException(
            status_code=404,
            detail=f"Agent {agent_id} not found or not enabled for this tenant.",
        )

    # 2. Can we resolve versions?
    versions = await registry_service.resolve_execution_versions(db, agent_id, tid)
    if versions is None:
        raise HTTPException(
            status_code=409,
            detail=f"Agent {agent_id} has no published config or definition version.",
        )

    config_version_id, definition_version_id = versions

    # 3. Get snapshots
    config_snapshot = await registry_service.get_agent_config_snapshot(db, agent_id, tid)
    def_snapshot = await registry_service.get_definition_version_snapshot(db, agent_id)

    return {
        "status": "registry_validated",
        "agent_id": agent_id,
        "agent_name": agent.agent_name,
        "handler_class": agent.handler_class,
        "config_version_id": str(config_version_id),
        "definition_version_id": str(definition_version_id),
        "config_snapshot": config_snapshot,
        "definition_snapshot": def_snapshot,
        "allowed_personas": agent.allowed_personas,
        "requires_confirmation": agent.requires_confirmation,
        "is_risky": agent.is_risky,
        "message": "Agent found and versions resolved. Execution would proceed.",
    }


# ═══════════════════════════════════════════════════════════════════════
# Approval / Rejection / Audit
# ═══════════════════════════════════════════════════════════════════════


@router.post("/admin/actions/{execution_id}/approve")
async def approve_execution(
    execution_id: UUID,
    body: dict,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Approve a pending execution that requires manager approval."""
    from app.services.orchestrator import orchestrator

    approver_id = UUID(body.get("approver_id", "00000000-0000-0000-0000-000000000000"))
    result = await orchestrator.approve_execution(
        db, execution_id, UUID(tenant_id), approver_id
    )
    return result


@router.post("/admin/actions/{execution_id}/reject")
async def reject_execution(
    execution_id: UUID,
    body: dict,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Reject a pending execution."""
    from app.services.orchestrator import orchestrator

    approver_id = UUID(body.get("approver_id", "00000000-0000-0000-0000-000000000000"))
    reason = body.get("reason", "Rejected by admin")
    result = await orchestrator.reject_execution(
        db, execution_id, UUID(tenant_id), approver_id, reason
    )
    return result


@router.get("/admin/actions/{execution_id}/audit")
async def get_execution_audit(
    execution_id: UUID,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Get full audit trail for a workflow or action execution."""
    from sqlalchemy import select

    from app.db.models import ActionAuditLog
    from app.services.state_machine import state_machine

    history = await state_machine.get_execution_history(db, execution_id)
    if history:
        return {
            "execution_id": str(execution_id),
            "audit_entries": [
                {
                    "id": str(entry.id),
                    "event_type": entry.event_type,
                    "actor": entry.actor,
                    "outcome": entry.outcome,
                    "payload_hash": entry.payload_hash,
                    "detail": entry.detail,
                    "created_at": entry.created_at.isoformat() if entry.created_at else None,
                }
                for entry in history
            ],
            "total_entries": len(history),
        }

    action_stmt = (
        select(ActionAuditLog)
        .where(
            ActionAuditLog.action_execution_id == execution_id,
            ActionAuditLog.tenant_id == UUID(tenant_id),
        )
        .order_by(ActionAuditLog.created_at.asc())
    )
    action_rows = (await db.execute(action_stmt)).scalars().all()

    return {
        "execution_id": str(execution_id),
        "audit_entries": [
            {
                "id": str(entry.id),
                "event_type": entry.event_type,
                "actor": entry.actor,
                "outcome": entry.outcome,
                "payload_hash": entry.payload_hash,
                "detail": entry.detail,
                "created_at": entry.created_at.isoformat() if entry.created_at else None,
            }
            for entry in action_rows
        ],
        "total_entries": len(action_rows),
    }


@router.get("/admin/actions/{execution_id}/status")
async def get_execution_status_admin(
    execution_id: UUID,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Get execution status with full internal detail (admin view)."""
    from sqlalchemy import select

    from app.db.models import AgentExecution, ExecutionStep

    stmt = select(AgentExecution).where(
        AgentExecution.id == execution_id,
        AgentExecution.tenant_id == UUID(tenant_id),
    )
    result = await db.execute(stmt)
    execution = result.scalar_one_or_none()

    if execution is None:
        raise HTTPException(status_code=404, detail="Execution not found.")

    steps_stmt = (
        select(ExecutionStep)
        .where(ExecutionStep.execution_id == execution_id)
        .order_by(ExecutionStep.step_index.asc())
    )
    steps_result = await db.execute(steps_stmt)
    steps = list(steps_result.scalars().all())

    return {
        "execution_id": str(execution.id),
        "agent_id": execution.agent_id,
        "state": execution.state.value,
        "persona": execution.persona.value,
        "query": execution.query,
        "output_summary": execution.output_summary,
        "output_payload": execution.output_payload,
        "error_detail": execution.error_detail,
        "input_payload": execution.input_payload,
        "config_version_id": str(execution.config_version_id),
        "definition_version_id": str(execution.definition_version_id),
        "chain_depth": execution.chain_depth,
        "started_at": execution.started_at.isoformat() if execution.started_at else None,
        "completed_at": execution.completed_at.isoformat() if execution.completed_at else None,
        "duration_ms": execution.duration_ms,
        "steps": [
            {
                "step_name": s.step_name,
                "step_index": s.step_index,
                "state": s.state.value,
                "input_snapshot": s.input_snapshot,
                "output_snapshot": s.output_snapshot,
                "error_detail": s.error_detail,
                "duration_ms": s.duration_ms,
            }
            for s in steps
        ],
    }
