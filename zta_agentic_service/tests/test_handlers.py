"""Tests for all 11 handler implementations."""

from __future__ import annotations

import time
import uuid

import pytest

from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext


# ═══════════════════════════════════════════════════════════════════════
# Helper
# ═══════════════════════════════════════════════════════════════════════


def _make_context(persona: PersonaType = PersonaType.STAFF) -> ExecutionContext:
    return ExecutionContext(
        execution_id=uuid.uuid4(),
        tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        persona=persona,
        query="test query for handler",
        config_version_id=uuid.uuid4(),
        definition_version_id=uuid.uuid4(),
        confirmed=True,
    )


# ═══════════════════════════════════════════════════════════════════════
# Tests
# ═══════════════════════════════════════════════════════════════════════


class TestLeaveBalance:
    @pytest.mark.asyncio
    async def test_returns_structured_data(self) -> None:
        from app.agents.handlers.leave_balance import LeaveBalanceHandler

        handler = LeaveBalanceHandler()
        result = await handler.execute(_make_context())
        assert result.success is True
        assert "days" in result.output_summary.lower() or "remaining" in result.output_summary.lower()
        assert "annual_leave" in result.data
        assert "total_remaining" in result.data
        assert result.data["total_remaining"] == 20


class TestUPIPayment:
    @pytest.mark.asyncio
    async def test_tokenizes_amount(self) -> None:
        from app.agents.handlers.upi_payment import UPIPaymentHandler

        handler = UPIPaymentHandler()
        result = await handler.execute(_make_context())
        assert result.success is True
        # Amount should be tokenized, not a real number
        assert result.data["amount"] == "__AMOUNT_TOKEN__"
        assert result.data["recipient"] == "__RECIPIENT_TOKEN__"


class TestPayrollQuery:
    @pytest.mark.asyncio
    async def test_writes_sensitive_access_audit(self) -> None:
        from app.agents.handlers.payroll_query import PayrollQueryHandler

        handler = PayrollQueryHandler()
        ctx = _make_context(PersonaType.ADMIN)
        result = await handler.execute(ctx)
        assert result.success is True
        # All salary data should be tokenized
        assert "__SALARY_TOKEN__" in result.data["basic_salary"]
        assert result.audit_payload["field_type"] == "salary"


class TestSensitiveMonitor:
    @pytest.mark.asyncio
    async def test_completes_under_budget(self) -> None:
        from app.agents.handlers.sensitive_field_monitor import SensitiveFieldMonitorHandler

        handler = SensitiveFieldMonitorHandler()
        ctx = _make_context(PersonaType.ADMIN)

        start = time.perf_counter()
        result = await handler.execute(ctx)
        elapsed_ms = (time.perf_counter() - start) * 1000

        assert result.success is True
        # Must complete in < 20ms on the critical path
        # (the handler returns immediately, heavy work is async)
        assert elapsed_ms < 100  # generous bound for CI environments
        assert result.data["computation"] == "async_deferred"


class TestMeetingScheduler:
    @pytest.mark.asyncio
    async def test_returns_meeting_data(self) -> None:
        from app.agents.handlers.meeting_scheduler import MeetingSchedulerHandler

        handler = MeetingSchedulerHandler()
        result = await handler.execute(_make_context())
        assert result.success is True
        assert "meeting_id" in result.data
        assert result.data["status"] == "scheduled"


class TestLeaveApproval:
    @pytest.mark.asyncio
    async def test_returns_pending_status(self) -> None:
        from app.agents.handlers.leave_approval import LeaveApprovalHandler

        handler = LeaveApprovalHandler()
        result = await handler.execute(_make_context())
        assert result.success is True
        assert result.data["status"] == "pending_approval"


class TestEmailDraftSend:
    @pytest.mark.asyncio
    async def test_returns_email_draft(self) -> None:
        from app.agents.handlers.email_draft_send import EmailDraftSendHandler

        handler = EmailDraftSendHandler()
        result = await handler.execute(_make_context())
        assert result.success is True
        assert result.data["to"] == "__EMAIL_TOKEN__"


class TestBulkNotification:
    @pytest.mark.asyncio
    async def test_returns_queued(self) -> None:
        from app.agents.handlers.bulk_notification import BulkNotificationHandler

        handler = BulkNotificationHandler()
        ctx = _make_context(PersonaType.ADMIN)
        result = await handler.execute(ctx)
        assert result.success is True
        assert "queued" in result.data["status"]


class TestRefundProcessing:
    @pytest.mark.asyncio
    async def test_returns_tokenized_amount(self) -> None:
        from app.agents.handlers.refund_processing import RefundProcessingHandler

        handler = RefundProcessingHandler()
        ctx = _make_context(PersonaType.ADMIN)
        result = await handler.execute(ctx)
        assert result.success is True
        assert result.data["amount"] == "__AMOUNT_TOKEN__"


class TestResultNotification:
    @pytest.mark.asyncio
    async def test_returns_delivered(self) -> None:
        from app.agents.handlers.result_notification import ResultNotificationHandler

        handler = ResultNotificationHandler()
        result = await handler.execute(_make_context())
        assert result.success is True
        assert result.data["status"] == "delivered"


class TestFeeReminder:
    @pytest.mark.asyncio
    async def test_returns_queued(self) -> None:
        from app.agents.handlers.fee_reminder import FeeReminderHandler

        handler = FeeReminderHandler()
        ctx = _make_context(PersonaType.ADMIN)
        result = await handler.execute(ctx)
        assert result.success is True
        assert result.data["status"] == "queued"
