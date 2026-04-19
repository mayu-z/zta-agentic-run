"""Erasure Request — right to be forgotten (GDPR Art. 17)."""
from __future__ import annotations
import uuid
from uuid import UUID
from app.actions.base import ActionResult, BaseAction, PreviewResult, RollbackResult
from app.schemas.execution import ExecutionContext

class ErasureRequestAction(BaseAction):
    action_id = "erasure_request_v1"
    action_name = "Erasure Request"
    category = "compliance"
    required_permissions = ["admin", "system"]
    requires_confirmation = True
    requires_approval = True
    is_risky = True
    rollback_strategy = "soft_delete"
    dry_run_supported = True
    ticketing_enabled = True

    async def dry_run(self, context: ExecutionContext) -> PreviewResult:
        deletable = 34
        retained = 8
        return PreviewResult(
            action_id=self.action_id, affected_records=deletable,
            affected_record_ids=[f"__RECORD_TOKEN_{i}__" for i in range(5)],
            estimated_impact="high", reversible=True,
            warnings=[f"{retained} records retained due to legal hold (financial records, 7-year retention)."],
        )

    async def execute(self, context: ExecutionContext) -> ActionResult:
        deletable, retained = 34, 8
        deletion_proof = [f"__HASH_TOKEN_{i}__" for i in range(deletable)]
        ticket_id = f"ERASE-{str(uuid.uuid4())[:8]}"
        return ActionResult(
            success=True, action_id=self.action_id,
            output_summary=f"Deleted {deletable} records. Retained {retained} (legal hold). Proof stored.",
            affected_count=deletable, rollback_available=True, ticket_id=ticket_id,
            data={"deleted_count": deletable, "retained_count": retained,
                  "retained_reason": "legal_hold_financial_7y",
                  "deletion_proof_count": len(deletion_proof), "subject_id": "__SUBJECT_TOKEN__"},
        )

    async def rollback(self, execution_id: UUID) -> RollbackResult:
        return RollbackResult(
            success=True, action_id=self.action_id,
            rolled_back_steps=["soft_delete_restored"],
            summary="Soft-deleted records restored. Legal hold records unchanged.",
        )
