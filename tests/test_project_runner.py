"""Security regressions for supervision, launch profiles and fail-closed isolation."""

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.project import runner
from harness.project.errors import HarnessError
from harness.project.runner import (
    CommandResult,
    RunnerPolicy,
    SandboxStatus,
    build_claude_argv,
    build_codex_argv,
    host_info,
    probe_sandbox,
    require_model_execution,
    run_isolated,
)

# A system "true" that exists on every POSIX baseline (/bin may be merged into /usr).
TRUE = shutil.which("true", path="/usr/bin:/bin") or "/bin/true"


class PolicyAndLaunchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="harness-runner-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "input.txt").write_text("approved input", encoding="utf-8")

    def test_invalid_budgets_and_host_mounts_are_rejected(self):
        cases = [
            {"max_wall_seconds": float("nan")},
            {"max_wall_seconds": float("inf")},
            {"max_wall_seconds": True},
            {"max_wall_seconds": 0},
            {"max_output_bytes": 2 * 1024 * 1024 + 1},
            {"max_processes": True},
            {"max_memory_mb": 0},
            {"max_file_bytes": 0},
            {"read_only_paths": ("/",)},
            {"read_only_paths": (str(self.root),)},
            {"read_only_paths": ("/usr/bin/../../",)},
            {"read_only_paths": ["/usr/bin"]},
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments), self.assertRaises(HarnessError):
                RunnerPolicy(**arguments)

    def test_unavailable_sandbox_never_invokes_the_acceptance_command(self):
        with (
            patch.object(
                runner, "probe_sandbox", return_value=SandboxStatus(False, "no namespaces")
            ),
            patch.object(runner, "_run_bounded") as launched,
        ):
            with self.assertRaises(HarnessError) as failure:
                run_isolated([TRUE], self.root, RunnerPolicy())
        self.assertEqual(failure.exception.code, "sandbox_unavailable")
        launched.assert_not_called()

    def test_root_owned_toolchain_is_rejected_through_replaceable_ancestors(self):
        runtime = Path("/opt/toolchains/runtime")
        ancestor = runtime.parent
        for mode, uid in ((0o777, 0), (0o755, 1000)):

            def fake_stat(path, **kwargs):
                permissions = mode if path == ancestor else 0o755
                owner = uid if path == ancestor else 0
                return os.stat_result((stat.S_IFDIR | permissions, 0, 0, 1, owner, 0, 0, 0, 0, 0))

            with (
                self.subTest(mode=oct(mode), owner=uid),
                patch.object(Path, "resolve", return_value=runtime),
                patch.object(Path, "stat", autospec=True, side_effect=fake_stat),
            ):
                with self.assertRaises(HarnessError):
                    RunnerPolicy(read_only_paths=(str(runtime),))

    def test_preflight_consumes_the_same_wall_budget_as_the_command(self):
        with (
            patch.object(runner.time, "monotonic", side_effect=[100, 100.2, 100.4, 100.5, 100.8]),
            patch.object(runner, "_system_executable", side_effect=lambda name: "/usr/bin/" + name),
            patch.object(
                runner, "probe_sandbox", return_value=SandboxStatus(True, "passed")
            ) as probe,
            patch.object(
                runner, "_run_bounded", return_value=CommandResult(0, "ok", "", 0.1)
            ) as run,
        ):
            result = run_isolated([TRUE], self.root, RunnerPolicy(max_wall_seconds=1))
        self.assertAlmostEqual(probe.call_args.kwargs["timeout"], 0.8)
        self.assertAlmostEqual(run.call_args.kwargs["timeout"], 0.5)
        self.assertAlmostEqual(result.wall_seconds, 0.8)

    def test_expired_preflight_budget_never_starts_acceptance(self):
        with (
            patch.object(runner.time, "monotonic", side_effect=[0, 0.01, 0.2]),
            patch.object(runner, "probe_sandbox", return_value=SandboxStatus(True, "passed")),
            patch.object(runner, "_run_bounded") as run,
        ):
            with self.assertRaises(HarnessError) as failure:
                run_isolated([TRUE], self.root, RunnerPolicy(max_wall_seconds=0.1))
        self.assertEqual(failure.exception.code, "budget_exhausted")
        run.assert_not_called()

    def test_filesystem_links_and_special_files_are_rejected(self):
        attacks = ("symlink", "hardlink", "fifo", "directory_symlink")
        for kind in attacks:
            with self.subTest(kind=kind):
                attack = self.root / "escape"
                if kind == "symlink":
                    attack.symlink_to("/etc/passwd")
                elif kind == "hardlink":
                    os.link(self.root / "input.txt", attack)
                elif kind == "fifo":
                    os.mkfifo(attack)
                else:
                    attack.symlink_to(self.root.parent, target_is_directory=True)
                try:
                    with (
                        self.assertRaises(HarnessError),
                        patch.object(runner, "_run_bounded") as run,
                    ):
                        run_isolated([TRUE], self.root, RunnerPolicy())
                    run.assert_not_called()
                finally:
                    attack.unlink()

    def test_writable_scope_rejects_traversal_directories_and_missing_files(self):
        for value in ("../escape", "/etc/passwd", "input.txt/../escape", "a\\b", ".", "missing"):
            with self.subTest(value=value), self.assertRaises(HarnessError):
                runner._writable_files(self.root, (value,))
        with self.assertRaises(HarnessError):
            runner._writable_files(self.root, ("input.txt", "input.txt"))

    def test_sandbox_command_mounts_only_approved_file_for_writes(self):
        policy = RunnerPolicy()
        writable = runner._writable_files(self.root, ("input.txt",))
        command = runner._sandbox_argv(
            [TRUE],
            self.root,
            policy,
            bwrap="/usr/bin/bwrap",
            prlimit="/usr/bin/prlimit",
            writable=writable,
        )
        self.assertIn("--unshare-all", command)
        self.assertIn("--disable-userns", command)
        self.assertIn("--clearenv", command)
        self.assertIn("--die-with-parent", command)
        self.assertNotIn("--share-net", command)
        self.assertIn("--nproc=128", command)
        self.assertIn("--as=536870912", command)
        self.assertIn("--fsize=16777216", command)
        bind_at = command.index("--bind")
        self.assertEqual(
            command[bind_at + 1 : bind_at + 3],
            [str(self.root / "input.txt"), "/workspace/input.txt"],
        )
        self.assertEqual(command.count("--bind"), 1)
        triples = [command[i : i + 3] for i, item in enumerate(command) if item == "--ro-bind"]
        self.assertNotIn(["--ro-bind", "/", "/"], triples)
        self.assertIn(["--ro-bind", str(self.root), "/workspace"], triples)

    def test_command_resolution_does_not_search_the_current_directory(self):
        executable = self.root / "arbitrary-acceptance-tool"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o700)
        with patch.dict(os.environ, {"PATH": str(self.root)}):
            with self.assertRaises(HarnessError):
                runner._mounted_command([executable.name], self.root, RunnerPolicy())
        self.assertEqual(
            runner._mounted_command(
                ["./" + executable.name, "literal; value"], self.root, RunnerPolicy()
            ),
            ["/workspace/arbitrary-acceptance-tool", "literal; value"],
        )

    def test_check_preflight_mirrors_sandbox_resolution_without_executing(self):
        preflight = runner.check_command_preflight
        self.assertIsNone(preflight([Path(TRUE).name, "--version"], {}))
        self.assertIsNone(preflight([TRUE], None))
        self.assertIn("/usr/bin:/bin", preflight(["no-such-acceptance-tool-xyz"], {}) or "")
        self.assertIn("not an approved input", preflight(["./scripts/check.sh"], {}) or "")
        self.assertIn(
            "executable bit", preflight(["./scripts/check.sh"], {"scripts/check.sh": 0o644}) or ""
        )
        self.assertIsNone(preflight(["/workspace/scripts/check.sh"], {"scripts/check.sh": 0o755}))
        self.assertIsNone(preflight(["scripts/check.sh"], None))
        self.assertIn("traverses", preflight(["./../outside.sh"], {}) or "")
        self.assertIn("traverses", preflight(["/usr/bin/../../tmp/tool"], {}) or "")
        self.assertIn("does not exist", preflight(["/usr/local/bin/no-such-tool-xyz"], {}) or "")
        with patch.object(runner, "_RUNTIME_PATHS", ("/usr/lib",)):
            self.assertIn(
                "outside the directories the sandbox mounts", preflight([TRUE], {}) or ""
            )
        self.assertIsNotNone(preflight([], {}))
        limits = runner.check_limits(RunnerPolicy(max_output_bytes=4096))
        self.assertEqual(limits["max_output_bytes"], 4096)
        self.assertEqual(limits["processes_per_real_user"], 128)
        self.assertEqual(limits["address_space_bytes_per_process"], 512 * 1024 * 1024)
        self.assertEqual(limits["tmpfs_bytes_each"], 16 * 1024 * 1024)
        self.assertEqual(limits["network"], "none")
        self.assertIn("/usr/bin", limits["mounted_system_directories"])

    @unittest.skipUnless(Path("/usr/bin/python3").is_file(), "system python3 under /usr/bin")
    def test_trusted_executable_must_be_visible_inside_the_sandbox(self):
        trusted = runner.trusted_native_executable("/usr/bin/python3")
        self.assertTrue(runner.sandbox_visible(trusted))
        with patch.object(runner, "_RUNTIME_PATHS", ("/usr/lib",)):
            with self.assertRaises(HarnessError) as refused:
                runner.trusted_native_executable("/usr/bin/python3")
        self.assertEqual(refused.exception.code, "unsupported_environment")
        self.assertIn("does not mount", str(refused.exception))
        self.assertFalse(runner.sandbox_visible(Path("/usr/local/bin/codex")))
        self.assertTrue(runner.sandbox_visible(Path("/opt/codex/bin/codex")))

    def test_native_launches_keep_restricted_host_configuration(self):
        codex = build_codex_argv("explicit-model")
        claude = build_claude_argv("explicit-model", max_turns=4)
        for command in (codex, claude):
            self.assertFalse(
                any("dangerously" in item or "bypassPermissions" in item for item in command)
            )
            self.assertIn("explicit-model", command)
        self.assertEqual(codex[codex.index("--sandbox") + 1], "workspace-write")
        self.assertIn("--ignore-user-config", codex)
        self.assertIn('approval_policy="never"', codex)
        self.assertEqual(codex[-1], "-")
        self.assertNotIn("--bare", claude)
        self.assertNotIn("Bash", claude[claude.index("--tools") + 1].split(","))
        self.assertIn("--strict-mcp-config", claude)
        # Default setting sources load the candidate CLAUDE.md and .claude/skills; an
        # explicit empty source list loads neither (Claude Code 2.1.282, test_host_fidelity).
        self.assertNotIn("--setting-sources", claude)
        self.assertIn("Skill", claude[claude.index("--tools") + 1].split(","))
        self.assertEqual(claude[claude.index("--permission-mode") + 1], "dontAsk")
        proposer = build_claude_argv("explicit-model", max_turns=4, profile="proposer")
        self.assertNotIn("--setting-sources", proposer)
        self.assertNotIn("Skill", proposer[proposer.index("--tools") + 1].split(","))
        self.assertNotIn("Bash", proposer[proposer.index("--tools") + 1].split(","))
        self.assertIn("--ignore-rules", codex)
        gateway = build_codex_argv("explicit-model", gateway_base_url="http://127.0.0.1:47110/v1")
        self.assertIn('model_provider="harness_gateway"', gateway)
        self.assertFalse(any("dangerously" in item for item in gateway))
        for url in ("https://api.openai.com/v1", "http://10.0.0.1:47110/v1", "http://127.0.0.1"):
            with self.subTest(url=url), self.assertRaises(HarnessError):
                build_codex_argv("explicit-model", gateway_base_url=url)
        for model in ("", "--other-option", "model\nprovider", "model\x00"):
            with self.subTest(model=model), self.assertRaises(HarnessError):
                build_codex_argv(model)

    def test_model_transport_and_spend_gate_has_no_configuration_bypass(self):
        with (
            patch.object(runner, "probe_sandbox", return_value=SandboxStatus(True, "passed")),
            patch.object(runner.shutil, "which", return_value="/usr/bin/codex"),
            patch.dict(
                os.environ, {"HARNESS_ALLOW_UNSAFE": "1", "OPENAI_API_KEY": "fake-test-only"}
            ),
        ):
            for host in ("codex", "claude"):
                with self.subTest(host=host), self.assertRaises(HarnessError) as failure:
                    require_model_execution(host)
                self.assertEqual(failure.exception.code, "unsupported_environment")
                self.assertIn("hard spending", str(failure.exception))
                self.assertIn("credential-safe", str(failure.exception))

    def test_doctor_does_not_launch_a_cli_without_confinement(self):
        with (
            patch.object(runner.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(runner, "probe_sandbox", return_value=SandboxStatus(False, "disabled")),
            patch.object(runner, "_run_bounded") as launch,
        ):
            report = host_info("claude")
        self.assertTrue(report["installed"])
        self.assertFalse(report["capabilities_verified"])
        self.assertFalse(report["model_execution_available"])
        launch.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux resource semantics")
    def test_root_is_rejected_before_execution(self):
        with (
            patch.object(runner.os, "getuid", return_value=0),
            patch.object(runner, "_system_executable", side_effect=lambda name: "/usr/bin/" + name),
            patch.object(runner, "_run_bounded") as launch,
        ):
            status = probe_sandbox()
        self.assertFalse(status.available)
        self.assertIn("RLIMIT_NPROC", status.reason)
        launch.assert_not_called()


@unittest.skipUnless(os.name == "posix", "POSIX process-group supervision")
class ProcessSupervisionTests(unittest.TestCase):
    def run_python(self, source, *, timeout=3, max_output=4096, stdin=""):
        return runner._run_bounded(
            [sys.executable, "-I", "-c", source],
            timeout=timeout,
            max_output=max_output,
            stdin=stdin,
        )

    def test_host_environment_and_credentials_are_not_inherited(self):
        with patch.dict(
            os.environ, {"HARNESS_TEST_SECRET": "private-value", "OPENAI_API_KEY": "private-key"}
        ):
            result = self.run_python("import json, os; print(json.dumps(dict(os.environ)))")
        self.assertTrue(result.ok, result.stderr)
        environment = json.loads(result.stdout)
        self.assertNotIn("HARNESS_TEST_SECRET", environment)
        self.assertNotIn("OPENAI_API_KEY", environment)
        self.assertEqual(environment["HOME"], "/home/harness")
        self.assertEqual(environment["CODEX_HOME"], "/home/harness/.codex")

    def test_large_stdin_is_drained_without_pipe_deadlock(self):
        payload = "x" * 200_000
        result = self.run_python("import sys; print(len(sys.stdin.read()))", stdin=payload)
        self.assertTrue(result.ok, result.stderr)
        self.assertEqual(result.stdout.strip(), str(len(payload)))

    def test_trusted_launcher_expansion_does_not_reject_a_valid_payload_argv(self):
        # bwrap/prlimit add more than 140 arguments to an approved command.
        # The private supervisor must admit that bounded internal expansion.
        result = runner._run_bounded(
            [sys.executable, "-I", "-c", "import sys; print(len(sys.argv))", *(["literal"] * 270)],
            timeout=3,
            max_output=4096,
        )
        self.assertTrue(result.ok, result.stderr)
        self.assertEqual(result.stdout.strip(), "271")
        with self.assertRaises(HarnessError):
            runner._validate_argv(["/bin/true", *(["literal"] * 256)])

    def test_output_flood_is_stopped_at_combined_byte_cap(self):
        result = self.run_python(
            "import os; os.write(1, b'x' * 100_000); os.write(2, b'y' * 100_000)", max_output=2048
        )
        self.assertTrue(result.output_limited)
        self.assertFalse(result.ok)
        self.assertLessEqual(len((result.stdout + result.stderr).encode("utf-8")), 2048)

    def test_invalid_utf8_cannot_expand_past_the_output_limit(self):
        result = self.run_python("import os; os.write(1, b'\\xff' * 1024)", max_output=1024)
        self.assertTrue(result.output_limited)
        self.assertFalse(result.ok)
        self.assertLessEqual(len(result.stdout.encode("utf-8")), 1024)

    def test_timeout_terminates_descendants_and_reaps_the_supervisor(self):
        source = (
            "import os, time\n"
            "child = os.fork()\n"
            "if child:\n"
            " print(child, flush=True)\n"
            "time.sleep(10)\n"
        )
        result = self.run_python(source, timeout=0.25)
        self.assertTrue(result.timed_out)
        self.assertLess(result.wall_seconds, 3)
        child = int(result.stdout.strip())
        status = Path(f"/proc/{child}/stat")
        if status.exists():
            # A killed orphan can briefly remain a zombie pending the host's reaper.
            self.assertEqual(status.read_text().split(") ", 1)[1].split()[0], "Z")

    def test_cancellation_reaps_the_process(self):
        real_popen = subprocess.Popen
        processes = []

        def capture(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            processes.append(process)
            return process

        with (
            patch.object(runner.subprocess, "Popen", side_effect=capture),
            patch.object(runner.selectors.DefaultSelector, "select", side_effect=KeyboardInterrupt),
        ):
            with self.assertRaises(KeyboardInterrupt):
                self.run_python("import time; time.sleep(10)")
        self.assertIsNotNone(processes[0].returncode)

    def test_nonzero_exit_is_not_success(self):
        result = self.run_python("import sys; print('failed', file=sys.stderr); sys.exit(7)")
        self.assertEqual(result.returncode, 7)
        self.assertFalse(result.ok)
        self.assertEqual(result.to_dict()["stderr"], "failed\n")
        self.assertFalse(CommandResult(0, "", "", 0.1, timed_out=True).ok)


class RealSandboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        status = probe_sandbox()
        if not status.available:
            raise unittest.SkipTest("Actual sandbox unavailable: " + status.reason)
        if not Path("/usr/bin/python3").exists():
            raise unittest.SkipTest("System Python is required for real confinement fixtures.")

    def test_network_host_secrets_and_workspace_writes_are_denied(self):
        with tempfile.TemporaryDirectory(prefix="harness-real-") as temporary:
            parent = Path(temporary)
            workspace = parent / "workspace"
            workspace.mkdir(mode=0o700)
            (workspace / "approved.txt").write_text("original", encoding="utf-8")
            secret = parent / "private.txt"
            secret.write_text("must stay outside", encoding="utf-8")
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                port = listener.getsockname()[1]
                script = (
                    "import os, socket\n"
                    f"assert not os.path.exists({str(secret)!r})\n"
                    "assert 'HARNESS_TEST_SECRET' not in os.environ\n"
                    "assert open('approved.txt').read() == 'original'\n"
                    "try:\n open('approved.txt', 'w').write('changed')\n"
                    "except OSError:\n pass\n"
                    "else:\n raise AssertionError('workspace write escaped')\n"
                    "try:\n"
                    f" socket.create_connection(('127.0.0.1', {port}), timeout=0.2)\n"
                    "except OSError:\n pass\n"
                    "else:\n raise AssertionError('host network escaped')\n"
                    "open('/tmp/test-output', 'w').write('permitted private scratch')\n"
                    "print('boundaries passed')\n"
                )
                with patch.dict(os.environ, {"HARNESS_TEST_SECRET": "private-value"}):
                    result = run_isolated(
                        ["/usr/bin/python3", "-I", "-c", script], workspace, RunnerPolicy()
                    )
            self.assertTrue(result.ok, result.to_dict())
            self.assertEqual(result.stdout.strip(), "boundaries passed")
            self.assertEqual((workspace / "approved.txt").read_text(), "original")


if __name__ == "__main__":
    unittest.main()
