"""
Handler registry — maps agent_id → handler class.

All 11 concrete handlers are imported and registered here.
"""

from __future__ import annotations

from typing import Type

from app.agents.base_handler import BaseHandler
from app.agents.handlers.bulk_notification import BulkNotificationHandler
from app.agents.handlers.email_draft_send import EmailDraftSendHandler
from app.agents.handlers.fee_reminder import FeeReminderHandler
from app.agents.handlers.leave_approval import LeaveApprovalHandler
from app.agents.handlers.leave_balance import LeaveBalanceHandler
from app.agents.handlers.meeting_scheduler import MeetingSchedulerHandler
from app.agents.handlers.payroll_query import PayrollQueryHandler
from app.agents.handlers.refund_processing import RefundProcessingHandler
from app.agents.handlers.result_notification import ResultNotificationHandler
from app.agents.handlers.sensitive_field_monitor import SensitiveFieldMonitorHandler
from app.agents.handlers.upi_payment import UPIPaymentHandler
from app.core.logging import get_logger

logger = get_logger(__name__)

# ── Registry ──────────────────────────────────────────────────────────

_HANDLER_REGISTRY: dict[str, Type[BaseHandler]] = {}


def _register(cls: Type[BaseHandler]) -> None:
    """Register a handler class by its agent_id."""
    _HANDLER_REGISTRY[cls.agent_id] = cls


def _build_registry() -> None:
    """One-time population of the handler registry."""
    handlers: list[Type[BaseHandler]] = [
        LeaveBalanceHandler,
        LeaveApprovalHandler,
        UPIPaymentHandler,
        MeetingSchedulerHandler,
        SensitiveFieldMonitorHandler,
        ResultNotificationHandler,
        FeeReminderHandler,
        EmailDraftSendHandler,
        BulkNotificationHandler,
        RefundProcessingHandler,
        PayrollQueryHandler,
    ]
    for handler_cls in handlers:
        _register(handler_cls)
    logger.info(
        "handler_registry_built",
        extra={"detail": {"count": len(_HANDLER_REGISTRY), "agent_ids": list(_HANDLER_REGISTRY.keys())}},
    )


def get_handler_registry() -> dict[str, Type[BaseHandler]]:
    """Return the handler registry, building it on first access."""
    if not _HANDLER_REGISTRY:
        _build_registry()
    return _HANDLER_REGISTRY
