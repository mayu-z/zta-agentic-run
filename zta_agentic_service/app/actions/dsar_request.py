"""DSAR (Data Subject Access Request) — GDPR compliance action."""
from __future__ import annotations
import uuid
from datetime import datetime, timedelta, timezone
from uuid import UUID
from app.actions.base import ActionResult, BaseAction, PreviewResult, RollbackResult
from app.schemas.execution import ExecutionContext

class DSARRequestAction(BaseAction):
    action_id = "dsar_request_v1"
    action_name = "DSAR Request"
    category = "compliance"
    required_permissions = ["staff", "admin", "system"]
    requires_approval = True
    requires_confirmation = False
    is_risky = False
    rollback_strategy = "compensating_tx"
    dry_run_supported = True
    ticketing_enabled = True
    approval_sla_hours = 72

    async def dry_run(self, context: ExecutionContext) -> PreviewResult:
        subject_id = context.metadata.get("subject_id", "__SUBJECT_TOKEN__")
        systems = ["hr_system", "payroll_system", "crm_system", "email_archive"]
        record_count = 47
        return PreviewResult(
            action_id=self.action_id, affected_records=record_count,
            affected_record_ids=[f"__RECORD_TOKEN_{i}__" for i in range(min(5, record_count))],
            estimated_impact="medium", reversible=True,
            warnings=[f"Data spans {len(systems)} systems. Export may take up to 24 hours."],
        )

    async def execute(self, context: ExecutionContext) -> ActionResult:
        dsar_id = str(uuid.uuid4())[:12]
        deadline = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d")
        ticket_id = f"DSAR-{dsar_id}"
        return ActionResult(
            success=True, action_id=self.action_id,
            output_summary=f"DSAR initiated. Reference: {dsar_id}. Deadline: {deadline}.",
            affected_count=47, rollback_available=True, ticket_id=ticket_id,
            data={"dsar_id": dsar_id, "deadline": deadline, "systems_queried": 4,
                  "subject_id": "__SUBJECT_TOKEN__", "status": "initiated"},
        )

    async def rollback(self, execution_id: UUID) -> RollbackResult:
        return RollbackResult(
            success=True, action_id=self.action_id,
            rolled_back_steps=["dsar_record_created", "tags_applied", "ticket_created"],
            summary="DSAR withdrawn. Tags removed. Ticket updated to 'withdrawn'.",
        )
