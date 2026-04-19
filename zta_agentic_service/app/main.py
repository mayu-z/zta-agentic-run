"""
FastAPI application entry point for ZTA Agentic Service.

Startup/shutdown lifecycle, middleware, exception handlers, and router registration.
"""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.invariants import InvariantViolation
from app.core.logging import (
    execution_id_ctx,
    get_logger,
    new_trace_id,
    tenant_id_ctx,
    trace_id_ctx,
)
from app.db.init_db import init_db
from app.db.session import dispose_engine
from app.plugins.registry import teardown_all_plugins
from app.services.cache import close_redis, get_redis

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Lifespan — startup / shutdown
# ═══════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: startup and shutdown hooks."""
    # ── Startup ───────────────────────────────────────────────────────
    logger.info("startup_begin")
    try:
        await init_db()
        logger.info("startup_db_initialized")
    except Exception as exc:
        logger.error("startup_db_failed", extra={"detail": {"error": str(exc)}})

    try:
        await get_redis()
        logger.info("startup_redis_connected")
    except Exception as exc:
        logger.error("startup_redis_failed", extra={"detail": {"error": str(exc)}})

    logger.info("startup_complete")

    yield

    # ── Shutdown ──────────────────────────────────────────────────────
    logger.info("shutdown_begin")
    await close_redis()
    await dispose_engine()
    await teardown_all_plugins()
    logger.info("shutdown_complete")


# ═══════════════════════════════════════════════════════════════════════
# App creation
# ═══════════════════════════════════════════════════════════════════════

app = FastAPI(
    title="ZTA Agentic Service",
    description="Multi-tenant, config-driven zero-trust workflow execution microservice.",
    version="1.0.0",
    lifespan=lifespan,
)

# ── CORS ──────────────────────────────────────────────────────────────
settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ═══════════════════════════════════════════════════════════════════════
# Request middleware — trace_id injection + request/response logging
# ═══════════════════════════════════════════════════════════════════════

@app.middleware("http")
async def trace_and_logging_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    """Inject trace_id, log request entry + response exit with timing."""
    # Generate and set trace_id
    tid = new_trace_id()
    trace_id_ctx.set(tid)

    # Extract tenant_id from header if present
    raw_tenant = request.headers.get("X-Tenant-ID", "")
    tenant_id_ctx.set(raw_tenant)

    # Reset execution_id for this request
    execution_id_ctx.set("")

    logger.info(
        "request_received",
        extra={
            "detail": {
                "method": request.method,
                "path": str(request.url.path),
                "tenant_id": raw_tenant,
                "trace_id": tid,
            }
        },
    )

    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - start) * 1000, 2)

    logger.info(
        "response_sent",
        extra={
            "detail": {
                "status_code": response.status_code,
                "duration_ms": duration_ms,
                "trace_id": tid,
            }
        },
    )

    # Attach trace_id to response headers for client correlation
    response.headers["X-Trace-ID"] = tid
    return response


# ═══════════════════════════════════════════════════════════════════════
# Global exception handlers
# ═══════════════════════════════════════════════════════════════════════

@app.exception_handler(InvariantViolation)
async def invariant_violation_handler(request: Request, exc: InvariantViolation) -> JSONResponse:
    """Invariant violations → 403 with structured error body."""
    logger.error(
        "invariant_violation_caught",
        extra={"detail": exc.to_dict()},
    )
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={
            "error": "invariant_violation",
            "invariant_name": exc.invariant_name,
            "tenant_id": exc.tenant_id,
            "execution_id": exc.execution_id,
            "detail": exc.detail,
            "trace_id": trace_id_ctx.get(""),
        },
    )


@app.exception_handler(ValidationError)
async def validation_error_handler(request: Request, exc: ValidationError) -> JSONResponse:
    """Pydantic validation errors → 422."""
    logger.warning(
        "validation_error",
        extra={"detail": {"errors": exc.errors()}},
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": "validation_error",
            "detail": exc.errors(),
            "trace_id": trace_id_ctx.get(""),
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all → 500 with trace_id for post-mortem debugging."""
    logger.error(
        "unhandled_exception",
        extra={"detail": {"error": str(exc), "type": type(exc).__name__}},
        exc_info=True,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": "internal_server_error",
            "detail": "An unexpected error occurred.",
            "trace_id": trace_id_ctx.get(""),
        },
    )


# ═══════════════════════════════════════════════════════════════════════
# Router registration
# ═══════════════════════════════════════════════════════════════════════

from app.api.routes.admin import router as admin_router
from app.api.routes.confirm import router as confirm_router
from app.api.routes.execute import router as execute_router
from app.api.routes.health import router as health_router
from app.api.routes.system import router as system_router
from app.api.routes.actions import router as actions_router

app.include_router(health_router)
app.include_router(execute_router)
app.include_router(confirm_router)
app.include_router(admin_router)
app.include_router(system_router)
app.include_router(actions_router)


# ═══════════════════════════════════════════════════════════════════════
# Phase 7 — Frontend static file serving
# ═══════════════════════════════════════════════════════════════════════

import os
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

_web_dir = os.path.join(os.path.dirname(__file__), "web")
if os.path.isdir(_web_dir):
    app.mount("/web", StaticFiles(directory=_web_dir, html=True), name="web")

    @app.get("/")
    async def root() -> FileResponse:
        """Redirect root to frontend dashboard."""
        return FileResponse(os.path.join(_web_dir, "index.html"))

