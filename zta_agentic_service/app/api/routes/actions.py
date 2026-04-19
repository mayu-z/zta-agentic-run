"""
Action routes — execute, dry-run, approve, reject, and audit action templates.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.actions.base import BaseAction
from app.api.dependencies import get_db_session, require_tenant_id
from app.core.logging import get_logger
from app.db.models import ActionAuditLog, ActionExecution, ActionRegistry
from app.schemas.execution import ExecuteRequest
from app.services.step_executor import run_template_steps_for_action
from app.services.template_validator import template_validator

logger = get_logger(__name__)
router = APIRouter(prefix="/actions", tags=["actions"])

# ── Action registry (in-memory) ──────────────────────────────────────

_ACTION_REGISTRY: dict[str, type[BaseAction]] = {}


def _build_action_registry() -> None:
    from app.actions.audit_export import AuditExportAction
    from app.actions.bulk_soft_delete import BulkSoftDeleteAction
    from app.actions.connector_refresh import ConnectorRefreshAction
    from app.actions.consent_withdrawal import ConsentWithdrawalAction
    from app.actions.dsar_request import DSARRequestAction
    from app.actions.erasure_request import ErasureRequestAction
    from app.actions.escalate_to_manager import EscalateToManagerAction
    from app.actions.field_masking_update import FieldMaskingUpdateAction
    from app.actions.incident_response import IncidentResponseAction
    from app.actions.policy_update import PolicyUpdateAction
    from app.actions.scheduled_reporting import ScheduledReportingAction
    from app.actions.segment_activation import SegmentActivationAction

    for cls in [DSARRequestAction, ErasureRequestAction, EscalateToManagerAction,
                BulkSoftDeleteAction, FieldMaskingUpdateAction, ConsentWithdrawalAction,
                IncidentResponseAction, PolicyUpdateAction, ConnectorRefreshAction,
                AuditExportAction, SegmentActivationAction, ScheduledReportingAction]:
        _ACTION_REGISTRY[cls.action_id] = cls


def _get_action(action_id: str) -> BaseAction:
    if not _ACTION_REGISTRY:
        _build_action_registry()
    cls = _ACTION_REGISTRY.get(action_id)
    if not cls:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found.")
    return cls()


def _payload_hash(*parts: str) -> str:
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _add_action_audit(
    db: AsyncSession,
    action_exec: ActionExecution,
    *,
    step_name: str,
    actor: str,
    event_type: str,
    outcome: str,
    detail: dict | None = None,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    payload = json.dumps(detail or {}, sort_keys=True)
    db.add(
        ActionAuditLog(
            action_execution_id=action_exec.id,
            tenant_id=action_exec.tenant_id,
            step_name=step_name,
            actor=actor,
            event_type=event_type,
            outcome=outcome,
            payload_hash=_payload_hash(str(action_exec.id), step_name, actor, outcome, now_iso, payload),
            detail=detail or {},
        )
    )


# ═══════════════════════════════════════════════════════════════════════
# GET /actions — list all active actions
# ═══════════════════════════════════════════════════════════════════════

@router.get("")
async def list_actions(
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    stmt = select(ActionRegistry).where(ActionRegistry.is_active == True).order_by(ActionRegistry.action_id)
    result = await db.execute(stmt)
    actions = list(result.scalars().all())
    return {
        "actions": [
            {
                "action_id": a.action_id,
                "action_name": a.action_name,
                "description": a.description,
                "category": a.category,
                "required_permissions": a.required_permissions,
                "requires_approval": a.requires_approval,
                "requires_confirmation": a.requires_confirmation,
                "dry_run_supported": a.dry_run_supported,
                "rollback_strategy": a.rollback_strategy,
                "ticketing_enabled": a.ticketing_enabled,
                "is_active": a.is_active,
            }
            for a in actions
        ],
        "total": len(actions),
    }


# ═══════════════════════════════════════════════════════════════════════
# GET /actions/{action_id} — action metadata
# ═══════════════════════════════════════════════════════════════════════

@router.get("/{action_id}")
async def get_action(
    action_id: str,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    stmt = select(ActionRegistry).where(ActionRegistry.action_id == action_id)
    result = await db.execute(stmt)
    action = result.scalar_one_or_none()
    if not action:
        raise HTTPException(status_code=404, detail="Action not found.")
    # Get execution count
    exec_stmt = select(ActionExecution).where(
        ActionExecution.action_id == action_id,
        ActionExecution.tenant_id == UUID(tenant_id),
    )
    exec_result = await db.execute(exec_stmt)
    execs = list(exec_result.scalars().all())
    return {
        "action_id": action.action_id,
        "action_name": action.action_name,
        "description": action.description,
        "category": action.category,
        "required_permissions": action.required_permissions,
        "requires_approval": action.requires_approval,
        "requires_confirmation": action.requires_confirmation,
        "dry_run_supported": action.dry_run_supported,
        "rollback_strategy": action.rollback_strategy,
        "ticketing_enabled": action.ticketing_enabled,
        "execution_count": len(execs),
    }


# ═══════════════════════════════════════════════════════════════════════
# POST /actions/{action_id}/execute
# ═══════════════════════════════════════════════════════════════════════

@router.post("/{action_id}/execute")
async def execute_action(
    action_id: str,
    request: ExecuteRequest,
    dry_run: bool = Query(default=False),
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    stmt = select(ActionRegistry).where(
        ActionRegistry.action_id == action_id,
        ActionRegistry.is_active.is_(True),
    )
    row = await db.execute(stmt)
    action = row.scalar_one_or_none()
    if action is None:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found.")

    template = action.template_config or {}
    validation = template_validator.validate(template)
    if not validation.valid:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_action_template", "errors": validation.errors},
        )

    allowed_personas = template.get("allowed_personas") or action.required_permissions or []
    if request.persona.value not in allowed_personas:
        raise HTTPException(status_code=403, detail=f"Persona '{request.persona.value}' not allowed.")

    from app.schemas.execution import ExecutionContext
    context = ExecutionContext(
        execution_id=uuid.uuid4(),
        tenant_id=UUID(tenant_id),
        persona=request.persona,
        query=request.query,
        config_version_id=uuid.uuid4(),
        confirmed=request.confirmed,
        metadata=request.metadata,
    )

    # Create action_executions row
    action_exec = ActionExecution(
        tenant_id=UUID(tenant_id),
        action_id=action_id,
        triggered_by=request.persona.value,
        dry_run=dry_run,
        input_payload=request.metadata,
        state="running",
    )
    db.add(action_exec)
    await db.flush()
    _add_action_audit(
        db,
        action_exec,
        step_name="init",
        actor=request.persona.value,
        event_type="execution_started",
        outcome="running",
        detail={"action_id": action_id, "dry_run": dry_run},
    )

    if dry_run:
        step_types = [
            str(step.get("type"))
            for step in (template.get("steps") or [])
            if isinstance(step, dict)
        ]
        preview = {
            "action_id": action_id,
            "preview_only": True,
            "affected_records": len(step_types),
            "affected_record_ids": [],
            "estimated_impact": "high" if "db_write" in step_types else "low",
            "reversible": bool(template.get("rollback_steps")),
            "warnings": [
                "Dry run is structural preview only; no template steps were executed."
            ],
        }
        action_exec.state = "completed"
        action_exec.preview_payload = preview
        action_exec.output_summary = f"Preview: {preview['affected_records']} template steps would run."
        action_exec.completed_at = datetime.now(timezone.utc)
        _add_action_audit(
            db,
            action_exec,
            step_name="dry_run",
            actor=request.persona.value,
            event_type="preview_generated",
            outcome="success",
            detail=preview,
        )
        await db.commit()
        return {
            "execution_id": str(action_exec.id),
            "action_id": action_id,
            "preview_only": True,
            "state": "completed",
            **preview,
        }

    # Check confirmation
    requires_confirmation = bool(template.get("requires_confirmation", action.requires_confirmation))
    if requires_confirmation and not request.confirmed:
        action_exec.state = "waiting_confirmation"
        token = uuid.uuid4()
        _add_action_audit(
            db,
            action_exec,
            step_name="precheck",
            actor=request.persona.value,
            event_type="waiting_confirmation",
            outcome="pending",
            detail={"requires_confirmation": True},
        )
        await db.commit()
        return {
            "execution_id": str(action_exec.id),
            "action_id": action_id,
            "state": "waiting_confirmation",
            "requires_confirmation": True,
            "confirmation_token": str(token),
            "output_summary": "This action requires confirmation before proceeding.",
        }

    # Execute
    try:
        outputs = await run_template_steps_for_action(db, action_exec, template, context)
        action_exec.state = "completed"
        action_exec.result_payload = outputs
        action_exec.output_summary = str(outputs.get("summary") or "Action completed.")
        action_exec.rollback_available = bool(template.get("rollback_steps"))
        action_exec.ticket_id = str(outputs.get("ticket_id")) if outputs.get("ticket_id") else None
        action_exec.completed_at = datetime.now(timezone.utc)
        _add_action_audit(
            db,
            action_exec,
            step_name="execute",
            actor=request.persona.value,
            event_type="execution_completed",
            outcome="success",
            detail={"summary": action_exec.output_summary},
        )

        await db.commit()
        return {
            "execution_id": str(action_exec.id),
            "action_id": action_id,
            "state": action_exec.state,
            "success": True,
            "output_summary": action_exec.output_summary,
            "affected_count": len(template.get("steps") or []),
            "data": outputs,
            "ticket_id": action_exec.ticket_id,
            "rollback_available": action_exec.rollback_available,
        }
    except Exception as exc:
        action_exec.state = "failed"
        action_exec.error_detail = str(exc)
        action_exec.completed_at = datetime.now(timezone.utc)
        _add_action_audit(
            db,
            action_exec,
            step_name="execute",
            actor=request.persona.value,
            event_type="execution_failed",
            outcome="failed",
            detail={"error": str(exc)},
        )
        await db.commit()
        raise HTTPException(status_code=500, detail="Action execution failed.")


# ═══════════════════════════════════════════════════════════════════════
# GET /actions/executions/{execution_id}
# ═══════════════════════════════════════════════════════════════════════

@router.get("/executions/{execution_id}")
async def get_action_execution(
    execution_id: UUID,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    stmt = select(ActionExecution).where(
        ActionExecution.id == execution_id,
        ActionExecution.tenant_id == UUID(tenant_id),
    )
    result = await db.execute(stmt)
    exe = result.scalar_one_or_none()
    if not exe:
        raise HTTPException(status_code=404, detail="Action execution not found.")
    # Load audit trail
    audit_stmt = select(ActionAuditLog).where(
        ActionAuditLog.action_execution_id == execution_id,
    ).order_by(ActionAuditLog.created_at.desc()).limit(20)
    audit_result = await db.execute(audit_stmt)
    audit_entries = list(audit_result.scalars().all())
    return {
        "execution_id": str(exe.id),
        "action_id": exe.action_id,
        "state": exe.state,
        "dry_run": exe.dry_run,
        "output_summary": exe.output_summary,
        "result_payload": exe.result_payload,
        "preview_payload": exe.preview_payload,
        "ticket_id": exe.ticket_id,
        "rollback_available": exe.rollback_available,
        "error_detail": exe.error_detail,
        "created_at": exe.created_at.isoformat() if exe.created_at else None,
        "completed_at": exe.completed_at.isoformat() if exe.completed_at else None,
        "audit_trail": [
            {"step_name": a.step_name, "event_type": a.event_type, "outcome": a.outcome,
             "payload_hash": a.payload_hash, "created_at": a.created_at.isoformat() if a.created_at else None}
            for a in audit_entries
        ],
    }


# ═══════════════════════════════════════════════════════════════════════
# POST /actions/executions/{execution_id}/approve
# ═══════════════════════════════════════════════════════════════════════

@router.post("/executions/{execution_id}/approve")
async def approve_action(
    execution_id: UUID,
    body: dict,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    stmt = select(ActionExecution).where(
        ActionExecution.id == execution_id,
        ActionExecution.tenant_id == UUID(tenant_id),
    )
    result = await db.execute(stmt)
    exe = result.scalar_one_or_none()
    if not exe:
        raise HTTPException(status_code=404, detail="Execution not found.")
    if exe.state != "waiting_approval":
        raise HTTPException(status_code=400, detail=f"Cannot approve execution in state '{exe.state}'.")
    exe.state = "completed"
    exe.completed_at = datetime.now(timezone.utc)
    exe.output_summary = "Approved and executed."
    await db.commit()
    return {"execution_id": str(exe.id), "state": exe.state, "message": "Action approved."}


# ═══════════════════════════════════════════════════════════════════════
# POST /actions/executions/{execution_id}/reject
# ═══════════════════════════════════════════════════════════════════════

@router.post("/executions/{execution_id}/reject")
async def reject_action(
    execution_id: UUID,
    body: dict,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    stmt = select(ActionExecution).where(
        ActionExecution.id == execution_id,
        ActionExecution.tenant_id == UUID(tenant_id),
    )
    result = await db.execute(stmt)
    exe = result.scalar_one_or_none()
    if not exe:
        raise HTTPException(status_code=404, detail="Execution not found.")
    exe.state = "failed"
    exe.error_detail = body.get("reason", "Rejected")
    exe.completed_at = datetime.now(timezone.utc)
    await db.commit()
    return {"execution_id": str(exe.id), "state": exe.state, "message": "Action rejected."}


# ═══════════════════════════════════════════════════════════════════════
# GET /actions/executions/{execution_id}/audit
# ═══════════════════════════════════════════════════════════════════════

@router.get("/executions/{execution_id}/audit")
async def get_action_audit(
    execution_id: UUID,
    tenant_id: str = Depends(require_tenant_id),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    stmt = select(ActionAuditLog).where(
        ActionAuditLog.action_execution_id == execution_id,
        ActionAuditLog.tenant_id == UUID(tenant_id),
    ).order_by(ActionAuditLog.created_at.asc())
    result = await db.execute(stmt)
    entries = list(result.scalars().all())
    return {
        "execution_id": str(execution_id),
        "audit_entries": [
            {"id": str(e.id), "step_name": e.step_name, "actor": e.actor,
             "event_type": e.event_type, "outcome": e.outcome,
             "payload_hash": e.payload_hash, "detail": e.detail,
             "created_at": e.created_at.isoformat() if e.created_at else None}
            for e in entries
        ],
        "total_entries": len(entries),
    }
