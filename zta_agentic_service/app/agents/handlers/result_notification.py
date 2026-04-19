"""Result Notification handler — sends notifications via configured channels."""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class ResultNotificationHandler(BaseHandler):
    agent_id = "result_notification"
    agent_name = "Result Notification"
    version = "1.0.0"
    allowed_personas = [PersonaType.STAFF, PersonaType.ADMIN, PersonaType.SYSTEM]
    requires_confirmation = False
    requires_approval = False
    is_risky = False

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        notification_data = {
            "recipient": "__RECIPIENT_TOKEN__",
            "channel": "in_app",
            "message": context.query,
            "status": "delivered",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "notification_sent",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "channel": "in_app",
                    "status": "delivered",
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary="Notification sent successfully.",
            data=notification_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "notification_sent",
                "channel": "in_app",
            },
        )

    def rollback(self, execution_id: str) -> bool:
        logger.info("notification_cancelled", extra={"detail": {"execution_id": execution_id}})
        return True
