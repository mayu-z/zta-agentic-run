"""Tests for the state machine — transitions, audit logging, terminal states."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.enums import ExecutionState
from app.services.state_machine import (
    InvalidStateTransitionError,
    StateMachine,
    VALID_TRANSITIONS,
    can_transition,
    transition_sync,
)


# ═══════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════


def _make_execution(state: ExecutionState = ExecutionState.INIT) -> MagicMock:
    """Create a mock AgentExecution."""
    exe = MagicMock()
    exe.id = uuid.uuid4()
    exe.tenant_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    exe.agent_id = "test_v1"
    exe.state = state
    exe.started_at = datetime.now(timezone.utc)
    exe.completed_at = None
    exe.duration_ms = None
    exe.error_detail = None
    return exe


# ═══════════════════════════════════════════════════════════════════════
# Sync transition tests (backward compat)
# ═══════════════════════════════════════════════════════════════════════


class TestStateMachineSyncCompat:
    """Test the synchronous transition functions."""

    def test_valid_init_to_validated(self) -> None:
        result = transition_sync(ExecutionState.INIT, ExecutionState.VALIDATED)
        assert result == ExecutionState.VALIDATED

    def test_valid_init_to_failed(self) -> None:
        result = transition_sync(ExecutionState.INIT, ExecutionState.FAILED)
        assert result == ExecutionState.FAILED

    def test_invalid_init_to_completed(self) -> None:
        with pytest.raises(ValueError):
            transition_sync(ExecutionState.INIT, ExecutionState.COMPLETED)

    def test_valid_running_to_completed(self) -> None:
        result = transition_sync(ExecutionState.RUNNING, ExecutionState.COMPLETED)
        assert result == ExecutionState.COMPLETED

    def test_valid_running_to_waiting_confirmation(self) -> None:
        result = transition_sync(ExecutionState.RUNNING, ExecutionState.WAITING_CONFIRMATION)
        assert result == ExecutionState.WAITING_CONFIRMATION

    def test_invalid_completed_to_running(self) -> None:
        with pytest.raises(ValueError):
            transition_sync(ExecutionState.COMPLETED, ExecutionState.RUNNING)

    def test_failed_is_terminal(self) -> None:
        with pytest.raises(ValueError):
            transition_sync(ExecutionState.FAILED, ExecutionState.RUNNING)

    def test_rolled_back_is_terminal(self) -> None:
        with pytest.raises(ValueError):
            transition_sync(ExecutionState.ROLLED_BACK, ExecutionState.RUNNING)

    def test_completed_can_rollback(self) -> None:
        result = transition_sync(ExecutionState.COMPLETED, ExecutionState.ROLLED_BACK)
        assert result == ExecutionState.ROLLED_BACK

    def test_waiting_confirmation_to_running(self) -> None:
        result = transition_sync(ExecutionState.WAITING_CONFIRMATION, ExecutionState.RUNNING)
        assert result == ExecutionState.RUNNING

    def test_resumed_to_running(self) -> None:
        result = transition_sync(ExecutionState.RESUMED, ExecutionState.RUNNING)
        assert result == ExecutionState.RUNNING

    def test_waiting_approval_to_resumed(self) -> None:
        result = transition_sync(ExecutionState.WAITING_APPROVAL, ExecutionState.RESUMED)
        assert result == ExecutionState.RESUMED


# ═══════════════════════════════════════════════════════════════════════
# Async DB-backed transition tests (Phase 4)
# ═══════════════════════════════════════════════════════════════════════


class TestStateMachineAsync:
    """Test the StateMachine class with DB persistence."""

    @pytest.mark.asyncio
    async def test_valid_transitions_all_pass(self) -> None:
        """Test every valid transition in the matrix."""
        sm = StateMachine()
        for from_state, to_states in VALID_TRANSITIONS.items():
            for to_state in to_states:
                exe = _make_execution(from_state)
                db = AsyncMock()
                result = await sm.transition(db, exe, to_state, actor="test")
                assert result.state == to_state

    @pytest.mark.asyncio
    async def test_invalid_transition_raises(self) -> None:
        """INIT → COMPLETED should raise InvalidStateTransitionError."""
        sm = StateMachine()
        exe = _make_execution(ExecutionState.INIT)
        db = AsyncMock()
        with pytest.raises(InvalidStateTransitionError):
            await sm.transition(db, exe, ExecutionState.COMPLETED, actor="test")

    @pytest.mark.asyncio
    async def test_audit_log_written_on_transition(self) -> None:
        """Verify db.add() is called for audit log entry."""
        sm = StateMachine()
        exe = _make_execution(ExecutionState.INIT)
        db = AsyncMock()
        await sm.transition(db, exe, ExecutionState.VALIDATED, actor="test")
        # db.add() should have been called for the audit entry
        db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_payload_hash_is_sha256(self) -> None:
        """Verify the audit log entry has a 64-char hex payload_hash."""
        sm = StateMachine()
        exe = _make_execution(ExecutionState.INIT)
        db = AsyncMock()
        await sm.transition(db, exe, ExecutionState.VALIDATED, actor="test")
        # Get the audit entry from db.add() call
        audit_entry = db.add.call_args[0][0]
        assert len(audit_entry.payload_hash) == 64
        # Verify it's valid hex
        int(audit_entry.payload_hash, 16)

    def test_is_terminal_completed(self) -> None:
        sm = StateMachine()
        assert sm.is_terminal(ExecutionState.COMPLETED) is True

    def test_is_terminal_failed(self) -> None:
        sm = StateMachine()
        assert sm.is_terminal(ExecutionState.FAILED) is True

    def test_is_terminal_running(self) -> None:
        sm = StateMachine()
        assert sm.is_terminal(ExecutionState.RUNNING) is False

    def test_requires_confirmation(self) -> None:
        sm = StateMachine()
        assert sm.requires_confirmation(ExecutionState.WAITING_CONFIRMATION) is True
        assert sm.requires_confirmation(ExecutionState.RUNNING) is False

    def test_requires_approval(self) -> None:
        sm = StateMachine()
        assert sm.requires_approval(ExecutionState.WAITING_APPROVAL) is True
        assert sm.requires_approval(ExecutionState.RUNNING) is False
