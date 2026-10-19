"""Defense-in-depth redaction for retained output.

File and environment isolation are the secret boundary; this only scrubs common
credential shapes and any exact secret values the caller knows about (for
example the gateway credential and per-session tokens) from stored text.
"""

from __future__ import annotations

import re
from typing import Iterable


def redact(text: str, secrets: Iterable[str] = (), *, patterns: bool = True) -> str:
    """Scrub ``secrets`` exactly; with ``patterns`` also common credential shapes.

    Use ``patterns=False`` on structured data (JSON lines) so the shape regexes
    cannot consume quotes and corrupt it; scrub parsed string values instead.
    """
    for secret in secrets:
        if isinstance(secret, str) and len(secret) >= 8:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"\bhgw-[A-Za-z0-9_-]{43}\b", "[REDACTED]", text)
    if not patterns:
        return text
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[REDACTED]", text)
    text = re.sub(
        r"(?i)((?:api[_-]?key|access[_-]?token|secret|password)\s*[=:]\s*)[^\s,;]+",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}\b", "[REDACTED]", text)
    text = re.sub(r"\bhgw-[A-Za-z0-9_-]{43}\b", "[REDACTED]", text)
    return re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
