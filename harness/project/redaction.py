"""Defense-in-depth redaction for retained output.

File and environment isolation are the secret boundary; this only scrubs common
credential shapes and any exact secret values the caller knows about (for
example the gateway credential and per-session tokens) from stored text.
"""

from __future__ import annotations

import re
from typing import Iterable

# Unambiguous credential shapes. Prose such as "rotate the secret" never matches;
# an assigned value needs a key-like token of 16+ characters.
_SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("provider API key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("Harness gateway token", re.compile(r"\bhgw-[A-Za-z0-9_-]{43}\b")),
    ("AWS access key ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    (
        "GitHub token",
        re.compile(r"\b(?:gh[opsur]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b"),
    ),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{20,}=*")),
    (
        "assigned secret",
        re.compile(
            r"(?i)\b(?:api[_-]?key|access[_-]?token|secret[_-]?key|password)\s*[=:]\s*"
            r"['\"]?[A-Za-z0-9._~+/-]{16,}"
        ),
    ),
)


def credential_shapes(text: str) -> list[str]:
    """The kinds of credential-shaped values found in ``text``, in a stable order.

    Used to refuse task text before it is stored: redaction of retained output is
    defense in depth, while a task is kept verbatim in the run manifest.
    """
    return [kind for kind, pattern in _SHAPES if pattern.search(text)]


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
