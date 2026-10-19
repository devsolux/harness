"""Authorization input must fail before reads, model calls, or project writes."""

import copy
import os
import tempfile
import unittest
from pathlib import Path

from harness.project.errors import HarnessError
from harness.project.run_config import (
    RunConfig,
    canonical_project,
    native_template,
    read_regular,
    template,
)


class ProjectConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = template()

    def test_explicit_scope_and_bounded_forecast(self):
        config = RunConfig.parse(self.data)
        self.assertEqual(config.to_dict(), self.data)
        self.assertEqual(config.forecast()["minimum_model_sessions"], 7)
        self.assertEqual(config.forecast()["maximum_model_sessions_with_retries"], 16)
        self.assertTrue(config.forecast()["trivial_selection"])
        changed = copy.deepcopy(self.data)
        changed.update(k=2, mode="sequential")
        forecast = RunConfig.parse(changed).forecast()
        self.assertEqual(forecast["minimum_model_sessions"], 15)
        self.assertEqual(forecast["maximum_model_sessions_with_retries"], 34)

    def test_native_forecast_sizing_is_arithmetic_on_the_limits(self):
        forecast = RunConfig.parse(native_template("codex", "model", "/usr/bin/codex")).forecast()
        sizing = forecast["sizing"]
        self.assertEqual(forecast["minimum_native_sessions"], 11)
        self.assertEqual(forecast["maximum_native_sessions"], 20)
        self.assertFalse(sizing["sessions_cover_retries"])
        self.assertEqual(sizing["requests_per_session_at_cap"], 400 // 11)
        self.assertEqual(sizing["wall_seconds_if_minimum_sessions_run_to_timeout"], 11 * 900)
        self.assertFalse(sizing["wall_budget_covers_minimum_sessions"])
        self.assertNotIn("sizing", RunConfig.parse(self.data).forecast())

    def test_unknown_and_missing_fields_fail_closed(self):
        for field, value in (
            ("schema_version", 0),
            ("schema_version", True),
            ("mode", "both"),
            ("target_host", "opencode"),
            ("k", True),
            ("k", 0),
            ("k", 99),
        ):
            with self.subTest(field=field, value=value):
                data = copy.deepcopy(self.data)
                data[field] = value
                with self.assertRaises(HarnessError):
                    RunConfig.parse(data)
        for data in (
            dict(self.data, allow_network=True),
            {k: v for k, v in self.data.items() if k != "budget"},
        ):
            with self.assertRaises(HarnessError):
                RunConfig.parse(data)

    def test_nonfinite_bool_negative_and_unbounded_budget_rejected(self):
        for key, values in {
            "max_wall_seconds": (True, 0, 43_201, "30"),
            "max_model_calls": (False, -1, 100_001),
            "max_estimated_cost_usd": (True, float("nan"), float("inf"), -1),
            "max_concurrency": (True, 0, 5),
        }.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    data = copy.deepcopy(self.data)
                    data["budget"][key] = value
                    with self.assertRaises(HarnessError):
                        RunConfig.parse(data)

    def test_scope_rejects_ambiguous_paths_secrets_and_unsupported_surfaces(self):
        for path in (
            "../outside",
            "/etc/passwd",
            "a//b",
            "./README.md",
            "a/../b",
            "C:/secret",
            "a\\b",
            ".git/config",
            ".env",
            ".env.production",
            ".npmrc",
            ".netrc",
            ".pypirc",
            ".git-credentials",
            ".claude/settings.json",
            ".codex/config.toml",
            "\ud800",
        ):
            with self.subTest(path=repr(path)):
                data = copy.deepcopy(self.data)
                data["input_paths"] = [path]
                with self.assertRaises(HarnessError):
                    RunConfig.parse(data)
        for path in (
            "scripts/run.py",
            ".codex/hooks.json",
            "CLAUDE.md",
            ".agents/skills/x/scripts/a.py",
        ):
            data = copy.deepcopy(self.data)
            data["editable_paths"] = [path]
            with self.assertRaises(HarnessError):
                RunConfig.parse(data)

    def test_commands_must_be_explicit_arrays(self):
        for commands in ([], ["pytest -q"], [[]], [["python3", None]], [["python3", "\0"]]):
            data = copy.deepcopy(self.data)
            data["validation_commands"] = commands
            with self.assertRaises(HarnessError):
                RunConfig.parse(data)

    def test_json_rejects_duplicate_fields_nan_and_deep_nesting(self):
        path = self.root / "config.json"
        for content in (
            '{"schema_version":1,"schema_version":1}',
            '{"x":NaN}',
            "[" * 2000 + "]" * 2000,
        ):
            path.write_text(content)
            with self.assertRaises(HarnessError) as caught:
                RunConfig.load(path)
            self.assertEqual(caught.exception.code, "invalid_request")

    def test_no_symlink_or_hardlink_reads_and_no_directory_reads(self):
        data = self.root / "input"
        data.write_text("allowed")
        symlink = self.root / "alias"
        symlink.symlink_to(data)
        for path in (symlink, self.root):
            with self.assertRaises(HarnessError):
                read_regular(path, limit=100)
        hardlink = self.root / "hardlink"
        os.link(data, hardlink)
        with self.assertRaises(HarnessError):
            read_regular(hardlink, limit=100)

    def test_read_limit_precedes_content_capture(self):
        path = self.root / "oversized"
        path.write_bytes(b"x" * 256)
        with self.assertRaises(HarnessError):
            read_regular(path, limit=128)

    def test_symlinked_project_not_resolved_into_authorization(self):
        project = self.root / "repo"
        project.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(project, target_is_directory=True)
        with self.assertRaises(HarnessError):
            canonical_project(alias)


if __name__ == "__main__":
    unittest.main()


class NativeAuthModeTests(unittest.TestCase):
    """native.auth_mode: a subscription sign-in or a provider API key, never inferred."""

    def test_templates_carry_the_credential_source_for_each_mode(self):
        from harness.project.run_config import RunConfig, native_template

        for host, variable in (("claude", "CLAUDE_CODE_OAUTH_TOKEN"), ("codex", None)):
            config = RunConfig.parse(native_template(host, "m", f"/usr/bin/{host}", "subscription"))
            self.assertEqual(config.native.auth_mode, "subscription")
            self.assertEqual(config.native.credential_env, variable)
            self.assertIsNone(config.native.credential_file)
        config = RunConfig.parse(native_template("codex", "m", "/usr/bin/codex"))
        self.assertEqual((config.native.auth_mode, config.native.credential_env), ("api_key", "OPENAI_API_KEY"))
        self.assertEqual(native_template("claude", "m", "/usr/bin/claude", "api_key")["native"]["credential_env"], "ANTHROPIC_API_KEY")

    def test_subscription_mode_rejects_api_key_variables_and_api_key_mode_requires_one(self):
        from harness.project.errors import HarnessError
        from harness.project.run_config import RunConfig, native_template

        data = native_template("claude", "m", "/usr/bin/claude", "subscription")
        data["native"]["credential_env"] = "ANTHROPIC_API_KEY"
        with self.assertRaises(HarnessError):
            RunConfig.parse(data)
        data = native_template("codex", "m", "/usr/bin/codex", "subscription")
        data["native"]["credential_env"] = "OPENAI_API_KEY"
        with self.assertRaises(HarnessError):
            RunConfig.parse(data)
        data = native_template("codex", "m", "/usr/bin/codex", "api_key")
        data["native"]["credential_env"] = None
        with self.assertRaises(HarnessError):
            RunConfig.parse(data)
        data = native_template("codex", "m", "/usr/bin/codex", "subscription")
        data["native"]["auth_mode"] = "oauth"
        with self.assertRaises(HarnessError):
            RunConfig.parse(data)
        data = native_template("codex", "m", "/usr/bin/codex", "subscription")
        data["native"]["credential_file"] = "relative/auth.json"
        with self.assertRaises(HarnessError):
            RunConfig.parse(data)
        data["native"]["credential_file"] = "/home/me/.codex/auth.json"
        self.assertEqual(RunConfig.parse(data).native.credential_file, "/home/me/.codex/auth.json")

    def test_subscription_mode_does_not_require_prices_or_a_cost_cap(self):
        from harness.project import cli
        from harness.project.run_config import RunConfig, native_template

        config = RunConfig.parse(native_template("codex", "m", "/usr/bin/codex", "subscription"))
        self.assertFalse(any("price" in p or "cost" in p for p in cli._budget_problems(config)))
        config = RunConfig.parse(native_template("codex", "m", "/usr/bin/codex", "api_key"))
        self.assertTrue(any("cost" in p for p in cli._budget_problems(config)))
