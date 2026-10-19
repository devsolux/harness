"""Map an explicit project task onto the existing benchmark and surface contracts.

The adapter owns snapshots and observed deterministic checks. The research core
continues to own proposal, recursion, and experimental selection. Native rollouts
run only after ``attach_native`` supplies a runtime whose gateway, budget and
sandbox gates passed; without it ``execute`` refuses.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..core import tree as harness_tree
from ..core.spec import BenchPrompts, BenchSpec, ChannelSpec
from ..core.tree import SurfaceSpec
from . import runner
from .errors import HarnessError
from .redaction import redact
from .run_config import (
    MAX_BASELINE_HARNESS_BYTES,
    MAX_FILE_BYTES,
    MAX_HARNESS_BYTES,
    MAX_SOURCE_BYTES,
    RunConfig,
    canonical_project,
    is_editable_path,
    read_regular,
    relative_path,
)
from .state import MAX_SAMPLE_OUTPUT_BYTES, open_directory, snapshot_project

if TYPE_CHECKING:
    from .native import NativeRuntime

__all__ = ["ProjectSubstrate", "ProjectTaskAdapter", "redact"]


@dataclass(frozen=True)
class ProjectSubstrate:
    host: str

    @property
    def name(self) -> str:
        return self.host

    def surface(self) -> SurfaceSpec:
        instruction = "AGENTS.md" if self.host == "codex" else "CLAUDE.md"
        folder = ".agents" if self.host == "codex" else ".claude"
        return SurfaceSpec(
            name=f"project-{self.host}",
            always_on=(instruction,),
            always_on_max=8000,
            always_on_cap_reason="Keep the approved project instructions bounded.",
            skill_dir=f"{folder}/skills",
            skill_name_rule="must_match",
            trigger_hint=f"Name the skill in {instruction}.",
            autotrigger_file=instruction,
            trigger_line=f"- When {{desc}}, read {folder}/skills/{{name}}/SKILL.md.\n",
            subagent_requires_mode=False,
            plugin_dir=None,
            hooks_file=None,
            allow_scripts=False,
            allow_skill_scripts=False,
            allow_subagents=False,
        )


class ProjectTaskAdapter:
    """One immutable allowed-file snapshot and one explicitly selected task."""

    def __init__(self, project: Path, config: RunConfig, task: str, work_root: Path):
        self.project = canonical_project(project)
        self.config = config
        self.task = task
        self.root = Path(os.path.abspath(work_root))
        if self.root == self.project or self.root.is_relative_to(self.project):
            raise HarnessError("Adapter staging must be outside the live project")
        for parent in (self.root, *self.root.parents):
            if parent.is_symlink():
                raise HarnessError("Adapter staging must not traverse symlinks")
        if self.root.exists():
            descriptor = open_directory(self.root, private=True)
            os.close(descriptor)
        self.substrate = ProjectSubstrate(config.target_host)
        self.paths = tuple(sorted(set(config.input_paths) | set(config.editable_paths)))
        self.snapshot = snapshot_project(self.project, self.paths, files_only=True)
        self.sources: dict[str, bytes] = {}
        self.baseline: dict[str, str] = {}
        total = 0
        baseline_total = 0
        for name in self.paths:
            path = self.project / name
            exists = self.snapshot[name]["exists"]
            if not exists:
                if name in config.input_paths:
                    raise HarnessError(f"Approved input is missing: {name}")
                continue
            content = read_regular(path, limit=MAX_FILE_BYTES, root=self.project)
            if hashlib.sha256(content).hexdigest() != self.snapshot[name]["sha256"]:
                raise HarnessError(f"Input changed while snapshotting: {name}", "stale_state")
            total += len(content)
            if total > MAX_SOURCE_BYTES:
                raise HarnessError("Approved inputs exceed the 50 MiB snapshot limit")
            self.sources[name] = content
            if name in config.editable_paths:
                baseline_total += len(content)
                if baseline_total > MAX_BASELINE_HARNESS_BYTES:
                    raise HarnessError(
                        "Existing instructions exceed the 2 MiB total baseline limit"
                    )
                try:
                    self.baseline[name] = content.decode("utf-8")
                except UnicodeError as exc:
                    raise HarnessError(f"Harness instruction is not UTF-8: {name}") from exc
                if self.snapshot[name]["mode"] & 0o111:
                    raise HarnessError(
                        f"Executable instruction files are not an approved surface: {name}"
                    )
        self.assert_fresh()
        self.identity = config.identity(self.project, task, self.snapshot)
        self.task_id = self.identity["task_id"]
        self._native: NativeRuntime | None = None
        self._stage_lock = threading.Lock()
        self._sources_ready = False
        # These describe the independent improvement channel; they do not grant
        # model access. The runner remains the sole authority for execution.
        unavailable = (
            ChannelSpec("native_" + config.target_host, config.native.model)
            if config.native is not None
            else ChannelSpec("claude_cli", "unconfigured")
        )
        self.spec = BenchSpec(
            name="project",
            runs_root=work_root / "experiments",
            install_mode="workspace_config",
            prompts=BenchPrompts(
                work="complete the explicitly scoped software maintenance task",
                domain_word="project",
                inv_levers="approved instructions and skill prose",
                dom_levers="project conventions grounded in supplied source files",
            ),
            channels={"proposer": unavailable, "selector": unavailable},
            allow_subagents=False,
            state_deliverable=True,
        )

    def assert_fresh(self) -> None:
        if snapshot_project(self.project, self.paths, files_only=True) != self.snapshot:
            raise HarnessError("Approved project files changed; start a new run", "stale_state")

    def tasks(self, split: str = "all") -> list[str]:
        if split != "all":
            raise ValueError("A project task has only the all split")
        return [self.task_id]

    def _check_task(self, task_id: str) -> None:
        if task_id != self.task_id:
            raise ValueError("Unknown project task")

    def domain_of(self, task_id: str) -> str:
        self._check_task(task_id)
        return "project-" + hashlib.sha256(str(self.project).encode()).hexdigest()[:16]

    def task_prompt(self, task_id: str) -> str:
        self._check_task(task_id)
        return self.task

    def task_files(self, task_id: str) -> Path:
        self._check_task(task_id)
        target = self.root / "approved-inputs"
        with self._stage_lock:
            if not self._sources_ready:
                self._materialize(target, self.baseline)
                self._sources_ready = True
        return target

    def bind_native_host(self, native_host: dict) -> dict:
        """Rebind the run identity to the verified native host before the run is created."""
        if self.config.native is None:
            raise HarnessError("Native identity requires a native configuration section.")
        self.identity = self.config.identity(
            self.project, self.task, self.snapshot, native_host=native_host
        )
        return self.identity

    def attach_native(self, runtime: NativeRuntime) -> None:
        """Enable native rollouts for a runtime whose gates have all passed."""
        if (
            self.config.native is None
            or runtime.config is not self.config
            or self.identity.get("native_host") is None
            or self.identity["native_host"].get("sha256") != runtime.host.get("sha256")
        ):
            raise HarnessError("Native runtime does not belong to this run identity.")
        self._native = runtime

    def normalize_tree(self, tree: dict[str, str]) -> dict[str, str]:
        """Drop an empty always-on file the core materialized but the project never had."""
        surface = self.substrate.surface()
        return {
            name: text
            for name, text in tree.items()
            if not (name in surface.always_on and not text and name not in self.baseline)
        }

    def tree_from(self, harness_dir: Path) -> dict[str, str]:
        rejected: list[str] = []
        tree = harness_tree.read_tree(self.substrate.surface(), harness_dir, rejected=rejected)
        if rejected:
            raise ValueError("Harness directory contains unapproved files: " + ", ".join(rejected))
        tree = self.normalize_tree(tree)
        self.validate_tree(tree)
        return tree

    def materialize(self, root: Path, tree: dict[str, str]) -> None:
        self._materialize(root, tree)

    def base_harness(self) -> Path:
        target = self.root / "base-harness"
        _write_staged(
            target, {name: (text.encode("utf-8"), 0o644) for name, text in self.baseline.items()}
        )
        return target

    def validate_tree(self, tree: dict[str, str]) -> None:
        if not isinstance(tree, dict) or not tree:
            raise ValueError("Candidate must contain approved instruction files")
        size = 0
        for name, text in tree.items():
            if name not in self.config.editable_paths or not is_editable_path(
                self.config.target_host, name
            ):
                raise ValueError(f"Candidate path is outside the exact approved surface: {name!r}")
            if not isinstance(text, str) or "\0" in text:
                raise ValueError("Candidate instructions must be UTF-8 text without NUL")
            size += len(text.encode("utf-8"))
        if size > MAX_HARNESS_BYTES:
            raise ValueError("Candidate exceeds the 64 KiB total instruction limit")
        harness_tree.validate(
            self.substrate.surface(), tree, allow_subagents=False, reserved_scripts=frozenset()
        )

    def read_candidate(self, directory: Path) -> dict[str, str]:
        directory = canonical_project(directory)
        if directory == self.project or directory.is_relative_to(self.project):
            raise HarnessError("Keep candidate input outside the live project")
        out = {}
        count = 0
        total = 0
        for path in directory.rglob("*"):
            count += 1
            if count > 4096:
                raise HarnessError(
                    "Candidate directory exceeds the bounded entry limit", "candidate_rejected"
                )
            if path.is_symlink():
                raise HarnessError("Candidate contains a symlink", "candidate_rejected")
            if path.is_dir():
                continue
            name = relative_path(path.relative_to(directory).as_posix())
            if name not in self.config.editable_paths:
                raise HarnessError(
                    f"Candidate contains unapproved file: {name}", "candidate_rejected"
                )
            if path.stat().st_mode & 0o111:
                raise HarnessError(
                    "Executable candidate instructions are forbidden", "candidate_rejected"
                )
            try:
                out[name] = read_regular(path, limit=MAX_HARNESS_BYTES, root=directory).decode(
                    "utf-8"
                )
                total += len(out[name].encode("utf-8"))
                if total > MAX_HARNESS_BYTES:
                    raise HarnessError(
                        "Candidate exceeds the 64 KiB total instruction limit", "candidate_rejected"
                    )
            except UnicodeError as exc:
                raise HarnessError("Candidate is not valid UTF-8", "candidate_rejected") from exc
        try:
            self.validate_tree(out)
        except ValueError as exc:
            raise HarnessError(str(exc), "candidate_rejected") from exc
        return out

    def _materialize(self, root: Path, tree: dict[str, str]) -> None:
        files = {
            name: (content, self.snapshot[name]["mode"] & 0o777)
            for name, content in self.sources.items()
            if name not in self.config.editable_paths
        }
        files.update({name: (text.encode("utf-8"), 0o644) for name, text in tree.items()})
        _write_staged(root, files)

    def execute(
        self, task_id: str, harness_dir: Path | None, run_id: str, *, timeout: int | None = None
    ) -> Path:
        """One native rollout of the approved task; ``None`` means the unchanged baseline."""
        del timeout  # the run budget, not the caller, bounds every session
        self._check_task(task_id)
        if self._native is None:
            runner.require_model_execution(self.config.target_host)
            raise HarnessError(
                "Native project rollouts require `harness refine --allow-model-calls` with a "
                "native configuration section",
                "unsupported_environment",
            )
        tree = dict(self.baseline) if harness_dir is None else self.tree_from(Path(harness_dir))
        return self._native.rollout("rollout", run_id, tree, self.task, self._materialize)

    def delivered(self, run_dir: Path) -> bool:
        try:
            evidence = json.loads(read_regular(run_dir / "result.json", limit=MAX_FILE_BYTES))
            if not isinstance(evidence, dict):
                return False
            trajectory = read_regular(run_dir / "trajectory.md", limit=MAX_FILE_BYTES)
            return (
                evidence.get("complete") is True
                and evidence.get("run_id") == run_dir.name
                and bool(trajectory.strip())
            )
        except (HarnessError, ValueError):
            return False

    def trajectory(self, run_dir: Path, *, obs_trunc: int) -> str:
        try:
            return read_regular(run_dir / "trajectory.md", limit=MAX_FILE_BYTES).decode("utf-8")[
                :obs_trunc
            ]
        except (HarnessError, UnicodeError):
            return "[ERROR] No complete project trajectory is available."

    def deliverable_files(self, run_dir: Path) -> dict[str, str]:
        """The rollout's own work product, never check verdicts (selection stays blind)."""
        if not self.delivered(run_dir):
            return {}
        files = {}
        for name in ("changes.diff", "final_message.md"):
            try:
                files[name] = read_regular(run_dir / name, limit=MAX_FILE_BYTES).decode(
                    "utf-8", errors="replace"
                )
            except HarnessError:
                continue
        return files or {"trajectory.md": self.trajectory(run_dir, obs_trunc=50000)}

    def deliverable_text(self, run_dir: Path) -> str:
        return "\n".join(self.deliverable_files(run_dir).values())

    def score(self, run_dir: Path, task_id: str) -> dict | None:
        self._check_task(task_id)
        return None

    def evaluate_checks(self, tree: dict[str, str], *, deadline: float) -> list[dict]:
        """Run identical immutable checks in fresh network-denied workspaces."""
        rows = []
        for argv in self.config.validation_commands:
            samples = []
            for _ in range(self.config.validation_repetitions):
                remaining = deadline - time.monotonic()
                if remaining < 0.05:
                    raise HarnessError(
                        "The total validation wall-time budget is exhausted", "budget_exhausted"
                    )
                with tempfile.TemporaryDirectory(
                    prefix="harness-validation-", dir=os.path.realpath(tempfile.gettempdir())
                ) as temporary:
                    workspace = Path(temporary)
                    self._materialize(workspace, tree)
                    remaining = deadline - time.monotonic()
                    if remaining < 0.05:
                        raise HarnessError(
                            "The total wall-time budget expired during staging", "budget_exhausted"
                        )
                    result = runner.run_isolated(
                        argv,
                        workspace,
                        runner.RunnerPolicy(
                            max_wall_seconds=min(remaining, 3600),
                            max_output_bytes=self.config.budget.max_output_bytes,
                        ),
                    )
                samples.append(
                    {
                        "returncode": result.returncode,
                        "timed_out": result.timed_out,
                        **_output_excerpt(result.stdout, result.stderr),
                        "wall_seconds": result.wall_seconds,
                        "error": "output_limit" if result.output_limited else "",
                    }
                )
            rows.append(
                {
                    "argv": list(argv),
                    "samples": samples,
                    "returncode": next(
                        (sample["returncode"] for sample in samples if sample["returncode"] != 0), 0
                    ),
                    "timed_out": any(sample["timed_out"] for sample in samples),
                    "error": next((sample["error"] for sample in samples if sample["error"]), ""),
                }
            )
        return rows


