"""
Health endpoint — GET /health
"""

from __future__ import annotations

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.core.logging import get_logger
from app.db.init_db import check_db_connection
from app.services.cache import check_redis_connection

logger = get_logger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check() -> JSONResponse:
    """
    Returns the health status of all critical dependencies.
    200 if all healthy, 503 if any component is down.
    """
    db_ok = await check_db_connection()
    redis_ok = await check_redis_connection()

    all_healthy = db_ok and redis_ok
    payload = {
        "status": "ok" if all_healthy else "degraded",
        "db": "connected" if db_ok else "error",
        "redis": "connected" if redis_ok else "error",
        "version": "1.0.0",
    }

    status_code = status.HTTP_200_OK if all_healthy else status.HTTP_503_SERVICE_UNAVAILABLE

    logger.info(
        "health_check",
        extra={"detail": payload},
    )
    return JSONResponse(content=payload, status_code=status_code)
