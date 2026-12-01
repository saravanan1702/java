"""Logging setup: structured-ish console output, secret redaction, and an in-memory ring
buffer that backs the System Logs page."""

from __future__ import annotations

import logging
import re
import threading
from collections import deque
from datetime import UTC, datetime
from typing import Any

# Defence in depth: nothing is *meant* to log secrets, but if something does by accident
# these patterns mask the value before it reaches the console or the ring buffer.
_REDACT_PATTERNS = [
    # key=value / "key": "value" / Authorization: Bearer <value>. The optional auth scheme is
    # captured separately so that the *token* (not the word "Bearer") is what gets masked.
    re.compile(
        r"(?i)\b(api[_-]?key|secret|password|token|authorization)\b"
        r"(['\"]?\s*[:=]\s*['\"]?)((?:bearer|basic)\s+)?([^\s'\",}]+)"
    ),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"),
    re.compile(r"\bbot\d{6,}:[A-Za-z0-9_\-]{20,}"),  # Telegram bot tokens inside URLs
]


def redact_text(text: str) -> str:
    text = _REDACT_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3) or ''}[REDACTED]", text)
    text = _REDACT_PATTERNS[1].sub(lambda m: f"{m.group(1)}[REDACTED]", text)
    return _REDACT_PATTERNS[2].sub("bot[REDACTED]", text)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = redact_text(message)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


class RingBufferHandler(logging.Handler):
    def __init__(self, capacity: int = 1000) -> None:
        super().__init__(level=logging.INFO)
        self._records: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._counter = 0
        self._guard = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = redact_text(record.getMessage())
            if record.exc_info and record.exc_info[0] is not None:
                message += f"  [{record.exc_info[0].__name__}: {redact_text(str(record.exc_info[1]))[:300]}]"
            with self._guard:
                self._counter += 1
                self._records.append(
                    {
                        "id": self._counter,
                        "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
                        "level": record.levelname,
                        "logger": record.name,
                        "message": message[:2000],
                    }
                )
        except Exception:  # pragma: no cover - logging must never raise
            self.handleError(record)

    def snapshot(self, *, min_level: str = "INFO", limit: int = 200) -> list[dict[str, Any]]:
        threshold = logging.getLevelName(min_level.upper())
        threshold = threshold if isinstance(threshold, int) else logging.INFO
        with self._guard:
            items = [r for r in self._records if logging.getLevelName(r["level"]) >= threshold]
        return items[-limit:][::-1]  # newest first


ring_buffer = RingBufferHandler()
_configured = False


def configure_logging(level: str = "INFO") -> None:
    global _configured
    root = logging.getLogger()
    root.setLevel(level.upper())
    if _configured:
        return
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    for handler in (console, ring_buffer):
        handler.addFilter(RedactingFilter())
        root.addHandler(handler)
    # Library loggers that can echo request details at DEBUG.
    for noisy in ("httpx", "httpcore", "urllib3", "websockets"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True
