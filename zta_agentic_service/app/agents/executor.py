"""
Agent executor — resolves a handler by agent_id and runs it.
"""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.agents.registry_loader import get_handler_registry
from app.core.logging import get_logger
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


async def execute_handler(agent_id: str, context: ExecutionContext) -> HandlerResult:
    """
    Look up the handler for the given agent_id, validate, and execute.

    Args:
        agent_id: Registered agent identifier.
        context: Fully populated ExecutionContext.

    Returns:
        HandlerResult from the handler's execute() method.

    Raises:
        ValueError: If agent_id is not found in the registry.
    """
    registry = get_handler_registry()
    handler_cls = registry.get(agent_id)
    if handler_cls is None:
        raise ValueError(f"No handler registered for agent_id='{agent_id}'")

    handler: BaseHandler = handler_cls()
    handler.validate(context)

    logger.info(
        "handler_executing",
        extra={
            "detail": {
                "agent_id": agent_id,
                "execution_id": str(context.execution_id),
                "tenant_id": str(context.tenant_id),
            }
        },
    )

    result = await handler.execute(context)

    # Attach audit payload
    result.audit_payload = handler.get_audit_payload(context, result)

    logger.info(
        "handler_completed",
        extra={
            "detail": {
                "agent_id": agent_id,
                "execution_id": str(context.execution_id),
                "success": result.success,
            }
        },
    )
    return result
