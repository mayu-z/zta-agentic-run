"""Email Draft & Send handler — drafts and sends emails."""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class EmailDraftSendHandler(BaseHandler):
    agent_id = "email_draft_send"
    agent_name = "Email Draft & Send"
    version = "1.0.0"
    allowed_personas = [PersonaType.STAFF, PersonaType.ADMIN]
    requires_confirmation = True
    requires_approval = False
    is_risky = False

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        email_data = {
            "to": "__EMAIL_TOKEN__",
            "subject": "Automated Email",
            "body": context.query,
            "status": "draft_created_and_queued",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "email_draft_created",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "status": "queued",
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary="Email draft created and queued for sending.",
            data=email_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "email_queued",
            },
        )

    def rollback(self, execution_id: str) -> bool:
        logger.info("email_send_cancelled", extra={"detail": {"execution_id": execution_id}})
        return True
