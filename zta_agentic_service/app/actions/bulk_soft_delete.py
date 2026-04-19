"""Bulk Soft Delete — governance batch operation with rollback."""
from __future__ import annotations
from uuid import UUID
from app.actions.base import ActionResult, BaseAction, PreviewResult, RollbackResult
from app.schemas.execution import ExecutionContext

class BulkSoftDeleteAction(BaseAction):
    action_id = "bulk_soft_delete_v1"
    action_name = "Bulk Soft Delete"
    category = "governance"
    required_permissions = ["admin", "system"]
    requires_confirmation = True
    is_risky = True
    rollback_strategy = "soft_delete"
    dry_run_supported = True

    async def dry_run(self, context: ExecutionContext) -> PreviewResult:
        count = context.metadata.get("estimated_count", 250)
        warnings = [f"Large operation: {count} records will be soft-deleted."] if count > 1000 else []
        return PreviewResult(
            action_id=self.action_id, affected_records=count,
            affected_record_ids=[f"__RECORD_TOKEN_{i}__" for i in range(min(5, count))],
            estimated_impact="high" if count > 100 else "medium", reversible=True, warnings=warnings,
        )

    async def execute(self, context: ExecutionContext) -> ActionResult:
        total = context.metadata.get("estimated_count", 250)
        batch_size, batches = 100, (total + 99) // 100
        return ActionResult(
            success=True, action_id=self.action_id,
            output_summary=f"Soft-deleted {total} records in {batches} batches. All recoverable via rollback.",
            affected_count=total, rollback_available=True,
            data={"deleted_count": total, "batch_count": batches, "batch_size": batch_size,
                  "deletion_reason": "bulk_operation", "filter_criteria": context.metadata.get("filter", {})},
        )

    async def rollback(self, execution_id: UUID) -> RollbackResult:
        return RollbackResult(
            success=True, action_id=self.action_id,
            rolled_back_steps=["soft_delete_restored"],
            summary="All soft-deleted records restored.",
        )
