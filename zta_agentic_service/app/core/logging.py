"""
Structured JSON logging for ZTA Agentic Service.

Every log entry includes: timestamp, level, service, trace_id, tenant_id,
execution_id, event, and detail.  Trace ID is propagated via contextvars.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

# ── Context vars — set once per request, read everywhere ──────────────
trace_id_ctx: ContextVar[str] = ContextVar("trace_id", default="")
tenant_id_ctx: ContextVar[str] = ContextVar("tenant_id", default="")
execution_id_ctx: ContextVar[str] = ContextVar("execution_id", default="")

SERVICE_NAME = "zta_agentic_service"


def new_trace_id() -> str:
    """Generate a fresh trace ID (UUID4 hex)."""
    return uuid.uuid4().hex


# ── JSON Formatter ────────────────────────────────────────────────────
class StructuredJSONFormatter(logging.Formatter):
    """Formats every log record as a single-line JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": SERVICE_NAME,
            "trace_id": trace_id_ctx.get(""),
            "tenant_id": tenant_id_ctx.get(""),
            "execution_id": execution_id_ctx.get(""),
            "event": record.getMessage(),
            "detail": getattr(record, "detail", None),
            "logger": record.name,
        }
        # Attach exception info when present
        if record.exc_info and record.exc_info[1] is not None:
            log_entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_entry, default=str)


# ── Logger factory ────────────────────────────────────────────────────
def get_logger(name: str) -> logging.Logger:
    """
    Return a logger pre-configured with the structured JSON handler.

    Usage:
        from app.core.logging import get_logger
        logger = get_logger(__name__)
        logger.info("something happened", extra={"detail": {"key": "val"}})
    """
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(StructuredJSONFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
    return logger


# ── Convenience helpers ───────────────────────────────────────────────
def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """Emit a structured log event with optional detail payload."""
    logger.log(level, event, extra={"detail": detail})
