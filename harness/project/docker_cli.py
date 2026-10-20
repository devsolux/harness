"""Run the Harness CLI inside the Linux workspace image (``harness-docker``).

macOS and Linux hosts without Bubblewrap have no sandbox, so ``evaluate``, native
``refine`` and adoption refuse there by design. This wrapper runs the *unchanged*
``harness`` command inside the image defined by ``harness/project/Dockerfile`` (Ubuntu
24.04, system Bubblewrap and prlimit, root-owned Claude Code and Codex CLI installs).
``harness-docker build`` builds it locally from the installed Harness and
``make docker-build`` from a checkout (see ``docker_image``). The project, task,
configuration and candidate are bind-mounted at their real absolute paths, so run
identities, which bind the canonical project path, are the same as on a Linux host. The
container is a Linux host substitute, not a sandbox: Bubblewrap inside it remains the
execution boundary.

The wrapper runs nothing but the container engine. It never pulls a Harness image and
refuses one that does not contain the Harness it belongs to, never adds
``--privileged``, passes credentials only by variable name and only to ``doctor`` and
``refine``, mounts the project read-only unless the command adopts or restores, and
keeps the container off the network except for ``login`` and a model-calling
``refine``. Its exit status is the inner ``harness`` exit status.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .. import __version__
from . import docker_image
from .errors import HarnessError

ENGINE = "docker"
IMAGE = f"harness:{__version__}"
STATE_VOLUME = "harness-state"
# The container account's default state root (created in the image with mode 0700, so
# a named volume mounted there inherits the ownership and mode on first use). The
# account is `workspace`, never `harness`: /home/harness is the sandbox's private home.
CONTAINER_STATE_ROOT = "/home/workspace/.local/state/harness"
# What an unprivileged Bubblewrap needs inside Docker and nothing more: an unmasked
# /proc for its private proc mount (systempaths) and no seccomp filter on the namespace
# syscalls. Capabilities stay dropped and new privileges are refused. ``--privileged``
# is never used. The Makefile's DOCKER_RUN_FLAGS must stay identical (a test checks).
RUN_FLAGS: tuple[str, ...] = (
    "--rm",
    "--init",
    "--pull",
    "never",
    "--cap-drop",
    "ALL",
    "--security-opt",
    "no-new-privileges",
    "--security-opt",
    "seccomp=unconfined",
    "--security-opt",
    "systempaths=unconfined",
    "--pids-limit",
    "4096",
)
PROVIDER_CREDENTIALS = (
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
)
# Subscription sign-ins live in a named volume owned by the container account: the
# Claude token file that `harness login claude` writes and Codex's own CODEX_HOME.
# Nothing credential-shaped crosses through the environment or `docker inspect`.
AUTH_VOLUME = "harness-auth"
CONTAINER_AUTH_DIR = "/home/workspace/.harness-auth"
# The same shape run_config accepts for native.credential_env.
_OPERATOR_CREDENTIAL = re.compile(r"HARNESS_[A-Z0-9_]{1,40}_API_KEY")
CREDENTIAL_COMMANDS = frozenset({"doctor", "refine"})
# login talks to the vendor's sign-in service and needs the network and a terminal.
NETWORK_COMMANDS = frozenset({"login"})
# Commands whose project path comes from a run or adoption record, not the argv.
RECORD_COMMANDS = frozenset({"diff", "adopt", "rollback", "recover"})
WRITING_COMMANDS = frozenset({"adopt", "rollback", "recover"})
PATH_OPTIONS = (
    "--project",
    "--task-file",
    "--config",
    "--candidate-dir",
    "--output",
    "--state-dir",
)
USAGE = (
    "usage: harness-docker [--image IMAGE] [--engine ENGINE] [--state-volume NAME] "
    "[--auth-volume NAME] [--mount DIR[:ro]]... [--show] HARNESS_ARGUMENTS...\n"
    "       harness-docker [--image IMAGE] [--engine ENGINE] [--show] build [--json]"
)
HELP = f"""{USAGE}

