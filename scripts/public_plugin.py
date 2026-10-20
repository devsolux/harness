#!/usr/bin/env python3
"""Publish the plugin to the public repository devsolux/harness-plugin, one release at a time.

The source repository stays private. The public repository changes only with a
release the maintainer asked for, never with an ordinary commit:

  public_plugin.py create DIR      create the public GitHub repository once, then push
  public_plugin.py push DIR        commit the exported tree as "Harness plugin VERSION",
                                   naming the private commit it came from, and push main
                                   fast-forward only
  public_plugin.py release DIR --assets ASSETS
                                   create tag and GitHub Release vVERSION with the
                                   verified wheel and its SHA256SUMS, then download both
                                   and compare them byte for byte

Each step refuses rather than guesses: a dirty or unpushed source checkout, a foreign
origin, a public checkout that is not at origin/main, a changed Skill, manifest,
reference or icon under a version that is already released (its READMEs alone may
change, in a documentation commit that leaves the tag where it is), an existing tag. Nothing here force-pushes, moves or deletes a
tag, replaces a release or edits release-status.json.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_plugin  # noqa: E402

REPOSITORY = "devsolux/harness-plugin"
DESCRIPTION = "Harness plugin for Claude Code and Codex: marketplace, Skills and runtime releases"
TOPICS = "claude-code,codex,agent-plugins,coding-agents"
# The only files a push may change under a released version: they describe the plugin
# without changing what it runs. Skills, manifests, references and icons need a new one.
DOCUMENTATION = frozenset(
    {
        "README.md",
        "plugins/harness/README.md",
        "plugins/harness/README.DE.md",
        "plugins/harness/README.TR.md",
    }
)


class PublishError(Exception):
    pass


def _git(cwd: Path, *arguments: str, input: str | None = None) -> str:
    result = subprocess.run(
        ["git", *arguments], cwd=cwd, input=input, capture_output=True, text=True, timeout=300
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-800:]
        raise PublishError(f"git {' '.join(arguments[:2])} failed: {detail}")
    return result.stdout.strip()


def _succeeds(cwd: Path, *argv: str) -> bool:
    return subprocess.run(argv, cwd=cwd, capture_output=True, timeout=300).returncode == 0


def _gh(*arguments: str) -> str:
    if shutil.which("gh") is None:
        raise PublishError("the GitHub CLI (gh) is required")
    result = subprocess.run(
        ["gh", *arguments], cwd=ROOT, capture_output=True, text=True, timeout=600
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-800:]
        raise PublishError(f"gh {' '.join(arguments[:2])} failed: {detail}")
    return result.stdout.strip()


def _remotes(repository: str) -> set[str]:
    return {
        f"https://github.com/{repository}",
        f"https://github.com/{repository}.git",
        f"git@github.com:{repository}.git",
    }


def source_commit(root: Path = ROOT) -> str:
    """The clean, pushed private commit that the public tree is exported from."""
    if _git(root, "status", "--porcelain"):
        raise PublishError("the source checkout has uncommitted changes; run make github-push first")
    _git(root, "fetch", "--quiet", "origin", "main")
    head = _git(root, "rev-parse", "HEAD")
    if head != _git(root, "rev-parse", "FETCH_HEAD"):
        raise PublishError("the source checkout is not at origin/main; run make github-push first")
    return head


def _checkout(directory: Path, repository: str, remotes: set[str] | None) -> Path:
    directory = Path(os.path.abspath(directory))
    if not (directory / ".git").is_dir():
        raise PublishError(
            f"{directory} is not a Git checkout of {repository}; run make public-plugin-create once"
        )
    origin = _git(directory, "remote", "get-url", "origin")
    if origin not in (remotes or _remotes(repository)):
        raise PublishError(f"{directory} pushes to {origin}, not to {repository}")
    if _git(directory, "symbolic-ref", "--short", "HEAD") != "main":
        raise PublishError(f"{directory} is not on main")
    return directory


def _at_origin(directory: Path) -> bool:
    """Whether origin has main; refuses a local main that is not exactly origin's."""
    if not _git(directory, "ls-remote", "--heads", "origin", "main"):
        return False
    _git(directory, "fetch", "--quiet", "origin", "main")
    if not _succeeds(directory, "git", "rev-parse", "--verify", "--quiet", "HEAD") or _git(
        directory, "rev-parse", "HEAD"
    ) != _git(directory, "rev-parse", "FETCH_HEAD"):
        raise PublishError(
            f"{directory} is not at origin/main; update it with git pull --ff-only first"
        )
    return True


