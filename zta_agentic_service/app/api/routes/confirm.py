"""
Confirm endpoint — POST /confirm
Handles user confirmation for risky actions via confirmation_token.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import require_tenant_id
from app.core.logging import get_logger
from app.schemas.execution import ConfirmRequest

logger = get_logger(__name__)

router = APIRouter(tags=["confirmation"])


@router.post("/confirm")
async def confirm_execution(
    request: ConfirmRequest,
    tenant_id: str = Depends(require_tenant_id),
) -> dict:
    """
    Confirm a risky action that is in WAITING_CONFIRMATION state.
    The confirmation_token is set when the execution pauses.
    Full execution resumption will be implemented in Phase 4.
    """
    logger.info(
        "confirm_endpoint_called",
        extra={
            "detail": {
                "tenant_id": tenant_id,
                "confirmation_token": str(request.confirmation_token),
            }
        },
    )
    return {
        "confirmation_token": str(request.confirmation_token),
        "status": "confirmation_received",
        "message": "Confirmation processing will be implemented in Phase 4.",
    }
