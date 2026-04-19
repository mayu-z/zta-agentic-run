"""
Security Invariants — NON-NEGOTIABLE zero-trust rules.

Every invariant is a callable check that:
  • Returns True on success
  • Raises a typed InvariantViolation subclass on failure

Each exception carries: invariant_name, tenant_id, execution_id, detail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Exception hierarchy
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class InvariantViolation(Exception):
    """Base class for all invariant violations."""

    invariant_name: str
    tenant_id: str
    execution_id: str = ""
    detail: str = ""

    def __str__(self) -> str:
        return (
            f"[{self.invariant_name}] tenant={self.tenant_id} "
            f"execution={self.execution_id} — {self.detail}"
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "invariant_name": self.invariant_name,
            "tenant_id": self.tenant_id,
            "execution_id": self.execution_id,
            "detail": self.detail,
        }


class LLMRawDataViolation(InvariantViolation):
    """LLM must never receive raw field values or real names."""
    pass


class TenantIsolationViolation(InvariantViolation):
    """Every DB query must include tenant_id filter."""
    pass


class UnauthorizedEndpointViolation(InvariantViolation):
    """External API call not in tenant allowlist."""
    pass


class ConfirmationRequiredViolation(InvariantViolation):
    """Risky action requires explicit user confirmation."""
    pass


class ChainDepthExceededViolation(InvariantViolation):
    """Agent chain depth exceeds MAX_CHAIN_DEPTH."""
    pass


class FailClosedViolation(InvariantViolation):
    """Config missing / stale / invalid — execution must halt."""
    pass


class VersionPinViolation(InvariantViolation):
    """Execution must resolve and pin a config version at start."""
    pass


# ═══════════════════════════════════════════════════════════════════════
# Execution context structure (used by invariant checks)
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class InvariantContext:
    """
    Snapshot of everything an invariant check needs to evaluate.
    Built at the start of each execution and passed through the pipeline.
    """

    tenant_id: str
    execution_id: str = ""
    persona: str = ""
    chain_depth: int = 0
    config_version_id: str = ""
    confirmed: bool = False
    is_risky: bool = False
    requires_confirmation: bool = False
    llm_input: str | None = None
    llm_input_tokenized: bool = True
    target_endpoint: str | None = None
    endpoint_allowlist: list[str] = field(default_factory=list)
    config_loaded: bool = True
    config_valid: bool = True
    config_tenant_scoped: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


# ═══════════════════════════════════════════════════════════════════════
# Individual invariant checks
# ═══════════════════════════════════════════════════════════════════════

def check_llm_no_raw_data(ctx: InvariantContext) -> bool:
    """
    INVARIANT_LLM_NO_RAW_DATA
    LLM must never receive raw field values or real names.
    Input must be tokenized before any LLM call.
    """
    if ctx.llm_input is not None and not ctx.llm_input_tokenized:
        raise LLMRawDataViolation(
            invariant_name="INVARIANT_LLM_NO_RAW_DATA",
            tenant_id=ctx.tenant_id,
            execution_id=ctx.execution_id,
            detail=(
                "LLM input contains raw, un-tokenized data. "
                "All field values and names must be tokenized before sending to LLM."
            ),
        )
    return True


def check_tenant_isolation(ctx: InvariantContext) -> bool:
    """
    INVARIANT_TENANT_ISOLATION
    Every DB query must include tenant_id filter.
    Cross-tenant data access is impossible by design.
    """
    if not ctx.tenant_id or ctx.tenant_id.strip() == "":
        raise TenantIsolationViolation(
            invariant_name="INVARIANT_TENANT_ISOLATION",
            tenant_id=ctx.tenant_id,
            execution_id=ctx.execution_id,
            detail="tenant_id is missing or empty — every operation must be tenant-scoped.",
        )
    return True


def check_submit_api_allowlist(ctx: InvariantContext) -> bool:
    """
    INVARIANT_SUBMIT_API_ALLOWLIST
    Any external API call from a workflow step must be in the
    configured allowlist for that tenant.
    """
    if ctx.target_endpoint is not None:
        if ctx.target_endpoint not in ctx.endpoint_allowlist:
            raise UnauthorizedEndpointViolation(
                invariant_name="INVARIANT_SUBMIT_API_ALLOWLIST",
                tenant_id=ctx.tenant_id,
                execution_id=ctx.execution_id,
                detail=(
                    f"Endpoint '{ctx.target_endpoint}' is not in the tenant's "
                    f"allowlist: {ctx.endpoint_allowlist}"
                ),
            )
    return True


def check_risky_action_confirmation(ctx: InvariantContext) -> bool:
    """
    INVARIANT_RISKY_ACTION_CONFIRMATION
    Actions tagged as risky (bulk_delete, erasure, payment) require
    explicit user confirmation before execution.
    """
    if ctx.is_risky and ctx.requires_confirmation and not ctx.confirmed:
        raise ConfirmationRequiredViolation(
            invariant_name="INVARIANT_RISKY_ACTION_CONFIRMATION",
            tenant_id=ctx.tenant_id,
            execution_id=ctx.execution_id,
            detail=(
                "This action is flagged as risky and requires explicit user "
                "confirmation before it can proceed."
            ),
        )
    return True


def check_chain_depth(ctx: InvariantContext) -> bool:
    """
    INVARIANT_CHAIN_DEPTH
    Agent chain depth must never exceed MAX_CHAIN_DEPTH (default 3).
    """
    settings = get_settings()
    if ctx.chain_depth > settings.MAX_CHAIN_DEPTH:
        raise ChainDepthExceededViolation(
            invariant_name="INVARIANT_CHAIN_DEPTH",
            tenant_id=ctx.tenant_id,
            execution_id=ctx.execution_id,
            detail=(
                f"Chain depth {ctx.chain_depth} exceeds maximum "
                f"allowed depth of {settings.MAX_CHAIN_DEPTH}."
            ),
        )
    return True


def check_fail_closed(ctx: InvariantContext) -> bool:
    """
    INVARIANT_FAIL_CLOSED
    When config is missing, stale, invalid, or outside tenant scope:
    execution must stop, not fall through to a default.
    """
    if not ctx.config_loaded:
        raise FailClosedViolation(
            invariant_name="INVARIANT_FAIL_CLOSED",
            tenant_id=ctx.tenant_id,
            execution_id=ctx.execution_id,
            detail="Configuration could not be loaded — fail closed.",
        )
    if not ctx.config_valid:
        raise FailClosedViolation(
            invariant_name="INVARIANT_FAIL_CLOSED",
            tenant_id=ctx.tenant_id,
            execution_id=ctx.execution_id,
            detail="Configuration is invalid or stale — fail closed.",
        )
    if not ctx.config_tenant_scoped:
        raise FailClosedViolation(
            invariant_name="INVARIANT_FAIL_CLOSED",
            tenant_id=ctx.tenant_id,
            execution_id=ctx.execution_id,
            detail="Configuration is outside tenant scope — fail closed.",
        )
    return True


def check_version_pinning(ctx: InvariantContext) -> bool:
    """
    INVARIANT_VERSION_PINNING
    Every execution must resolve and pin a config version at start.
    Mid-execution config changes must not affect in-flight runs.
    """
    if not ctx.config_version_id or ctx.config_version_id.strip() == "":
        raise VersionPinViolation(
            invariant_name="INVARIANT_VERSION_PINNING",
            tenant_id=ctx.tenant_id,
            execution_id=ctx.execution_id,
            detail=(
                "No config_version_id pinned for this execution. "
                "Every execution must resolve and pin a config version at start."
            ),
        )
    return True


# ═══════════════════════════════════════════════════════════════════════
# Aggregate runner
# ═══════════════════════════════════════════════════════════════════════

# Ordered list — evaluated sequentially, raises on first violation.
_ALL_INVARIANTS = [
    check_tenant_isolation,
    check_fail_closed,
    check_version_pinning,
    check_chain_depth,
    check_risky_action_confirmation,
    check_llm_no_raw_data,
    check_submit_api_allowlist,
]


def check_all_invariants(context: InvariantContext) -> bool:
    """
    Run every applicable invariant against the given execution context.
    Raises on the *first* violation encountered (fail-fast).

    Returns True if all checks pass.
    """
    for check_fn in _ALL_INVARIANTS:
        try:
            check_fn(context)
        except InvariantViolation:
            logger.error(
                "invariant_violation",
                extra={
                    "detail": {
                        "invariant": check_fn.__name__,
                        "tenant_id": context.tenant_id,
                        "execution_id": context.execution_id,
                    }
                },
            )
            raise
    logger.debug(
        "all_invariants_passed",
        extra={
            "detail": {
                "tenant_id": context.tenant_id,
                "execution_id": context.execution_id,
            }
        },
    )
    return True
