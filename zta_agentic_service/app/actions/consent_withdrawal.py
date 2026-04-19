"""Consent Withdrawal — revoke analytics, marketing, data-sharing consent."""
from __future__ import annotations
import uuid
from uuid import UUID
from app.actions.base import ActionResult, BaseAction, PreviewResult, RollbackResult
from app.schemas.execution import ExecutionContext

class ConsentWithdrawalAction(BaseAction):
    action_id = "consent_withdrawal_v1"
    action_name = "Consent Withdrawal"
    category = "compliance"
    required_permissions = ["staff", "admin", "system"]
    requires_confirmation = True
    rollback_strategy = "compensating_tx"
    dry_run_supported = True

    async def dry_run(self, context: ExecutionContext) -> PreviewResult:
        items = 15
        return PreviewResult(
            action_id=self.action_id, affected_records=items,
            affected_record_ids=[f"__CONSENT_TOKEN_{i}__" for i in range(min(5, items))],
            estimated_impact="medium", reversible=False,
            warnings=["Marketing data will be permanently deleted and cannot be restored on rollback."],
        )

    async def execute(self, context: ExecutionContext) -> ActionResult:
        ref = str(uuid.uuid4())[:12]
        return ActionResult(
            success=True, action_id=self.action_id,
            output_summary=f"Consent withdrawn. Analytics revoked. Marketing data deleted. Reference: {ref}.",
            affected_count=15, rollback_available=True,
            data={"reference": ref, "analytics_revoked": True, "marketing_deleted": 8,
                  "data_sharing_terminated": 3, "consent_flags_revoked": 4,
                  "subject_id": "__SUBJECT_TOKEN__"},
        )

    async def rollback(self, execution_id: UUID) -> RollbackResult:
        return RollbackResult(
            success=True, action_id=self.action_id,
            rolled_back_steps=["analytics_flags_restored", "data_sharing_restored"],
            summary="Consent flags restored. WARNING: Deleted marketing data cannot be recovered.",
        )
