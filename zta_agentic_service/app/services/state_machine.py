"""
State Machine — strict execution lifecycle management.

Every transition is validated against the transition matrix,
persisted to the DB, and recorded in the immutable audit log.
No state can be skipped.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.enums import ExecutionState
from app.db.models import AgentExecution, ExecutionAuditLog

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Transition matrix — THE source of truth
# ═══════════════════════════════════════════════════════════════════════

VALID_TRANSITIONS: dict[ExecutionState, list[ExecutionState]] = {
    ExecutionState.INIT: [
        ExecutionState.VALIDATED,
        ExecutionState.FAILED,
    ],
    ExecutionState.VALIDATED: [
        ExecutionState.RUNNING,
        ExecutionState.FAILED,
    ],
    ExecutionState.RUNNING: [
        ExecutionState.WAITING_CONFIRMATION,
        ExecutionState.WAITING_APPROVAL,
        ExecutionState.COMPLETED,
        ExecutionState.FAILED,
    ],
    ExecutionState.WAITING_CONFIRMATION: [
        ExecutionState.RUNNING,
        ExecutionState.FAILED,
    ],
    ExecutionState.WAITING_APPROVAL: [
        ExecutionState.RESUMED,
        ExecutionState.FAILED,
    ],
    ExecutionState.RESUMED: [
        ExecutionState.RUNNING,
        ExecutionState.FAILED,
    ],
    ExecutionState.COMPLETED: [
        ExecutionState.ROLLED_BACK,
    ],
    ExecutionState.FAILED: [],
    ExecutionState.ROLLED_BACK: [],
}

TERMINAL_STATES = {
    ExecutionState.COMPLETED,
    ExecutionState.FAILED,
    ExecutionState.ROLLED_BACK,
}


# ═══════════════════════════════════════════════════════════════════════
# Errors
# ═══════════════════════════════════════════════════════════════════════


class InvalidStateTransitionError(Exception):
    """Raised when an invalid state transition is attempted."""

    def __init__(self, current: ExecutionState, target: ExecutionState) -> None:
        allowed = [s.value for s in VALID_TRANSITIONS.get(current, [])]
        super().__init__(
            f"Invalid transition: {current.value} → {target.value}. "
            f"Allowed from {current.value}: {allowed}"
        )
        self.current = current
        self.target = target


# ═══════════════════════════════════════════════════════════════════════
# Helper functions (backward compat)
# ═══════════════════════════════════════════════════════════════════════


def can_transition(current: ExecutionState, target: ExecutionState) -> bool:
    """Check whether a state transition is valid."""
    return target in VALID_TRANSITIONS.get(current, [])


def transition_sync(current: ExecutionState, target: ExecutionState) -> ExecutionState:
    """Synchronous transition validation (no DB). Raises ValueError."""
    if not can_transition(current, target):
        raise ValueError(
            f"Invalid state transition: {current.value} → {target.value}. "
            f"Allowed: {[s.value for s in VALID_TRANSITIONS.get(current, [])]}"
        )
    return target


# ═══════════════════════════════════════════════════════════════════════
# StateMachine class — DB-backed transitions + audit log
# ═══════════════════════════════════════════════════════════════════════


class StateMachine:
    """Manages execution state transitions with full audit trail."""

    async def transition(
        self,
        db: AsyncSession,
        execution: AgentExecution,
        new_state: ExecutionState,
        actor: str,
        detail: dict | None = None,
    ) -> AgentExecution:
        """
        1. Validate transition is allowed
        2. Update execution.state in DB
        3. Set timestamps/error_detail for terminal states
        4. Write to execution_audit_log
        5. Return updated execution
        """
        current_state = execution.state
        if not can_transition(current_state, new_state):
            raise InvalidStateTransitionError(current_state, new_state)

        now = datetime.now(timezone.utc)

        # Update execution state
        execution.state = new_state

        # Handle terminal state metadata
        if new_state == ExecutionState.COMPLETED:
            execution.completed_at = now
            if execution.started_at:
                delta = now - execution.started_at
                execution.duration_ms = int(delta.total_seconds() * 1000)

        if new_state == ExecutionState.FAILED:
            execution.completed_at = now
            if execution.started_at:
                delta = now - execution.started_at
                execution.duration_ms = int(delta.total_seconds() * 1000)
            if detail and "error" in detail:
                execution.error_detail = detail["error"]

        if new_state == ExecutionState.ROLLED_BACK:
            execution.completed_at = now

        # Build payload hash
        hash_input = (
            f"{execution.id}:{new_state.value}:{actor}:"
            f"{now.isoformat()}"
        )
        payload_hash = hashlib.sha256(hash_input.encode()).hexdigest()

        # Write audit log entry
        audit_entry = ExecutionAuditLog(
            execution_id=execution.id,
            tenant_id=execution.tenant_id,
            step_name=None,
            actor=actor,
            event_type=f"state_{new_state.value}",
            outcome=new_state.value,
            payload_hash=payload_hash,
            detail=detail,
        )
        db.add(audit_entry)
        await db.flush()

        logger.info(
            "state_transition",
            extra={
                "detail": {
                    "execution_id": str(execution.id),
                    "from": current_state.value,
                    "to": new_state.value,
                    "actor": actor,
                }
            },
        )

        return execution

    def is_terminal(self, state: ExecutionState) -> bool:
        """Returns True for COMPLETED, FAILED, ROLLED_BACK."""
        return state in TERMINAL_STATES

    def requires_confirmation(self, state: ExecutionState) -> bool:
        """Returns True for WAITING_CONFIRMATION."""
        return state == ExecutionState.WAITING_CONFIRMATION

    def requires_approval(self, state: ExecutionState) -> bool:
        """Returns True for WAITING_APPROVAL."""
        return state == ExecutionState.WAITING_APPROVAL

    async def get_execution_history(
        self,
        db: AsyncSession,
        execution_id: UUID,
    ) -> list[ExecutionAuditLog]:
        """Returns full audit trail for an execution."""
        stmt = (
            select(ExecutionAuditLog)
            .where(ExecutionAuditLog.execution_id == execution_id)
            .order_by(ExecutionAuditLog.created_at.asc())
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())


# Module-level singleton
state_machine = StateMachine()

# Backward-compat alias for Phase 1 tests
transition = transition_sync