Run the unchanged `harness` command inside the Linux workspace image (INSTALL.md in
the Harness documentation has the details). `harness-docker build` builds that image
locally from this installed Harness, after checking every installed file against its
RECORD; in a Harness checkout
`make docker-build` builds it from `dist/`. Rebuild it after every upgrade: an image
that does not contain this Harness is refused, and none is ever pulled.
Options before the harness command (or before `build`):
  --image IMAGE        image to run (default {IMAGE}; env HARNESS_DOCKER_IMAGE)
  --engine ENGINE      docker-compatible CLI (default {ENGINE}; env HARNESS_DOCKER_ENGINE)
  --state-volume NAME  named volume for the state root (default {STATE_VOLUME};
                       env HARNESS_DOCKER_STATE_VOLUME); --state-dir or
                       HARNESS_STATE_DIR mounts that host directory instead
  --auth-volume NAME   named volume holding subscription sign-ins (default
                       {AUTH_VOLUME}; env HARNESS_DOCKER_AUTH_VOLUME); fill it with
                       `harness-docker login claude|codex`
  --mount DIR[:ro]     bind-mount an additional host directory at the same path,
                       read-write unless :ro; diff (:ro suffices), adopt, rollback and
                       recover need the live project this way, because their run or
                       adoption record holds its path
  --show               print the engine command instead of running it (for build,
                       its temporary context is removed again)
Extra `docker run` arguments: env HARNESS_DOCKER_RUN_ARGS (never --privileged).
"""


@dataclass(frozen=True)
class Options:
    image: str = IMAGE
    engine: str = ENGINE
    state_volume: str = STATE_VOLUME
    auth_volume: str = AUTH_VOLUME
    mounts: tuple[tuple[Path, bool], ...] = ()
    show: bool = False


@dataclass(frozen=True)
class Mount:
    source: str
    target: str
    writable: bool

    @property
    def spec(self) -> str:
        return f"{self.source}:{self.target}" + ("" if self.writable else ":ro")


def host_path(raw: str) -> Path:
    """A canonical absolute host path that can be bind-mounted at the same path."""
    if not isinstance(raw, str) or not raw or any(c in raw for c in ("\x00", "\n", "\r")):
        raise HarnessError("Paths passed to harness-docker must be nonempty single-line strings.")
    path = Path(os.path.realpath(os.path.abspath(os.path.expanduser(raw))))
    if ":" in str(path):
        raise HarnessError(f"harness-docker cannot bind-mount a path containing ':': {path}")
    if path == Path("/"):
        raise HarnessError("harness-docker refuses to mount the host root directory.")
    return path


def split_arguments(
    arguments: Sequence[str], environ: Mapping[str, str]
) -> tuple[Options, list[str]]:
    """Separate the wrapper's own leading options from the harness argv."""
    values = {
        "image": environ.get("HARNESS_DOCKER_IMAGE") or IMAGE,
        "engine": environ.get("HARNESS_DOCKER_ENGINE") or ENGINE,
        "state_volume": environ.get("HARNESS_DOCKER_STATE_VOLUME") or STATE_VOLUME,
        "auth_volume": environ.get("HARNESS_DOCKER_AUTH_VOLUME") or AUTH_VOLUME,
    }
    mounts: list[tuple[Path, bool]] = []
    show = False
    rest = list(arguments)
    while rest:
        token = rest[0]
        name, equals, inline = token.partition("=")
        if name == "--":
            rest.pop(0)
            break
        if name == "--show":
            show = True
            rest.pop(0)
            continue
        if name not in ("--image", "--engine", "--state-volume", "--auth-volume", "--mount"):
            break
        rest.pop(0)
        if equals:
            value = inline
        else:
            if not rest:
                raise HarnessError(f"{name} requires a value. {USAGE}")
            value = rest.pop(0)
        if not value:
            raise HarnessError(f"{name} requires a nonempty value.")
        if name == "--mount":
            writable = not value.endswith(":ro")
            mounts.append((host_path(value[: -len(":ro")] if not writable else value), writable))
        else:
            values[name.lstrip("-").replace("-", "_")] = value
    for key, value in values.items():
        if any(c.isspace() for c in value):
            raise HarnessError(f"--{key.replace('_', '-')} must not contain whitespace.")
    return (
        Options(
            image=values["image"],
            engine=values["engine"],
            state_volume=values["state_volume"],
            auth_volume=values["auth_volume"],
            mounts=tuple(mounts),
            show=show,
        ),
        rest,
    )


def rewrite_paths(arguments: Sequence[str]) -> list[str]:
    """Replace every path option value with its canonical absolute host path."""
    result: list[str] = []
    index = 0
    while index < len(arguments):
        token = arguments[index]
        name, equals, inline = token.partition("=")
        if name in PATH_OPTIONS:
            if equals:
                result.append(f"{name}={host_path(inline)}")
            else:
                if index + 1 >= len(arguments):
                    raise HarnessError(f"{name} requires a path.")
                index += 1
                result.extend((name, str(host_path(arguments[index]))))
        else:
            result.append(token)
        index += 1
    return result


