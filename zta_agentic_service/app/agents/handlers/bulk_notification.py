"""Bulk Notification handler — sends notifications in bulk (risky)."""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class BulkNotificationHandler(BaseHandler):
    agent_id = "bulk_notification"
    agent_name = "Bulk Notification"
    version = "1.0.0"
    allowed_personas = [PersonaType.ADMIN, PersonaType.SYSTEM]
    requires_confirmation = True
    requires_approval = True
    is_risky = True

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        bulk_data = {
            "message": context.query,
            "target_count": 150,
            "persona_filter": "all",
            "channel": "in_app",
            "status": "queued_for_delivery",
            "batch_size": 50,
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "bulk_notification_queued",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "target_count": bulk_data["target_count"],
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary=f"Bulk notification queued for {bulk_data['target_count']} recipients.",
            data=bulk_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "bulk_notification_queued",
                "target_count": bulk_data["target_count"],
            },
        )

    def rollback(self, execution_id: str) -> bool:
        logger.info("bulk_notification_cancelled", extra={"detail": {"execution_id": execution_id}})
        return True
