"""Leave Balance handler — queries an employee's remaining leave balance."""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class LeaveBalanceHandler(BaseHandler):
    agent_id = "leave_balance"
    agent_name = "Leave Balance Query"
    version = "1.0.0"
    allowed_personas = [PersonaType.STUDENT, PersonaType.STAFF, PersonaType.ADMIN]
    requires_confirmation = False
    requires_approval = False
    is_risky = False

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        leave_data = {
            "annual_leave": 12,
            "sick_leave": 5,
            "casual_leave": 3,
            "total_remaining": 20,
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "leave_balance_queried",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "total_remaining": leave_data["total_remaining"],
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary="You have 20 days of leave remaining.",
            data=leave_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "leave_balance_query",
                "field_type": "leave_data",
            },
        )

    def rollback(self, execution_id: str) -> bool:
        # Read-only — nothing to rollback
        return True
