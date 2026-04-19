"""Leave Approval handler — processes leave request workflow."""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class LeaveApprovalHandler(BaseHandler):
    agent_id = "leave_approval"
    agent_name = "Leave Approval"
    version = "1.0.0"
    allowed_personas = [PersonaType.STAFF, PersonaType.ADMIN]
    requires_confirmation = False
    requires_approval = True
    is_risky = False

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        leave_request = {
            "leave_type": "annual",
            "start_date": "2026-05-01",
            "end_date": "2026-05-03",
            "days_requested": 3,
            "reason": context.query,
            "status": "pending_approval",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "leave_request_submitted",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "days_requested": leave_request["days_requested"],
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary="Leave request submitted for 3 days. Awaiting manager approval.",
            data=leave_request,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "leave_request_submitted",
                "days": leave_request["days_requested"],
            },
        )

    def rollback(self, execution_id: str) -> bool:
        logger.info("leave_request_cancelled", extra={"detail": {"execution_id": execution_id}})
        return True
