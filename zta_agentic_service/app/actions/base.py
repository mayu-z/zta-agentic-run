"""
Base action class — abstract interface for all 12 action templates.

Actions extend the handler pattern with dry_run, richer rollback,
ticketing integration, and tamper-evident audit logging.
"""

from __future__ import annotations

import hashlib
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.logging import get_logger
from app.schemas.execution import ExecutionContext

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Result schemas
# ═══════════════════════════════════════════════════════════════════════


class PreviewResult(BaseModel):
    """Returned by dry_run() — shows what WOULD happen."""
    action_id: str
    preview_only: bool = True
    affected_records: int = 0
    affected_record_ids: list[str] = Field(default_factory=list)
    estimated_impact: str = "low"
    reversible: bool = True
    warnings: list[str] = Field(default_factory=list)


class ActionResult(BaseModel):
    """Returned by execute() — actual execution outcome."""
    success: bool
    action_id: str
    output_summary: str = ""
    affected_count: int = 0
    data: dict = Field(default_factory=dict)
    ticket_id: str | None = None
    rollback_available: bool = False


class RollbackResult(BaseModel):
    """Returned by rollback() — what was undone."""
    success: bool
    action_id: str
    rolled_back_steps: list[str] = Field(default_factory=list)
    summary: str = ""


# ═══════════════════════════════════════════════════════════════════════
# Base class
# ═══════════════════════════════════════════════════════════════════════


class BaseAction(ABC):
    """Abstract base for all action templates."""

    action_id: str = ""
    action_name: str = ""
    category: str = ""
    required_permissions: list[str] = []
    requires_approval: bool = False
    requires_confirmation: bool = False
    is_risky: bool = False
    rollback_strategy: str = "none"
    dry_run_supported: bool = True
    ticketing_enabled: bool = False

    @abstractmethod
    async def dry_run(self, context: ExecutionContext) -> PreviewResult:
        """Preview what this action WOULD do without committing."""
        raise NotImplementedError

    @abstractmethod
    async def execute(self, context: ExecutionContext) -> ActionResult:
        """Execute the action for real. All DB writes committed."""
        raise NotImplementedError

    @abstractmethod
    async def rollback(self, execution_id: UUID) -> RollbackResult:
        """Undo this action's effects. Must be idempotent."""
        raise NotImplementedError

    async def audit_log(
        self,
        db: object,
        action_execution_id: UUID,
        tenant_id: UUID,
        step_name: str,
        actor: str,
        event_type: str,
        outcome: str,
        detail: dict | None = None,
    ) -> None:
        """
        Write to action_audit_log with SHA-256 tamper-detection hash.
        Never raises — logs failures and continues.
        """
        try:
            from app.db.models import ActionAuditLog

            ts = datetime.now(timezone.utc).isoformat()
            raw = f"{action_execution_id}{step_name}{actor}{outcome}{ts}"
            payload_hash = hashlib.sha256(raw.encode()).hexdigest()

            entry = ActionAuditLog(
                action_execution_id=action_execution_id,
                tenant_id=tenant_id,
                step_name=step_name,
                actor=actor,
                event_type=event_type,
                outcome=outcome,
                payload_hash=payload_hash,
                detail=detail or {},
            )
            db.add(entry)  # type: ignore[union-attr]
            logger.info(
                "action_audit_logged",
                extra={
                    "detail": {
                        "action_execution_id": str(action_execution_id),
                        "event_type": event_type,
                        "outcome": outcome,
                    }
                },
            )
        except Exception as exc:
            logger.warning(
                "action_audit_log_failed",
                extra={"detail": {"error": str(exc)}},
            )
