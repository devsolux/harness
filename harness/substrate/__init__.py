"""The two solver substrates behind one interface (substrate/base.py).

`OpencodeSubstrate` carries OPENCODE_SURFACE and three install modes; `CodexSubstrate`
carries CODEX_SURFACE and one. Benchmark adapters supply the launcher body.
"""

from .base import Install, Launcher, RunRequest, Substrate
from .codex import CODEX_SURFACE, CodexSubstrate
from .opencode import OPENCODE_SURFACE, OpencodeSubstrate

__all__ = [
    "Install",
    "Launcher",
    "RunRequest",
    "Substrate",
    "OpencodeSubstrate",
    "OPENCODE_SURFACE",
    "CodexSubstrate",
    "CODEX_SURFACE",
]
