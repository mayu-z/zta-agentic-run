"""Payroll Query handler — queries payroll data with redacted sensitive fields."""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class PayrollQueryHandler(BaseHandler):
    agent_id = "payroll_query"
    agent_name = "Payroll Query"
    version = "1.0.0"
    allowed_personas = [PersonaType.ADMIN, PersonaType.SYSTEM]
    requires_confirmation = False
    requires_approval = False
    is_risky = False

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        # ALL salary data is maximally sensitive — tokenize everything
        payroll_data = {
            "employee_id": "__EMPLOYEE_TOKEN__",
            "basic_salary": "__SALARY_TOKEN__",
            "ctc": "__CTC_TOKEN__",
            "deductions": "__DEDUCTIONS_TOKEN__",
            "net_pay": "__NETPAY_TOKEN__",
            "pay_period": "April 2026",
            "status": "retrieved",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "payroll_queried",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "field_type": "salary",
                    "persona": context.persona.value,
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary="Payroll query completed. Details in secure payload.",
            data=payroll_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "payroll_query",
                "field_type": "salary",
                "persona": context.persona.value,
            },
        )

    def rollback(self, execution_id: str) -> bool:
        # Read-only
        return True
