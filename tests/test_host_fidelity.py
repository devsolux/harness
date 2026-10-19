"""Real Claude Code / Codex CLI fidelity with the production argv, env and gateway.

Skipped (not passed) when a host binary is absent or HARNESS_SKIP_HOST_FIDELITY=1.
The probes contact only a loopback fake provider; nothing is billed. They run the
CLI outside Bubblewrap, so they do not establish sandbox acceptance.
"""

from __future__ import annotations

import os
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support import host_fidelity  # noqa: E402

SKIP = os.environ.get("HARNESS_SKIP_HOST_FIDELITY") == "1"
REPOSITORY = Path(__file__).resolve().parents[1]


class HostFidelityTests(unittest.TestCase):
    def check(self, host: str, auth_mode: str = "api_key") -> None:
        if SKIP or shutil.which(host) is None:
            self.skipTest(f"{host} is not installed or host fidelity probes are disabled")
        result = host_fidelity.probe(host, auth_mode=auth_mode)
        for name, passed in result["checks"].items():
            with self.subTest(check=name):
                self.assertTrue(passed, result)

    def test_claude_code_loads_candidate_instructions_and_uses_the_gateway(self):
        self.check("claude")

    def test_codex_cli_loads_candidate_instructions_and_uses_the_gateway(self):
        self.check("codex")

    def test_claude_code_subscription_sign_in_through_the_gateway(self):
        self.check("claude", auth_mode="subscription")

    def test_codex_cli_chatgpt_sign_in_through_the_gateway(self):
        self.check("codex", auth_mode="subscription")

    def plugin(self, host: str) -> dict:
        if SKIP or shutil.which(host) is None:
            self.skipTest(f"{host} is not installed or host fidelity probes are disabled")
        return host_fidelity.plugin_probe(host, REPOSITORY)

    def test_claude_code_loads_the_shared_skills_from_an_installed_or_inline_plugin(self):
        result = self.plugin("claude")
        self.assertEqual((result["marketplace_add_exit"], result["install_exit"]), (0, 0), result)
        self.assertTrue(result["skills_loaded_when_installed"], result)
        inline = result["session_plugin_dir_detached_copy"]
        self.assertEqual(
            inline["host_reported_skills"], ["harness:refine", "harness:review", "harness:setup"]
        )

    def test_codex_cli_loads_the_shared_skills_from_its_installed_cache(self):
        result = self.plugin("codex")
        self.assertEqual((result["marketplace_add_exit"], result["install_exit"]), (0, 0), result)
        self.assertTrue(result["skills_loaded_when_installed"], result)
        self.assertTrue(result["skills_loaded_after_source_removal"], result)


if __name__ == "__main__":
    unittest.main()