def _existing_directory(path: Path, role: str) -> Path:
    if not path.is_dir():
        raise HarnessError(f"The {role} directory does not exist on this host: {path}")
    return path


def plan_mounts(
    parsed: argparse.Namespace, options: Options, environ: Mapping[str, str]
) -> tuple[list[Mount], list[str]]:
    """Bind mounts at identical paths plus the environment names to pass through."""
    command = parsed.command
    requested: dict[Path, bool] = {}

    def add(path: Path, writable: bool) -> None:
        requested[path] = requested.get(path, False) or writable

    project = getattr(parsed, "project", None)
    if project is not None:
        add(_existing_directory(Path(project), "project"), False)
    for attribute in ("task_file", "config"):
        value = getattr(parsed, attribute, None)
        if value is not None:
            add(_existing_directory(Path(value).parent, attribute.replace("_", " ")), False)
    candidate = getattr(parsed, "candidate_dir", None)
    if candidate is not None:
        add(_existing_directory(Path(candidate), "candidate"), False)
    output = getattr(parsed, "output", None)
    if output is not None:
        add(_existing_directory(Path(output).parent, "output"), True)
    for path, writable in options.mounts:
        add(_existing_directory(path, "--mount"), writable)
    if command in RECORD_COMMANDS and not options.mounts:
        raise HarnessError(
            f"harness {command} reads the live project, whose path comes from the run or "
            "adoption record rather than the command line; pass --mount /absolute/project"
            + (":ro" if command not in WRITING_COMMANDS else "")
            + " before the command so harness-docker can mount it."
        )
    if command in WRITING_COMMANDS and not any(writable for _, writable in options.mounts):
        raise HarnessError(
            f"harness {command} writes the live project; pass --mount /absolute/project "
            "(without :ro) before the command so harness-docker can mount it read-write."
        )
    environment: list[str] = []
    state_mount: Mount | None = None
    state_dir = getattr(parsed, "state_dir", None)
    if state_dir is not None:
        add(_existing_directory(Path(state_dir), "state"), True)
    elif environ.get("HARNESS_STATE_DIR"):
        add(_existing_directory(host_path(environ["HARNESS_STATE_DIR"]), "HARNESS_STATE_DIR"), True)
        environment.append("HARNESS_STATE_DIR")
    else:
        state_mount = Mount(options.state_volume, CONTAINER_STATE_ROOT, True)
    # Parent-first; a path already covered by an ancestor with at least the same access
    # needs no mount of its own, so nested read-write mounts stay possible.
    kept: list[tuple[Path, bool]] = []
    for path, writable in sorted(requested.items(), key=lambda item: len(item[0].parts)):
        covering = [entry for entry in kept if path.is_relative_to(entry[0])]
        if covering and any(entry[1] or not writable for entry in covering):
            continue
        kept.append((path, writable))
    mounts = [Mount(str(path), str(path), writable) for path, writable in kept]
    if state_mount is not None:
        mounts.append(state_mount)
    mounts.append(Mount(options.auth_volume, CONTAINER_AUTH_DIR, True))
    if command in CREDENTIAL_COMMANDS:
        environment.extend(name for name in PROVIDER_CREDENTIALS if environ.get(name))
        environment.extend(
            sorted(
                name
                for name in environ
                if _OPERATOR_CREDENTIAL.fullmatch(name) and environ.get(name)
            )
        )
    return mounts, environment


def network_flags(parsed: argparse.Namespace) -> list[str]:
    """Only a model-calling refine (gateway to provider) and login need the network."""
    if parsed.command in NETWORK_COMMANDS:
        return []
    if parsed.command == "refine" and getattr(parsed, "allow_model_calls", False):
        return []
    return ["--network", "none"]


