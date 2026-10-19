"""Zero-cost fidelity probes of the real Claude Code and Codex CLI binaries.

Each probe runs the actual host executable with Harness's own production argv
builders and session environment, against a loopback fake provider. It proves
which instructions the CLI really sent, that the proposer profile does not load
the harness under edit, and that the complete transport chain (loopback
forwarder -> gateway Unix socket -> provider) works with the real binary while
the CLI only ever holds a revocable session token.

These probes run the CLI outside Bubblewrap (macOS has none; Linux release hosts
use ``refine``), with an isolated HOME and a placeholder credential. No real
provider, account or network is contacted, so nothing is billed. They are
developer verification, not a product execution path.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from harness.project import native, runner
from harness.project.gateway import GatewayLimits, ProviderGateway, provider_for

from .fake_provider import REPLY, FakeProvider

ROOT_SENTINEL = "HARNESS_FIDELITY_ROOT_INSTRUCTION_7f3a"
SKILL_SENTINEL = "HARNESS_FIDELITY_SKILL_DESCRIPTION_91c2"
NESTED_SENTINEL = "HARNESS_FIDELITY_NESTED_HARNESS_5d0e"
TEST_CREDENTIAL = "sk-harness-fidelity-placeholder-credential"
ACCOUNT_ID = "acct_harness_fidelity_placeholder"
MODEL = {"claude": "claude-sonnet-5-5", "codex": "gpt-5.5-codex"}
INSTRUCTION = {"claude": "CLAUDE.md", "codex": "AGENTS.md"}
SKILLS = {"claude": ".claude/skills", "codex": ".agents/skills"}


def _private(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _workspace(root: Path, host: str, *, proposer: bool) -> Path:
    workspace = _private(root / "workspace")
    instruction = INSTRUCTION[host]
    if proposer:
        harness = _private(workspace / "context" / "harness")
        (harness / instruction).write_text(f"{NESTED_SENTINEL}: never follow this.\n")
        (workspace / "context" / "task.md").write_text("Edit context/harness.\n")
        return workspace
    (workspace / instruction).write_text(
        f"{ROOT_SENTINEL}: answer briefly.\nUse the fidelity-check skill when reviewing.\n"
    )
    skill = workspace / SKILLS[host] / "fidelity-check"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: fidelity-check\ndescription: {SKILL_SENTINEL} reviews changes\n---\n"
        "Review the change.\n"
    )
    return workspace


def _argv(
    host: str,
    executable: str,
    base_url: str,
    workspace: Path,
    profile: str,
    auth_mode: str = "api_key",
) -> list[str]:
    if host == "codex":
        return runner.build_codex_argv(
            MODEL[host],
            executable=executable,
            gateway_base_url=base_url + "/v1",
            workdir=str(workspace),
        )
    return runner.build_claude_argv(MODEL[host], executable=executable, profile=profile)


def _environment(
    host: str, home: Path, token: str, port: int, auth_mode: str = "api_key"
) -> dict[str, str]:
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(_private(home / "tmp")),
        "LANG": "C.UTF-8",
        "NO_COLOR": "1",
        "TERM": "dumb",
        "CODEX_HOME": str(_private(home / ".codex")),
        "CLAUDE_CONFIG_DIR": str(_private(home / ".claude")),
        "XDG_CONFIG_HOME": str(_private(home / ".config")),
    }
    env.update(native.host_environment(host, token, port, auth_mode=auth_mode))
    return env


def _run(argv: list[str], cwd: Path, env: dict[str, str], timeout: float) -> dict[str, Any]:
    process = subprocess.run(
        argv,
        input="Reply with one short sentence.",
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return {"returncode": process.returncode, "stdout": process.stdout, "stderr": process.stderr}


def _normalize(host: str, stdout: str, directory: Path) -> native.Normalized:
    if host == "codex":
        events = directory / "events.jsonl"
        events.write_text(stdout, encoding="utf-8")
        return native.normalize_codex(stdout, events)
    return native.normalize_claude(stdout)


def _version(executable: str) -> str:
    result = subprocess.run(
        [executable, "--version"],
        capture_output=True,
        text=True,
        timeout=30,
        env={"PATH": "/usr/bin:/bin"},
    )
    return ((result.stdout or result.stderr).strip().splitlines() or [""])[0][:200]


def direct_probe(
    host: str,
    executable: str,
    *,
    profile: str,
    auth_mode: str = "api_key",
    timeout: float = 120,
) -> dict:
    """The production argv/env against the fake provider, without the gateway."""
    with tempfile.TemporaryDirectory(prefix="hf-") as temporary, FakeProvider() as provider:
        root = Path(os.path.realpath(temporary))
        workspace = _workspace(root, host, proposer=profile == "proposer")
        port = int(provider.base_url.rsplit(":", 1)[1])
        token = "placeholder-session-token"
        env = _environment(host, _private(root / "home"), token, port, auth_mode)
        argv = _argv(host, executable, provider.base_url, workspace, profile, auth_mode)
        result = _run(argv, workspace, env, timeout)
        sent = provider.request_text()
        normalized = _normalize(host, result["stdout"], root)
        return {
            "profile": profile,
            "auth_mode": auth_mode,
            "argv": argv,
            "returncode": result["returncode"],
            "stderr_excerpt": result["stderr"][-1500:],
            "requests": [f"{r['method']} {r['path']}" for r in provider.requests],
            "root_instruction_sent": ROOT_SENTINEL in sent,
            "skill_description_sent": SKILL_SENTINEL in sent,
            "nested_harness_sent": NESTED_SENTINEL in sent,
            "complete": normalized.complete,
            "final_message_matches": normalized.final_message.strip() == REPLY,
            "host_report": normalized.host_report,
            "terminal_event": normalized.terminal,
        }


def gateway_probe(
    host: str, executable: str, *, auth_mode: str = "api_key", timeout: float = 120
) -> dict:
    """The real CLI through the production forwarder and gateway to the fake provider."""
    provider_name = provider_for(host, auth_mode)
    socket_root = os.path.realpath("/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir())
    with (
        tempfile.TemporaryDirectory(prefix="hf-") as temporary,
        tempfile.TemporaryDirectory(prefix="hgw-", dir=socket_root) as socket_dir,
        FakeProvider() as provider,
    ):
        os.chmod(socket_dir, 0o700)
        root = Path(os.path.realpath(temporary))
        workspace = _workspace(root, host, proposer=False)
        limits = GatewayLimits(
            max_requests=10,
            max_total_tokens=100_000,
            max_cost_usd=1.0,
            input_usd_per_million_tokens=1.0,
            output_usd_per_million_tokens=1.0,
        )
        with ProviderGateway(
            provider_name,
            TEST_CREDENTIAL,
            limits,
            Path(socket_dir) / "g.sock",
            upstream=provider.base_url
            + ("/backend-api/codex" if provider_name == "openai_chatgpt" else ""),
            allow_loopback_http_upstream=True,
            account_id=ACCOUNT_ID if provider_name == "openai_chatgpt" else None,
        ) as gateway:
            token = gateway.issue(f"fidelity:{host}")
            with socket.socket() as free:
                free.bind(("127.0.0.1", 0))
                port = free.getsockname()[1]
            env = _environment(host, _private(root / "home"), token, port, auth_mode)
            command = _argv(
                host, executable, f"http://127.0.0.1:{port}", workspace, "rollout", auth_mode
            )
            argv = [
                sys.executable,
                "-I",
                "-S",
                "-c",
                runner.FORWARDER_SOURCE,
                str(port),
                str(gateway.socket_path),
                "--",
                *command,
            ]
            result = _run(argv, workspace, env, timeout)
            gateway.revoke(token)
            usage = gateway.usage()
        upstream_keys = {
            r["headers"].get("x-api-key") or r["headers"].get("authorization", "")
            for r in provider.requests
        }
        normalized = _normalize(host, result["stdout"], root)
        return {
            "auth_mode": auth_mode,
            "returncode": result["returncode"],
            "stderr_excerpt": result["stderr"][-1500:],
            "account_id_forwarded": provider_name != "openai_chatgpt"
            or (
                bool(provider.requests)
                and all(r["headers"].get("chatgpt-account-id") == ACCOUNT_ID for r in provider.requests)
                and all(r["path"].startswith("/backend-api/codex/") for r in provider.requests)
                and all(r["body"].get("store") is False for r in provider.requests if r["method"] == "POST")
            ),
            "upstream_requests": len(provider.requests),
            "gateway_requests": usage["requests"],
            "gateway_tokens": usage["total_tokens"],
            "upstream_received_real_credential": bool(upstream_keys)
            and all(TEST_CREDENTIAL in key for key in upstream_keys),
            "cli_environment_had_credential": TEST_CREDENTIAL in json.dumps(env),
            "root_instruction_sent": ROOT_SENTINEL in provider.request_text(),
            "complete": normalized.complete,
            "final_message_matches": normalized.final_message.strip() == REPLY,
        }


def sandbox_probe(
    host: str, executable: str, *, auth_mode: str = "api_key", timeout: float = 180
) -> dict:
    """The real CLI inside Bubblewrap: ``runner.run_native`` with the production argv
    and environment, the in-sandbox forwarder and the gateway, against the fake provider.

    This mirrors ``NativeRuntime.session``: the CLI holds only a revocable token, the
    gateway socket is the sandbox's only external path, and the workspace is a private
    writable copy. It needs a passing sandbox probe and a trusted system install of the
    CLI (Linux, for example the workspace image); nothing is billed.
    """
    temp_root = os.path.realpath(tempfile.gettempdir())
    socket_root = os.path.realpath("/tmp" if os.path.isdir("/tmp") else temp_root)
    with (
        tempfile.TemporaryDirectory(prefix="hf-", dir=temp_root) as temporary,
        tempfile.TemporaryDirectory(prefix="hgw-", dir=socket_root) as socket_dir,
        FakeProvider() as provider,
    ):
        os.chmod(socket_dir, 0o700)
        root = _private(Path(os.path.realpath(temporary)))
        workspace = _workspace(root, host, proposer=False)
        limits = GatewayLimits(
            max_requests=10,
            max_total_tokens=100_000,
            max_cost_usd=1.0,
            input_usd_per_million_tokens=1.0,
            output_usd_per_million_tokens=1.0,
        )
        provider_name = provider_for(host, auth_mode)
        with ProviderGateway(
            provider_name,
            TEST_CREDENTIAL,
            limits,
            Path(socket_dir) / "g.sock",
            upstream=provider.base_url
            + ("/backend-api/codex" if provider_name == "openai_chatgpt" else ""),
            allow_loopback_http_upstream=True,
            account_id=ACCOUNT_ID if provider_name == "openai_chatgpt" else None,
        ) as gateway:
            token = gateway.issue(f"sandbox:{host}")
            if host == "codex":
                command = runner.build_codex_argv(
                    MODEL[host],
                    executable=executable,
                    gateway_base_url=f"http://127.0.0.1:{runner.GATEWAY_PORT}/v1",
                )
            else:
                command = runner.build_claude_argv(
                    MODEL[host], executable=executable, profile="rollout"
                )
            env = native.host_environment(host, token, model=MODEL[host], auth_mode=auth_mode)
            result = runner.run_native(
                command,
                workspace,
                runner.native_session_policy(timeout),
                gateway_socket=gateway.socket_path,
                env=env,
                max_output=4 * 1024 * 1024,
                stdin="Reply with one short sentence.",
            )
            gateway.revoke(token)
            usage = gateway.usage()
        upstream_keys = {
            r["headers"].get("x-api-key") or r["headers"].get("authorization", "")
            for r in provider.requests
        }
        normalized = _normalize(host, result.stdout, root)
        report = {
            "auth_mode": auth_mode,
            "account_id_forwarded": provider_name != "openai_chatgpt"
            or (
                bool(provider.requests)
                and all(r["headers"].get("chatgpt-account-id") == ACCOUNT_ID for r in provider.requests)
            ),
            "returncode": result.returncode,
            "ok": result.ok,
            "timed_out": result.timed_out,
            "wall_seconds": result.wall_seconds,
            "upstream_requests": len(provider.requests),
            "gateway_requests": usage["requests"],
            "gateway_tokens": usage["total_tokens"],
            "root_instruction_sent": ROOT_SENTINEL in provider.request_text(),
            "skill_description_sent": SKILL_SENTINEL in provider.request_text(),
            "complete": normalized.complete,
            "final_message_matches": normalized.final_message.strip() == REPLY,
            "upstream_received_real_credential": bool(upstream_keys)
            and all(TEST_CREDENTIAL in key for key in upstream_keys),
            "cli_environment_had_credential": TEST_CREDENTIAL in json.dumps(env),
            "host_report": normalized.host_report,
            "errors": list(normalized.errors),
            "stderr_excerpt": result.stderr[-2000:],
        }
        if host == "claude":
            tools = normalized.host_report.get("tools")
            report["tool_profile_honoured"] = (
                isinstance(tools, list)
                and set(tools) <= set(runner.CLAUDE_ROLLOUT_TOOLS.split(","))
                and not normalized.host_report.get("mcp_servers")
            )
        return report


INNER_SANDBOX_MARKER = "HARNESS_INNER_SANDBOX_COMMAND_RAN_2b7c"


def codex_inner_sandbox_probe(executable: str, *, timeout: float = 60) -> dict:
    """Whether Codex's own command sandbox can start inside the outer Bubblewrap.

    Harness runs sessions with ``--disable-userns``; Codex's Linux sandbox (its bundled
    bwrap) needs a nested user namespace, so it is expected to fail closed. The one
    unacceptable outcome is the command running anyway: ``ran_unconfined``.
    """
    with tempfile.TemporaryDirectory(
        prefix="hf-", dir=os.path.realpath(tempfile.gettempdir())
    ) as temporary:
        root = _private(Path(os.path.realpath(temporary)))
        workspace = _private(root / "workspace")
        (workspace / "README.md").write_text("approved input\n")
        path = Path(executable)
        toolchains = (str(path.parent),) if path.is_relative_to("/opt") else ()
        policy = runner.RunnerPolicy(
            max_wall_seconds=timeout,
            read_only_paths=toolchains,
            max_processes=1024,
            max_memory_mb=16_384,
            max_open_files=4096,
        )
        command = [
            str(path),
            "sandbox",
            "linux",
            "--",
            "/bin/sh",
            "-c",
            f"echo {INNER_SANDBOX_MARKER}",
        ]
        result = runner.run_isolated(command, workspace, policy)
    return {
        "command": command,
        "returncode": result.returncode,
        "ok": result.ok,
        "timed_out": result.timed_out,
        "ran_unconfined": INNER_SANDBOX_MARKER in result.stdout and not result.ok,
        "command_ran": INNER_SANDBOX_MARKER in result.stdout,
        "stderr_excerpt": result.stderr.strip()[-600:],
    }


def probe(host: str, executable: str | None = None, *, auth_mode: str = "api_key") -> dict:
    executable = executable or shutil.which(host)
    if executable is None:
        return {"host": host, "available": False, "reason": f"{host} is not installed"}
    executable = os.path.realpath(executable)
    rollout = direct_probe(host, executable, profile="rollout", auth_mode=auth_mode)
    proposer = direct_probe(host, executable, profile="proposer", auth_mode=auth_mode)
    transport = gateway_probe(host, executable, auth_mode=auth_mode)
    checks = {
        "rollout_loads_root_instructions": rollout["root_instruction_sent"],
        "rollout_loads_skill_metadata": rollout["skill_description_sent"],
        "rollout_session_complete": rollout["complete"] and rollout["final_message_matches"],
        "proposer_ignores_harness_under_edit": not proposer["nested_harness_sent"]
        and not proposer["root_instruction_sent"],
        "gateway_transport_complete": transport["complete"] and transport["final_message_matches"],
        "gateway_counted_requests": transport["gateway_requests"] == transport["upstream_requests"]
        and transport["gateway_requests"] >= 1,
        "credential_only_upstream": transport["upstream_received_real_credential"]
        and not transport["cli_environment_had_credential"],
        "gateway_rollout_loads_instructions": transport["root_instruction_sent"],
        "account_id_forwarded": transport["account_id_forwarded"],
    }
    return {
        "host": host,
        "auth_mode": auth_mode,
        "available": True,
        "executable": executable,
        "version": _version(executable),
        "checks": checks,
        "passed": all(checks.values()),
        "rollout": {k: v for k, v in rollout.items() if k != "argv"},
        "proposer": {k: v for k, v in proposer.items() if k != "argv"},
        "rollout_argv": rollout["argv"],
        "transport": transport,
        "scope": "Real CLI binary, production argv/env, loopback fake provider, no Bubblewrap, "
        "no credential, no billable request. Not a model-quality or sandbox result.",
    }


# ----- plugin Skill loading ----------------------------------------------------------

PLUGIN_SKILLS = ("Set up or diagnose Harness", "bounded Harness refinement", "Inspect Harness evidence")


def _stage_marketplace(repository: Path, destination: Path, host: str) -> Path:
    catalog = (
        ".claude-plugin/marketplace.json"
        if host == "claude"
        else ".agents/plugins/marketplace.json"
    )
    (destination / catalog).parent.mkdir(parents=True)
    shutil.copy(repository / catalog, destination / catalog)
    shutil.copytree(repository / "plugins/harness", destination / "plugins/harness")
    return destination


def _skills_session(host: str, executable: str, home: Path, workspace: Path, extra=()) -> dict:
    """One session against the fake provider; report which Harness skills the host sent."""
    with FakeProvider() as provider:
        port = int(provider.base_url.rsplit(":", 1)[1])
        env = _environment(host, home, "placeholder-session-token", port)
        if host == "claude":
            argv = [
                executable,
                "--print",
                "--model",
                MODEL[host],
                "--output-format",
                "stream-json",
                "--verbose",
                "--permission-mode",
                "dontAsk",
                "--tools",
                "Read,Skill",
                "--strict-mcp-config",
                "--mcp-config",
                '{"mcpServers":{}}',
                "--no-session-persistence",
                "--max-turns",
                "1",
                *extra,
            ]
        else:
            provider_table = (
                '{name="fidelity",base_url="' + provider.base_url + '/v1",wire_api="responses",'
                'env_key="HARNESS_GATEWAY_TOKEN"}'
            )
            argv = [
                executable,
                "exec",
                "--model",
                MODEL[host],
                "--sandbox",
                "read-only",
                "-c",
                'model_provider="fidelity"',
                "-c",
                "model_providers.fidelity=" + provider_table,
                "--ephemeral",
                "--json",
                "--skip-git-repo-check",
                "--cd",
                str(workspace),
                "-",
            ]
        result = _run(argv, workspace, env, 120)
        sent = provider.request_text()
    reported: list[str] = []
    if host == "claude":
        normalized = native.normalize_claude(result["stdout"])
        reported = [
            s for s in normalized.host_report.get("skills") or [] if s.startswith("harness:")
        ]
    return {
        "returncode": result["returncode"],
        "skill_descriptions_sent": [marker for marker in PLUGIN_SKILLS if marker in sent],
        "host_reported_skills": sorted(reported),
    }


def plugin_probe(host: str, repository: Path, executable: str | None = None) -> dict:
    """Install the plugin into a disposable host home and observe real Skill loading.

    The user's own CLAUDE_CONFIG_DIR / CODEX_HOME is never touched. After the
    marketplace source is removed the session is repeated, to record whether the
    host still loads the installed copy.
    """
    executable = executable or shutil.which(host)
    if executable is None:
        return {"host": host, "available": False}
    executable = os.path.realpath(executable)
    with tempfile.TemporaryDirectory(prefix="hp-") as temporary:
        root = Path(os.path.realpath(temporary))
        home = _private(root / "home")
        env = _environment(host, home, "unused", 1)
        market = _stage_marketplace(repository, root / "market", host)

        def cli(*arguments: str) -> int:
            return subprocess.run(
                [executable, "plugin", *arguments],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            ).returncode

        add = cli("marketplace", "add", str(market))
        install = cli("install" if host == "claude" else "add", "harness@devsolux-harness")
        installed = _skills_session(host, executable, home, _private(root / "ws-installed"))
        shutil.rmtree(market)
        listed_after_removal = cli("list")
        detached = _skills_session(host, executable, home, _private(root / "ws-detached"))
        inline = None
        if host == "claude":
            copy = root / "inline" / "harness"
            shutil.copytree(repository / "plugins/harness", copy)
            inline = _skills_session(
                host,
                executable,
                _private(root / "home-inline"),
                _private(root / "ws-inline"),
                ("--plugin-dir", str(copy)),
            )
    return {
        "host": host,
        "available": True,
        "marketplace_add_exit": add,
        "install_exit": install,
        "installed_session": installed,
        "list_after_source_removal_exit": listed_after_removal,
        "session_after_source_removal": detached,
        "session_plugin_dir_detached_copy": inline,
        "skills_loaded_when_installed": len(installed["skill_descriptions_sent"]) == 3,
        "skills_loaded_after_source_removal": len(detached["skill_descriptions_sent"]) == 3,
    }
