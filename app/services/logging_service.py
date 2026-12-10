"""Structured JSON logging compatible with Google Cloud Logging."""

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

EXTRA_FIELDS = ("agent", "action", "item_id", "match_id", "mode", "storage_backend")


class CloudJsonFormatter(logging.Formatter):
    """Format log records as single-line JSON with Cloud Logging severity and agent context."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialize a LogRecord into a structured JSON string."""
        payload: Dict[str, Any] = {
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
        }
        for field in EXTRA_FIELDS:
            val = getattr(record, field, None)
            if val is not None:
                payload[field] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """Configure root logger with CloudJsonFormatter idempotently."""
    root = logging.getLogger()
    root.setLevel(level)
    for handler in root.handlers:
        if isinstance(getattr(handler, "formatter", None), CloudJsonFormatter):
            return
    handler = logging.StreamHandler()
    handler.setFormatter(CloudJsonFormatter())
    root.handlers = [handler]


def log_agent_event(
    logger: logging.Logger,
    agent: str,
    action: str,
    summary: str,
    mode: str = "system",
    item_id: Optional[str] = None,
    match_id: Optional[str] = None,
) -> None:
    """Emit a structured Cloud Logging record for an autonomous agent action."""
    logger.info(
        summary,
        extra={
            "agent": agent,
            "action": action,
            "mode": mode,
            "item_id": item_id,
            "match_id": match_id,
        },
    )