def build_command(
    arguments: Sequence[str], environ: Mapping[str, str], *, tty: bool
) -> tuple[Options, list[str]]:
    """The complete engine command for ``arguments``; nothing is executed."""
    from . import cli as harness_cli

    options, harness_argv = split_arguments(arguments, environ)
    if not harness_argv:
        raise HarnessError(USAGE)
    harness_argv = rewrite_paths(harness_argv)
    parsed = harness_cli.make_parser().parse_args(harness_argv)
    mounts, environment = plan_mounts(parsed, options, environ)
    extra = shlex.split(environ.get("HARNESS_DOCKER_RUN_ARGS", ""))
    if "--privileged" in extra:
        raise HarnessError("HARNESS_DOCKER_RUN_ARGS must not contain --privileged.")
    command = [options.engine, "run", *RUN_FLAGS, "-i"]
    if tty:
        command.append("-t")
    command.extend(network_flags(parsed))
    # The auth volume is where the gateway (and login) find subscription sign-ins;
    # HARNESS_DOCKER=1 makes next steps name harness-docker, the command the user types.
    command.extend(
        (
            "-e",
            f"HARNESS_AUTH_DIR={CONTAINER_AUTH_DIR}",
            "-e",
            f"CODEX_HOME={CONTAINER_AUTH_DIR}/codex",
            "-e",
            "HARNESS_DOCKER=1",
        )
    )
    for name in environment:
        command.extend(("-e", name))
    for mount in mounts:
        command.extend(("-v", mount.spec))
    command.extend(extra)
    command.extend((options.image, "harness", *harness_argv))
    return options, command


def _engine(name: str) -> str:
    engine = shutil.which(name)
    if engine is None:
        raise HarnessError(
            f"The container engine {name!r} is not on PATH. Install Docker Desktop (macOS) "
            "or Docker Engine, or name a compatible CLI with HARNESS_DOCKER_ENGINE.",
            "unsupported_environment",
        )
    return engine


def build_image(options: Options, arguments: Sequence[str]) -> int:
    """``harness-docker build``: the runtime image from this installed Harness, built
    locally with BuildKit (``TARGETARCH`` selects the Codex binary). The build downloads
    the digest-pinned base image, the Dockerfile frontend, Ubuntu's packages and the two
    pinned host CLIs; Harness itself comes only from this installation. Nothing is pushed."""
    as_json = list(arguments) == ["--json"]
    if arguments and not as_json:
        raise HarnessError(f"harness-docker build takes only --json.\n{USAGE}")
    if options.mounts:
        raise HarnessError("harness-docker build mounts nothing; --mount is for harness commands.")
    if os.getuid() == 0:
        raise HarnessError(
            "Build the image as the non-root account that runs harness-docker; Harness "
            "refuses root.",
            "unsupported_environment",
        )
    with tempfile.TemporaryDirectory(prefix="harness-image-") as temporary:
        context = Path(temporary)
        digest = docker_image.stage_context(context)
        command = docker_image.build_command(
            options.engine, options.image, context, digest, uid=os.getuid(), gid=os.getgid()
        )
        if options.show:
            print("DOCKER_BUILDKIT=1 " + shlex.join(command))
            return 0
        command[0] = _engine(options.engine)
        # BuildKit is the default from Docker Engine 23; 20.10 to 22 need it requested.
        # With --json, stdout carries only the result; the build log goes to stderr.
        status = subprocess.call(
            command,
            stdout=sys.stderr if as_json else None,
            env={**os.environ, "DOCKER_BUILDKIT": "1"},
        )
    if status != 0:
        raise HarnessError(
            f"{options.engine} build exited with status {status}; {options.image} was not built.",
            "execution_failed",
        )
    if as_json:
        result = {
            "command": "build",
            "image": options.image,
            "version": __version__,
            "content_digest": digest,
            "published": False,
        }
        print(json.dumps(result, indent=2))
    else:
        print(
            f"Built {options.image} locally from the installed Harness {__version__} "
            f"({digest}). Nothing was published."
        )
    return 0


def _report(error: HarnessError, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps({"version": __version__, "error": error.to_dict()}, indent=2))
    else:
        print(f"harness-docker: {error}", file=sys.stderr)


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    environment = os.environ if environ is None else environ
    if arguments and arguments[0] in ("-h", "--help"):
        print(HELP, end="")
        return 0
    try:
        options, rest = split_arguments(arguments, environment)
        if rest[:1] == ["build"]:
            return build_image(options, rest[1:])
        options, command = build_command(
            arguments, environment, tty=sys.stdin.isatty() and sys.stdout.isatty()
        )
        if options.show:
            print(shlex.join(command))
            return 0
        engine = _engine(options.engine)
        docker_image.check_image(
            options.image,
            docker_image.image_labels(engine, options.image),
            docker_image.running_digest(),
        )
        command[0] = engine
        return subprocess.call(command)
    except HarnessError as exc:
        _report(exc, as_json="--json" in arguments)
        return exc.exit_code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
