"""Secret redaction for logs and error messages.

Two layers:
- known secret values (passwords, session tokens) registered at runtime are replaced verbatim;
- common credential shapes (bearer headers, `token=`/`password=` pairs, URL userinfo) are masked by pattern.

`install_log_redaction()` adds a filter to the root handlers so nothing logged by this package *or its
dependencies* (httpx logs request URLs at INFO) can carry a secret.
"""

from __future__ import annotations

import logging
import re
import threading

REDACTED = "[REDACTED]"

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+"), r"\1 " + REDACTED),
    (
        re.compile(
            r"""(?i)(["']?(?:password|token|access_token|refresh_token|code|code_verifier|secret|txn)["']?\s*[:=]\s*)"""
            r"""(["']?)[^"'&\s,}]+"""
        ),
        r"\1\2" + REDACTED,
    ),
    (re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1" + REDACTED + "@"),
    # Tokens this server issues in http mode (see oauth/crypto.py).
    (re.compile(r"\brsm_(?:at|rt|ac)_[A-Za-z0-9_-]+"), REDACTED),
]


class SecretRegistry:
    """Process-wide set of secret strings to scrub. Short values are ignored to avoid mangling text."""

    _MIN_LEN = 6

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secrets: set[str] = set()

    def add(self, value: str | None) -> None:
        if value and len(value) >= self._MIN_LEN:
            with self._lock:
                self._secrets.add(value)

    def discard(self, value: str | None) -> None:
        if value:
            with self._lock:
                self._secrets.discard(value)

    def snapshot(self) -> list[str]:
        with self._lock:
            # longest first so a secret that contains another is replaced whole
            return sorted(self._secrets, key=len, reverse=True)


secrets = SecretRegistry()


def redact(text: str) -> str:
    for value in secrets.snapshot():
        text = text.replace(value, REDACTED)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFilter(logging.Filter):
    """Renders each record's message once, redacts it, and freezes the result."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a bad format string shouldn't drop the record
            message = str(record.msg)
        record.msg = redact(message)
        record.args = None
        if record.exc_info and not record.exc_text:
            formatter = logging.Formatter()
            record.exc_text = redact(formatter.formatException(record.exc_info))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def install_log_redaction(level: str = "INFO") -> None:
    """Configure root logging to stderr with redaction on every handler.

    Logs go to stderr because stdout carries the MCP protocol in stdio mode.
    """
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    for handler in root.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())
    # httpx logs full request URLs at INFO; keep it at WARNING unless debugging.
    if level != "DEBUG":
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
