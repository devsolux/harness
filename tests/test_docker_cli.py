"""The harness-docker wrapper: engine command construction without running anything.

These tests never start a container. They assert the exact `docker run` argv the
wrapper would execute (mounts at identical host paths, credential names only, network
policy, the fixed security flags) and the contract of the image definition the
Makefile builds.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import __version__
from harness.project import docker_cli, docker_image
from harness.project.errors import HarnessError

ROOT = Path(__file__).resolve().parents[1]


def _mounts(command: list[str]) -> list[str]:
    return [command[index + 1] for index, token in enumerate(command) if token == "-v"]


def _environment(command: list[str]) -> list[str]:
    """Credential names passed by name (the fixed NAME=value auth-volume entries aside)."""
    return [
        command[index + 1]
        for index, token in enumerate(command)
        if token == "-e" and "=" not in command[index + 1]
    ]


AUTH_MOUNT = f"{docker_cli.AUTH_VOLUME}:{docker_cli.CONTAINER_AUTH_DIR}"


def _contains_sequence(command: list[str], sequence: tuple[str, ...]) -> bool:
    width = len(sequence)
    return any(tuple(command[i : i + width]) == sequence for i in range(len(command) - width + 1))


class WrapperCommandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.project = self.root / "repo"
        self.project.mkdir()
        self.work = self.root / "work"
        self.work.mkdir()
        self.task = self.work / "task.md"
        self.task.write_text("task\n")
        self.config = self.work / "config.json"
        self.config.write_text("{}\n")
        self.candidate = self.work / "candidate"
        self.candidate.mkdir()
        self.environ = {"PATH": "/usr/bin:/bin"}

    def build(self, *arguments: str, environ=None, tty: bool = False) -> list[str]:
        _, command = docker_cli.build_command(
            list(arguments), self.environ if environ is None else environ, tty=tty
        )
        return command

    def evaluate_arguments(self) -> list[str]:
        return [
            "evaluate",
            "--project",
            str(self.project),
            "--task-file",
            str(self.task),
            "--config",
            str(self.config),
            "--candidate-dir",
            str(self.candidate),
            "--json",
        ]

    def test_evaluate_mounts_inputs_read_only_at_identical_paths_without_network(self):
        command = self.build(*self.evaluate_arguments())
        self.assertEqual(command[:2], ["docker", "run"])
        self.assertTrue(_contains_sequence(command, docker_cli.RUN_FLAGS))
        self.assertIn("-i", command)
        self.assertNotIn("-t", command)
        self.assertTrue(_contains_sequence(command, ("--network", "none")))
        self.assertEqual(
            _mounts(command),
            [
                f"{self.project}:{self.project}:ro",
                f"{self.work}:{self.work}:ro",
                f"harness-state:{docker_cli.CONTAINER_STATE_ROOT}",
                AUTH_MOUNT,
            ],
        )
        self.assertEqual(_environment(command), [])
        self.assertTrue(
            _contains_sequence(command, ("-e", f"HARNESS_AUTH_DIR={docker_cli.CONTAINER_AUTH_DIR}"))
        )
        self.assertTrue(
            _contains_sequence(command, ("-e", f"CODEX_HOME={docker_cli.CONTAINER_AUTH_DIR}/codex"))
        )
        # The container's next-step hints then name harness-docker, not the host CLI.
        self.assertTrue(_contains_sequence(command, ("-e", "HARNESS_DOCKER=1")))
        self.assertNotIn("--privileged", command)
        image = command.index(f"harness:{__version__}")
        self.assertEqual(command[image + 1 :], ["harness", *self.evaluate_arguments()])

    def test_credentials_are_passed_by_name_only_to_refine_and_doctor(self):
        environ = {
            **self.environ,
            "OPENAI_API_KEY": "sk-test-placeholder",
            "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-placeholder",
            "HARNESS_TEAM_API_KEY": "placeholder",
            "HARNESS_TEAM_TOKEN": "not-a-credential-name",
            "ANTHROPIC_API_KEY": "",
        }
        refine = [
            "refine",
            "--project",
            str(self.project),
            "--task-file",
            str(self.task),
            "--config",
            str(self.config),
            "--allow-model-calls",
        ]
        names = ["OPENAI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "HARNESS_TEAM_API_KEY"]
        command = self.build(*refine, environ=environ)
        self.assertEqual(_environment(command), names)
        self.assertFalse(_contains_sequence(command, ("--network", "none")))
        self.assertNotIn("sk-test-placeholder", " ".join(command))
        self.assertNotIn("sk-ant-oat01-placeholder", " ".join(command))
        dry_run = self.build(*refine[:-1], "--dry-run", environ=environ)
        self.assertTrue(_contains_sequence(dry_run, ("--network", "none")))
        self.assertEqual(_environment(dry_run), names)
        doctor = self.build("doctor", "--config", str(self.config), environ=environ)
        self.assertEqual(_environment(doctor), names)
        self.assertEqual(_mounts(doctor)[0], f"{self.work}:{self.work}:ro")
        evaluate = self.build(*self.evaluate_arguments(), environ=environ)
        self.assertEqual(_environment(evaluate), [])

    def test_adopt_rollback_and_recover_require_an_explicit_writable_mount(self):
        for arguments in (
            ["adopt", "run-1", "--candidate", "candidate"],
            ["rollback", "adoption-1"],
            ["recover", "adoption-1"],
        ):
            with self.assertRaises(HarnessError) as context:
                self.build(*arguments)
            self.assertIn("--mount", str(context.exception))
            with self.assertRaises(HarnessError):
                self.build("--mount", f"{self.project}:ro", *arguments)
            command = self.build("--mount", str(self.project), *arguments)
            self.assertEqual(_mounts(command)[0], f"{self.project}:{self.project}")
            self.assertTrue(_contains_sequence(command, ("--network", "none")))
            self.assertEqual(_environment(command), [])
        # diff only reads the project, so a read-only mount is enough, but it is required.
        with self.assertRaises(HarnessError) as context:
            self.build("diff", "run-1", "--candidate", "candidate")
        self.assertIn("--mount /absolute/project:ro", str(context.exception))
        command = self.build("--mount", f"{self.project}:ro", "diff", "run-1")
        self.assertEqual(_mounts(command)[0], f"{self.project}:{self.project}:ro")
        self.assertNotIn("--mount", self.build("inspect", "run-1"))

    def test_state_directory_option_or_variable_replaces_the_named_volume(self):
        state = self.root / "state"
        state.mkdir(mode=0o700)
        command = self.build(*self.evaluate_arguments(), "--state-dir", str(state))
        self.assertIn(f"{state}:{state}", _mounts(command))
        self.assertFalse(any(mount.startswith("harness-state:") for mount in _mounts(command)))
        self.assertEqual(_environment(command), [])
        environ = {**self.environ, "HARNESS_STATE_DIR": str(state)}
        command = self.build(*self.evaluate_arguments(), environ=environ)
        self.assertIn(f"{state}:{state}", _mounts(command))
        self.assertEqual(_environment(command), ["HARNESS_STATE_DIR"])
        self.assertFalse(any(mount.startswith("harness-state:") for mount in _mounts(command)))
        with self.assertRaises(HarnessError):
            self.build(*self.evaluate_arguments(), "--state-dir", str(self.root / "absent"))

    def test_relative_paths_are_rewritten_to_canonical_absolute_paths(self):
        previous = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        command = self.build(
            "evaluate",
            "--project",
            "repo",
            "--task-file=work/task.md",
            "--config",
            "./work/config.json",
            "--candidate-dir",
            "work/candidate",
        )
        tail = command[command.index("harness") + 1 :]
        self.assertEqual(
            tail,
            [
                "evaluate",
                "--project",
                str(self.project),
                f"--task-file={self.task}",
                "--config",
                str(self.config),
                "--candidate-dir",
                str(self.candidate),
            ],
        )

    def test_a_writable_output_inside_the_project_makes_that_path_writable(self):
        command = self.build(
            "init", "--project", str(self.project), "--output", str(self.project / "cfg.json")
        )
        self.assertEqual(_mounts(command)[0], f"{self.project}:{self.project}")
        command = self.build(
            "init", "--project", str(self.project), "--output", str(self.work / "cfg.json")
        )
        self.assertEqual(
            _mounts(command)[:2], [f"{self.project}:{self.project}:ro", f"{self.work}:{self.work}"]
        )

    def test_tty_adds_t_and_extra_run_arguments_are_bounded(self):
        command = self.build("doctor", tty=True)
        self.assertTrue(_contains_sequence(command, ("-i", "-t")))
        environ = {
            **self.environ,
            "HARNESS_DOCKER_RUN_ARGS": "--security-opt apparmor=harness-docker",
        }
        command = self.build("doctor", environ=environ)
        image = command.index(f"harness:{__version__}")
        self.assertEqual(command[image - 2 : image], ["--security-opt", "apparmor=harness-docker"])
        with self.assertRaises(HarnessError):
            self.build(
                "doctor", environ={**self.environ, "HARNESS_DOCKER_RUN_ARGS": "--privileged"}
            )

    def test_wrapper_options_and_environment_overrides(self):
        environ = {
            **self.environ,
            "HARNESS_DOCKER_IMAGE": "harness:custom",
            "HARNESS_DOCKER_ENGINE": "podman",
            "HARNESS_DOCKER_STATE_VOLUME": "team-state",
        }
        command = self.build("--version", environ=environ)
        self.assertEqual(command[0], "podman")
        self.assertIn("harness:custom", command)
        self.assertIn(f"team-state:{docker_cli.CONTAINER_STATE_ROOT}", _mounts(command))
        self.assertIn(AUTH_MOUNT, _mounts(command))
        self.assertEqual(command[-2:], ["harness", "--version"])
        command = self.build(
            "--image",
            "harness:other",
            "--engine=nerdctl",
            "--state-volume",
            "s",
            "--auth-volume",
            "a",
            "--",
            "doctor",
        )
        self.assertEqual(command[0], "nerdctl")
        self.assertIn("harness:other", command)
        self.assertIn(f"s:{docker_cli.CONTAINER_STATE_ROOT}", _mounts(command))
        self.assertIn(f"a:{docker_cli.CONTAINER_AUTH_DIR}", _mounts(command))
        for bad in (["--image"], ["--image", "two words", "doctor"], []):
            with self.assertRaises(HarnessError):
                self.build(*bad)

    def test_unsafe_paths_and_unknown_harness_arguments_are_refused_before_docker(self):
        with self.assertRaises(HarnessError):
            self.build("--mount", "/", "adopt", "run-1", "--candidate", "candidate")
        colon = self.root / "a:b"
        colon.mkdir()
        with self.assertRaises(HarnessError):
            self.build("--mount", str(colon), "adopt", "run-1", "--candidate", "candidate")
        with self.assertRaises(HarnessError):
            self.build("evaluate", "--project", str(self.project), "--bogus")
        with self.assertRaises(HarnessError):
            self.build("init", "--project", str(self.root / "missing"))

    def test_login_runs_with_network_against_the_auth_volume_and_nothing_else_mounted(self):
        command = self.build("login", "claude", environ={**self.environ, "OPENAI_API_KEY": "k"})
        self.assertFalse(_contains_sequence(command, ("--network", "none")))
        self.assertEqual(
            _mounts(command), [f"harness-state:{docker_cli.CONTAINER_STATE_ROOT}", AUTH_MOUNT]
        )
        # login stores a sign-in inside the volume; no credential crosses by name.
        self.assertEqual(_environment(command), [])
        self.assertEqual(command[-3:], ["harness", "login", "claude"])
        codex = self.build("login", "codex", tty=True)
        self.assertTrue(_contains_sequence(codex, ("-i", "-t")))
        self.assertFalse(_contains_sequence(codex, ("--network", "none")))

    def test_main_show_prints_the_command_and_runs_nothing(self):
        output = io.StringIO()
        with (
            patch.object(docker_cli.subprocess, "call", side_effect=AssertionError("ran")),
            patch.object(docker_cli.shutil, "which", side_effect=AssertionError("looked up")),
            contextlib.redirect_stdout(output),
        ):
            status = docker_cli.main(["--show", *self.evaluate_arguments()], self.environ)
        self.assertEqual(status, 0)
        printed = shlex.split(output.getvalue())
        self.assertEqual(printed[:2], ["docker", "run"])
        self.assertIn(f"{self.project}:{self.project}:ro", printed)

    def test_main_reports_missing_engine_or_image_as_unsupported_environment(self):
        output = io.StringIO()
        with (
            patch.object(docker_cli.shutil, "which", return_value=None),
            contextlib.redirect_stdout(output),
        ):
            status = docker_cli.main(self.evaluate_arguments(), self.environ)
        self.assertEqual(status, 3)
        error = json.loads(output.getvalue())["error"]
        self.assertEqual(error["code"], "unsupported_environment")
        self.assertIn("HARNESS_DOCKER_ENGINE", error["message"])
        errors = io.StringIO()
        with (
            patch.object(docker_cli.shutil, "which", return_value="/usr/local/bin/docker"),
            patch.object(docker_image, "image_labels", return_value=None),
            patch.object(docker_cli.subprocess, "call", side_effect=AssertionError("ran")),
            contextlib.redirect_stderr(errors),
        ):
            status = docker_cli.main(self.evaluate_arguments()[:-1], self.environ)
        self.assertEqual(status, 3)
        self.assertIn("never pulled", errors.getvalue())
        self.assertIn("harness-docker build", errors.getvalue())
        self.assertIn("make docker-build", errors.getvalue())

    def test_main_refuses_an_image_without_this_harness(self):
        running = "sha256:" + "a" * 64
        for labels, message in (
            ({}, "does not record which Harness it contains"),
            ({docker_image.DIGEST_LABEL: "sha256:" + "b" * 64}, "contains a different Harness"),
        ):
            output = io.StringIO()
            with (
                patch.object(docker_cli.shutil, "which", return_value="/usr/local/bin/docker"),
                patch.object(docker_image, "image_labels", return_value=labels),
                patch.object(docker_image, "running_digest", return_value=running),
                patch.object(docker_cli.subprocess, "call", side_effect=AssertionError("ran")),
                contextlib.redirect_stdout(output),
            ):
                status = docker_cli.main(self.evaluate_arguments(), self.environ)
            self.assertEqual(status, 3)
            error = json.loads(output.getvalue())["error"]
            self.assertEqual(error["code"], "unsupported_environment")
            self.assertIn(message, error["message"])
            self.assertIn("harness-docker build", error["message"])

    def test_main_runs_the_engine_and_returns_its_exit_status(self):
        calls = []

        def fake_call(command):
            calls.append(command)
            return 6

        inspected = []

        def labels(engine, image):
            inspected.append((engine, image))
            return {docker_image.DIGEST_LABEL: docker_image.running_digest()}

        with (
            patch.object(docker_cli.shutil, "which", return_value="/usr/local/bin/docker"),
            patch.object(docker_image, "image_labels", side_effect=labels),
            patch.object(docker_cli.subprocess, "call", side_effect=fake_call),
        ):
            status = docker_cli.main(self.evaluate_arguments(), self.environ)
        self.assertEqual(status, 6)
        self.assertEqual(inspected, [("/usr/local/bin/docker", docker_cli.IMAGE)])
        self.assertEqual(calls[0][0], "/usr/local/bin/docker")
        self.assertEqual(calls[0][-1], "--json")

    def fake_stage(self, digest: str):
        staged = []

        def stage(context):
            staged.append(context)
            (context / "dist").mkdir()
            (context / "dist" / docker_image.WHEEL).write_bytes(b"wheel")
            (context / "Dockerfile").write_text("FROM scratch AS runtime\n")
            return digest

        return staged, stage

    def test_build_show_prints_the_runtime_build_and_runs_nothing(self):
        digest = "sha256:" + "c" * 64
        staged, stage = self.fake_stage(digest)
        output = io.StringIO()
        with (
            patch.object(docker_image, "stage_context", side_effect=stage),
            patch.object(docker_cli.subprocess, "call", side_effect=AssertionError("ran")),
            patch.object(docker_cli.shutil, "which", side_effect=AssertionError("looked up")),
            contextlib.redirect_stdout(output),
        ):
            status = docker_cli.main(["--show", "--image", "harness:mine", "build"], self.environ)
        self.assertEqual(status, 0)
        printed = shlex.split(output.getvalue())
        context = staged[0]
        self.assertEqual(printed[0], "DOCKER_BUILDKIT=1")
        printed = printed[1:]
        self.assertEqual(
            printed,
            docker_image.build_command(
                "docker", "harness:mine", context, digest, uid=os.getuid(), gid=os.getgid()
            ),
        )
        self.assertEqual(printed[:4], ["docker", "build", "--target", "runtime"])
        self.assertIn(f"{docker_image.DIGEST_LABEL}={digest}", printed)
        self.assertFalse(context.exists())

    def test_build_runs_the_engine_and_reports_the_image_it_built(self):
        digest = "sha256:" + "d" * 64
        staged, stage = self.fake_stage(digest)
        calls = []

        def fake_call(command, **kwargs):
            calls.append((command, kwargs))
            self.assertTrue((staged[0] / "dist" / docker_image.WHEEL).is_file())
            return 0

        output = io.StringIO()
        with (
            patch.object(docker_image, "stage_context", side_effect=stage),
            patch.object(docker_cli.shutil, "which", return_value="/usr/local/bin/docker"),
            patch.object(docker_cli.subprocess, "call", side_effect=fake_call),
            contextlib.redirect_stdout(output),
        ):
            status = docker_cli.main(["build", "--json"], self.environ)
        self.assertEqual(status, 0)
        command, kwargs = calls[0]
        self.assertEqual(command[:2], ["/usr/local/bin/docker", "build"])
        self.assertIs(kwargs["stdout"], sys.stderr)
        # BuildKit sets TARGETARCH, which selects the Codex binary; Docker Engine 20.10
        # to 22 do not use it unless asked.
        self.assertEqual(kwargs["env"]["DOCKER_BUILDKIT"], "1")
        self.assertFalse(staged[0].exists())
        self.assertEqual(
            json.loads(output.getvalue()),
            {
                "command": "build",
                "image": docker_cli.IMAGE,
                "version": __version__,
                "content_digest": digest,
                "published": False,
            },
        )

    def test_build_failures_and_refusals(self):
        staged, stage = self.fake_stage("sha256:" + "e" * 64)
        cases = (
            (["build"], {"which": None}, 3, "is not on PATH"),
            (["build"], {"call": 1}, 9, "was not built"),
            (["build"], {"uid": 0}, 3, "non-root account"),
            (["build", "--foo"], {}, 2, "takes only --json"),
            (["--mount", "/tmp", "build"], {}, 2, "mounts nothing"),
        )
        for arguments, setup, status, message in cases:
            errors = io.StringIO()
            with (
                patch.object(docker_image, "stage_context", side_effect=stage),
                patch.object(
                    docker_cli.shutil, "which", return_value=setup.get("which", "/usr/bin/docker")
                ),
                patch.object(docker_cli.subprocess, "call", return_value=setup.get("call", 0)),
                patch.object(docker_cli.os, "getuid", return_value=setup.get("uid", 501)),
                contextlib.redirect_stderr(errors),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(docker_cli.main(arguments, self.environ), status, arguments)
            self.assertIn(message, errors.getvalue())

    def test_help_and_bad_wrapper_usage(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(docker_cli.main(["--help"], self.environ), 0)
        self.assertIn("harness-docker build", output.getvalue())
        self.assertIn("make docker-build", output.getvalue())
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(docker_cli.main([], self.environ), 2)
        self.assertIn("usage: harness-docker", errors.getvalue())


class WorkspaceImageContractTests(unittest.TestCase):
    """The image definition and Make targets keep the documented, fail-closed shape."""

    dockerfile = (ROOT / "harness" / "project" / "Dockerfile").read_text(encoding="utf-8")

    def test_base_image_and_host_clis_are_pinned(self):
        self.assertRegex(
            self.dockerfile, r"(?m)^FROM ubuntu:24\.04@sha256:[0-9a-f]{64} AS runtime$"
        )
        self.assertRegex(self.dockerfile, r"(?m)^ARG CLAUDE_CODE_VERSION=\d+\.\d+\.\d+-\d+$")
        self.assertRegex(self.dockerfile, r"(?m)^ARG CLAUDE_CODE_SIGNING_FINGERPRINT=[0-9A-F]{40}$")
        self.assertRegex(self.dockerfile, r"(?m)^ARG CODEX_VERSION=\d+\.\d+\.\d+$")
        self.assertRegex(self.dockerfile, r"(?m)^ARG CODEX_SHA256_ARM64=[0-9a-f]{64}$")
        self.assertRegex(self.dockerfile, r"(?m)^ARG CODEX_SHA256_AMD64=[0-9a-f]{64}$")
        self.assertIn("sha256sum -c", self.dockerfile)
        self.assertIn('test "$actual" = "$CLAUDE_CODE_SIGNING_FINGERPRINT"', self.dockerfile)

    def test_image_runs_as_a_non_root_account_without_bypass_flags(self):
        # The account is not `harness` (/home/harness is the sandbox's private home, and
        # the live tests check that the host home is not mounted there) and not a name
        # Ubuntu ships, such as `operator`, which broke the amd64 CI build.
        self.assertIn("\nUSER workspace\n", self.dockerfile)
        for taken in ("USER harness", "USER operator", "groupadd -g \"${HARNESS_GID}\" operator"):
            self.assertNotIn(taken, self.dockerfile)
        self.assertEqual(docker_cli.CONTAINER_STATE_ROOT, "/home/workspace/.local/state/harness")
        self.assertIn("ENV DISABLE_UPDATES=1", self.dockerfile)
        for forbidden in ("--privileged", "dangerously", "sudo npm"):
            self.assertNotIn(forbidden, self.dockerfile)
        # No piping a download into a shell: every install is a pinned package or a
        # checksum-verified archive.
        self.assertIsNone(re.search(r"\|\s*(ba)?sh\b", self.dockerfile))
        self.assertNotIn("ENTRYPOINT", self.dockerfile)

    def test_makefile_run_flags_match_the_wrapper(self):
        text = (ROOT / "Makefile").read_text(encoding="utf-8")
        match = re.search(r"^DOCKER_RUN_FLAGS := (.*?)(?=^\S)", text, re.S | re.M)
        assert match is not None
        flags = tuple(shlex.split(match.group(1).replace("\\\n", " ")))
        self.assertEqual(flags, docker_cli.RUN_FLAGS)
        recipe_lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
        self.assertFalse(any("--privileged" in line for line in recipe_lines))
        for target in ("docker-build:", "docker-doctor:", "docker-test:", "docker-shell:"):
            self.assertIn(f"\n{target}", text)
        # Every container start uses the fixed flags plus DOCKER_RUN_EXTRA; host-specific
        # additions never go into the flags themselves.
        starts = [line for line in text.splitlines() if "$(DOCKER) run " in line]
        self.assertGreaterEqual(len(starts), 4)
        for line in starts:
            self.assertIn("$(DOCKER_RUN_FLAGS) $(DOCKER_RUN_EXTRA)", line)
        self.assertIn("\nDOCKER_RUN_EXTRA ?=\n", text)

    def test_build_context_is_an_allowlist_and_the_console_script_is_declared(self):
        lines = [
            line
            for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")
        ]
        self.assertEqual(lines[0], "*")
        self.assertIn("!dist/harness-*-py3-none-any.whl", lines)
        self.assertIn("!tests/support/fake_native_cli.py", lines)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('harness-docker = "harness.project.docker_cli:main"', pyproject)
        self.assertEqual(docker_cli.IMAGE, f"harness:{__version__}")

    def test_one_packaged_dockerfile_and_both_builders_label_the_image(self):
        # The image definition ships in the wheel (package data and sdist) so that
        # `harness-docker build` needs no checkout; the Makefile builds from the same file.
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('[tool.setuptools.package-data]\n"harness.project" = ["Dockerfile"]', pyproject)
        self.assertIn("include harness/project/Dockerfile", (ROOT / "MANIFEST.in").read_text())
        self.assertFalse((ROOT / "docker").exists())
        text = (ROOT / "Makefile").read_text(encoding="utf-8")
        builds = [line for line in text.splitlines() if "$(DOCKER) build " in line]
        self.assertEqual(len(builds), 2)
        for line in builds:
            self.assertIn("$$labels", line)
            self.assertIn("-f harness/project/Dockerfile .", line)
            self.assertIn("DOCKER_BUILDKIT=1 $(DOCKER) build ", line)
        self.assertIn(
            'labels="$$($(PYTHON) -m harness.project.docker_image '
            'dist/harness-$(VERSION)-py3-none-any.whl)"',
            text,
        )
        self.assertNotIn("docker/Dockerfile", text)
        self.assertIn(
            "COPY dist/harness-${HARNESS_VERSION}-py3-none-any.whl /tmp/", self.dockerfile
        )
        self.assertEqual(
            docker_image.WHEEL, f"harness-{__version__}-py3-none-any.whl"
        )


if __name__ == "__main__":
    unittest.main()
