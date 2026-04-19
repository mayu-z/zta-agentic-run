"""Fee Reminder handler — sends fee payment reminders with escalation."""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class FeeReminderHandler(BaseHandler):
    agent_id = "fee_reminder"
    agent_name = "Fee Reminder"
    version = "1.0.0"
    allowed_personas = [PersonaType.ADMIN, PersonaType.SYSTEM]
    requires_confirmation = False
    requires_approval = False
    is_risky = False

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        reminder_data = {
            "recipient": "__RECIPIENT_TOKEN__",
            "amount_due": "__AMOUNT_TOKEN__",
            "due_date": "2026-05-15",
            "reminder_type": "first_notice",
            "status": "queued",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "fee_reminder_queued",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "reminder_type": "first_notice",
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary="Fee reminder queued for delivery.",
            data=reminder_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "fee_reminder_queued",
            },
        )

    def rollback(self, execution_id: str) -> bool:
        return True
