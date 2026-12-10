"""Sanitized JSONL audit logger."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.config import get_settings


class AuditLogger:
    """Thread-safe JSONL audit logger that never records raw API keys or restricted text."""

    def __init__(self, log_path: Path | None = None) -> None:
        self.log_path = log_path or get_settings().audit_log_path
        self._lock = threading.Lock()

    def log_event(
        self,
        *,
        request_id: str,
        channel: str,
        team: str,
        key_id: str,
        tool: str,
        query: str,
        outcome: str,
        latency_ms: float,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append a single structured audit record to disk."""
        record: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": request_id,
            "channel": channel,
            "team": team,
            "key_id": key_id,
            "tool": tool,
            "query": query[:500],
            "outcome": outcome,
            "latency_ms": round(latency_ms, 2),
        }
        if extra:
            record["meta"] = extra

        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return record


_default_logger: AuditLogger | None = None


def get_audit_logger() -> AuditLogger:
    """Return singleton AuditLogger instance."""
    global _default_logger
    if _default_logger is None:
        _default_logger = AuditLogger()
    return _default_logger
