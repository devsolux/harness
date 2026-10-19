"""Stable CLI errors; untrusted input must not become a traceback or a policy decision."""

from __future__ import annotations

EXIT_CODES = {
    "invalid_request": 2,
    "unsupported_environment": 3,
    "budget_exhausted": 4,
    "sandbox_unavailable": 5,
    "candidate_rejected": 6,
    "stale_state": 7,
    "user_declined": 8,
    "execution_failed": 9,
    "integrity_error": 10,
    "conflict": 11,
    "internal_error": 12,
    "cancelled": 130,
}


class HarnessError(RuntimeError):
    """A deterministic, public failure with a stable code and bounded details."""

    def __init__(self, message: str, code: str = "invalid_request", details: dict | None = None):
        if code not in EXIT_CODES:
            raise ValueError(f"Unknown Harness error code: {code}")
        super().__init__(message)
        self.code = code
        self.details = details or {}

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.code]

    def to_dict(self) -> dict:
        return {"code": self.code, "message": str(self), "details": self.details}