def _released(directory: Path, tag: str) -> bool:
    return bool(_git(directory, "ls-remote", "--tags", "origin", f"refs/tags/{tag}"))


def _files(directory: Path) -> dict[Path, bytes]:
    return {
        path: path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(directory).parts
    }


def _export(directory: Path) -> list[str]:
    """Export the public tree into directory; return the files that changed."""
    before = _files(directory) if directory.exists() else {}
    build_plugin.export_public_repository(directory)
    return sorted(
        path.relative_to(directory).as_posix()
        for path, content in _files(directory).items()
        if before.get(path) != content
    )


def push(
    directory: Path,
    repository: str = REPOSITORY,
    *,
    remotes: set[str] | None = None,
    source: str | None = None,
    message_file: Path | None = None,
) -> int:
    commit = source or source_commit()
    directory = _checkout(directory, repository, remotes)
    published = _at_origin(directory)
    version = build_plugin.version()
    _export(directory)
    _git(directory, "add", "-A")
    if _succeeds(directory, "git", "diff", "--cached", "--quiet"):
        if published:
            print(f"{repository} already holds the plugin {version}; nothing to push")
            return 0
    else:
        tag = f"v{version}"
        title = f"Harness plugin {version}"
        if _released(directory, tag):
            changed = _git(directory, "diff", "--cached", "--name-only").splitlines()
            functional = sorted(path for path in changed if path not in DOCUMENTATION)
            if functional:
                _git(directory, "reset", "--quiet")
                raise PublishError(
                    f"{tag} is already released and {functional[:5]} changed; raise the "
                    "version (pyproject.toml, make build, make release) for the next release"
                )
            # The READMEs describe the released plugin without changing it; the tag stays.
            title += f": documentation ({tag} unchanged)"
        message = f"{title}\n\nExported from source commit {commit}.\n"
        if message_file is not None:
            message += "\n" + message_file.read_text(encoding="utf-8")
        _git(directory, "commit", "--quiet", "-F", "-", input=message)
    _git(directory, "push", "--quiet", "-u", "origin", "main")
    head = _git(directory, "rev-parse", "HEAD")
    print(f"pushed {repository} main at {head} (plugin {version}, source {commit})")
    return 0


def create(
    directory: Path,
    repository: str = REPOSITORY,
    *,
    source: str | None = None,
    message_file: Path | None = None,
) -> int:
    """Create the public repository once: public, issues on, wiki off; then push."""
    commit = source or source_commit()
    _gh("auth", "status")
    directory = Path(os.path.abspath(directory))
    if (directory / ".git").exists():
        raise PublishError(f"{directory} is already a Git checkout; use make public-plugin-push")
    if _succeeds(ROOT, "gh", "repo", "view", repository, "--json", "name"):
        raise PublishError(f"{repository} already exists; use make public-plugin-push")
    _export(directory)
    _git(directory, "init", "--quiet", "-b", "main")
    # Public commits carry the account's GitHub noreply address, not a personal one.
    account = json.loads(_gh("api", "user"))
    _git(
        directory,
        "config",
        "user.email",
        f"{account['id']}+{account['login']}@users.noreply.github.com",
    )
    _gh("repo", "create", repository, "--public", "--description", DESCRIPTION, "--disable-wiki")
    _gh("repo", "edit", repository, "--add-topic", TOPICS)
    _git(directory, "remote", "add", "origin", f"https://github.com/{repository}.git")
    print(f"created https://github.com/{repository}")
    return push(directory, repository, source=commit, message_file=message_file)