def _write_staged(root: Path, files: dict[str, tuple[bytes, int]]) -> None:
    """Write private staging via anchored parents and new, single-link files.

    Replacing a destination never writes through a raced hardlink or symlink.
    This helper does not grant live-project mutation or adoption authority.
    """
    root_fd = open_directory(root, create=True, private=True)
    try:
        for relative, (content, mode) in files.items():
            parts = relative_path(relative).split("/")
            parent_fd = os.dup(root_fd)
            temporary = ".harness-stage-" + secrets.token_hex(16)
            staged = False
            try:
                for part in parts[:-1]:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=parent_fd)
                    except FileExistsError:
                        pass
                    child_fd = os.open(
                        part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd
                    )
                    os.close(parent_fd)
                    parent_fd = child_fd
                    info = os.fstat(parent_fd)
                    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
                        raise HarnessError("Staging parents must remain private", "integrity_error")
                try:
                    info = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise HarnessError(
                            "Staging destination is not a regular unlinked file", "integrity_error"
                        )
                except FileNotFoundError:
                    pass
                descriptor = os.open(
                    temporary,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=parent_fd,
                )
                staged = True
                with os.fdopen(descriptor, "wb") as output:
                    output.write(content)
                    output.flush()
                    os.fchmod(output.fileno(), mode)
                os.replace(temporary, parts[-1], src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                staged = False
            finally:
                if staged:
                    os.unlink(temporary, dir_fd=parent_fd)
                os.close(parent_fd)
    finally:
        os.close(root_fd)


def _output_excerpt(stdout: str, stderr: str) -> dict:
    """Bound retained evidence separately from the subprocess capture limit.

    At most 200 samples retain 16 KiB each. Even worst-case JSON escaping
    remains below the authoritative 32 MiB record bound. Truncation of an
    excerpt does not change an observed exit code or hide an output-limit error.
    """
    result: dict = {"output_excerpt_limit_bytes": MAX_SAMPLE_OUTPUT_BYTES}
    for name, value in (("stdout", stdout), ("stderr", stderr)):
        encoded = redact(value).encode("utf-8")
        cap = MAX_SAMPLE_OUTPUT_BYTES // 2
        result[name] = encoded[:cap].decode("utf-8", errors="ignore")
        result[name + "_truncated"] = len(encoded) > cap
    return result