def _status(readme: str) -> str:
    match = re.search(r"^## Status\n\n(.*?)(?=\n## |\Z)", readme, re.S | re.M)
    return " ".join(match[1].split()) if match else ""


def release_notes(directory: Path, repository: str, version: str, digest: str) -> str:
    plugin = directory / "plugins" / "harness"
    manifest = json.loads((plugin / "plugin.json").read_text(encoding="utf-8"))
    summary = manifest["extensions"]["com.openai"]["publication"]["release_notes"]
    wheel = f"harness-{version}-py3-none-any.whl"
    return (
        f"{summary}\n\n"
        "## Install the plugin\n\n"
        "```bash\n"
        f"claude plugin marketplace add https://github.com/{repository}\n"
        "claude plugin install harness@devsolux-harness\n"
        f"codex plugin marketplace add {repository}\n"
        "codex plugin add harness@devsolux-harness\n"
        "```\n\n"
        "## Install the runtime\n\n"
        "Download both assets into an empty directory, then (on macOS use "
        "`shasum -a 256 -c SHA256SUMS`):\n\n"
        "```bash\n"
        "sha256sum -c SHA256SUMS\n"
        f"uv tool install --python 3.12 ./{wheel}\n"
        "```\n\n"
        f"`{wheel}` SHA-256: `{digest}`\n\n"
        f"## Status\n\n{_status((plugin / 'README.md').read_text(encoding='utf-8'))}\n"
    )


def release(
    directory: Path,
    assets: Path,
    repository: str = REPOSITORY,
    *,
    remotes: set[str] | None = None,
) -> int:
    """Tag and release the pushed public tree with the verified wheel; never replace one."""
    version = build_plugin.version()
    tag = f"v{version}"
    directory = _checkout(directory, repository, remotes)
    if not _at_origin(directory):
        raise PublishError(f"{repository} has no main yet; run make public-plugin-push first")
    changed = _export(directory)
    if changed or _git(directory, "status", "--porcelain"):
        raise PublishError(
            f"the public tree differs from the export ({changed[:5]}); "
            "run make public-plugin-push first"
        )
    if _released(directory, tag):
        raise PublishError(f"{tag} already exists; a release is never replaced")
    head = _git(directory, "rev-parse", "HEAD")
    build_plugin.release_assets(assets)
    wheel = Path(os.path.abspath(assets)) / f"harness-{version}-py3-none-any.whl"
    sums = wheel.with_name("SHA256SUMS")
    digest = sums.read_text(encoding="utf-8").split()[0]
    with tempfile.TemporaryDirectory(prefix="harness-release-") as temporary:
        notes = Path(temporary) / "notes.md"
        notes.write_text(release_notes(directory, repository, version, digest), encoding="utf-8")
        _gh(
            "release", "create", tag, str(wheel), str(sums), "--repo", repository,
            "--target", head, "--title", f"Harness {version}", "--notes-file", str(notes),
        )
        downloaded = Path(temporary) / "downloaded"
        downloaded.mkdir()
        _gh("release", "download", tag, "--repo", repository, "--dir", str(downloaded))
        names = sorted(path.name for path in downloaded.iterdir())
        if names != sorted([wheel.name, sums.name]) or any(
            (downloaded / path.name).read_bytes() != path.read_bytes() for path in (wheel, sums)
        ):
            raise PublishError(f"the assets of {tag} differ from the verified files: {names}")
    print(f"released {tag} of {repository} at {head}: {wheel.name} sha256={digest}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("action", choices=("create", "push", "release"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--repository", default=REPOSITORY)
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--message-file", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "create":
            return create(args.directory, args.repository, message_file=args.message_file)
        if args.action == "push":
            return push(args.directory, args.repository, message_file=args.message_file)
        if args.assets is None:
            parser.error("release needs --assets")
        return release(args.directory, args.assets, args.repository)
    except PublishError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
