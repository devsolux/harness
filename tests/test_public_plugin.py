"""The public plugin repository and its release assets, written outside the checkout.

The source repository stays private. `make public-plugin` writes the tree of the public
repository (both catalogs, the plugin payload, a README, the LICENSE) and the release
assets (the verified wheel and a SHA256SUMS naming it). Nothing is published here.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_plugin  # noqa: E402
import public_plugin  # noqa: E402
import validate_skill  # noqa: E402

PUBLIC = "https://github.com/devsolux/harness-plugin"
WHEEL = "harness-1.0.0-py3-none-any.whl"


def quietly(function, *arguments):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        status = function(*arguments)
    return status, output.getvalue()


def tree(root: Path) -> set[str]:
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


class PublicRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = Path(tempfile.mkdtemp(prefix="harness-public-")).resolve()
        self.addCleanup(shutil.rmtree, self.temporary, True)
        self.destination = self.temporary / "harness-plugin"

    def export(self):
        return quietly(build_plugin.export_public_repository, self.destination)

    def test_export_writes_exactly_the_public_tree(self):
        status, output = self.export()
        self.assertEqual(status, 0)
        expected = {
            *build_plugin.CATALOGS,
            *(f"plugins/harness/{name}" for name in validate_skill.PAYLOAD),
            "README.md",
            "LICENSE",
            ".gitignore",
        }
        self.assertEqual(tree(self.destination), expected)
        self.assertEqual(
            (self.destination / "README.md").read_bytes(), build_plugin.PUBLIC_README.read_bytes()
        )
        for name in validate_skill.PAYLOAD:
            self.assertEqual(
                (self.destination / "plugins/harness" / name).read_bytes(),
                (build_plugin.PLUGIN / name).read_bytes(),
            )
        self.assertEqual((self.destination / ".gitignore").read_text(), ".DS_Store\n")
        self.assertIn(f"{len(expected)} files, {len(expected)} changed", output)

    def test_catalogs_in_the_export_resolve_to_the_exported_plugin(self):
        self.export()
        claude = json.loads((self.destination / ".claude-plugin/marketplace.json").read_text())
        codex = json.loads((self.destination / ".agents/plugins/marketplace.json").read_text())
        plugin = (self.destination / "plugins/harness").resolve()
        self.assertEqual((self.destination / claude["plugins"][0]["source"]).resolve(), plugin)
        self.assertEqual(
            (self.destination / codex["plugins"][0]["source"]["path"]).resolve(), plugin
        )
        for manifest in ("plugin.json", ".claude-plugin/plugin.json"):
            self.assertEqual(json.loads((plugin / manifest).read_text())["repository"], PUBLIC)

    def test_reexport_into_a_git_checkout_keeps_git_and_changes_nothing(self):
        self.export()
        (self.destination / ".git").mkdir()
        (self.destination / ".git/HEAD").write_text("ref: refs/heads/main\n")
        (self.destination / "plugins/harness/.DS_Store").write_bytes(b"\0")
        status, output = self.export()
        self.assertEqual(status, 0)
        self.assertIn("0 changed", output)
        self.assertEqual((self.destination / ".git/HEAD").read_text(), "ref: refs/heads/main\n")

    def test_foreign_entries_are_refused_before_any_file_changes(self):
        self.export()
        readme = self.destination / "plugins/harness/README.md"
        readme.write_text("edited\n")
        (self.destination / "notes.txt").write_text("scratch\n")
        (self.destination / "plugins/harness/extra").mkdir()
        with self.assertRaises(SystemExit) as raised:
            self.export()
        self.assertIn("notes.txt", str(raised.exception))
        self.assertIn("plugins/harness/extra/", str(raised.exception))
        self.assertEqual(readme.read_text(), "edited\n")

    def test_a_symlink_in_the_tree_is_refused(self):
        self.export()
        (self.destination / "plugins/harness/LINK.md").symlink_to(self.temporary)
        with self.assertRaises(SystemExit):
            self.export()

    def test_destinations_inside_the_checkout_are_refused(self):
        with self.assertRaises(SystemExit):
            build_plugin.export_public_repository(ROOT / "harness-plugin")
        with self.assertRaises(SystemExit):
            build_plugin.release_assets(ROOT / "dist")

    def test_relative_links_resolve_inside_the_export(self):
        self.export()
        for document in self.destination.rglob("*.md"):
            text = document.read_text(encoding="utf-8")
            for target in re.findall(r"\[[^\]]*\]\(([^)\s]+)\)", text):
                if target.startswith(("https://", "http://", "#")):
                    continue
                resolved = (document.parent / target.split("#", 1)[0]).resolve()
                self.assertTrue(resolved.is_relative_to(self.destination), (document, target))
                self.assertTrue(resolved.exists(), (document, target))

    def test_plugin_readme_meets_the_directory_minimum_and_names_every_download(self):
        text = (build_plugin.PLUGIN / "README.md").read_text(encoding="utf-8")
        prose = re.sub(r"```.*?```", "", text, flags=re.S)
        self.assertGreaterEqual(len(prose.split()), 40)
        self.assertIn(PUBLIC, text)
        setup = (build_plugin.PLUGIN / "references/runtime-setup.md").read_text(encoding="utf-8")
        for host in set(re.findall(r"https://([^/\s]+)/", setup)):
            self.assertIn(host, text, f"runtime setup fetches from {host}; the README must say so")

    @unittest.skipUnless(shutil.which("claude"), "Claude Code is not installed")
    def test_native_claude_strict_validation_of_the_export_when_available(self):
        self.export()
        for target in (self.destination, self.destination / "plugins/harness"):
            with self.subTest(target=target):
                result = subprocess.run(
                    ["claude", "plugin", "validate", str(target), "--strict"],
                    cwd=self.temporary,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


LANGUAGES = ("README.md", "README.DE.md", "README.TR.md")


class PluginReadmeTests(unittest.TestCase):
    """The plugin README in English, German and Turkish states the same facts."""

    def shape(self, name: str) -> dict:
        text = (build_plugin.PLUGIN / name).read_text(encoding="utf-8")
        prose = re.sub(r"```.*?```", "", text, flags=re.S)
        lines = prose.splitlines()
        return {
            "headings": [line.split(" ", 1)[0] for line in lines if line.startswith("#")],
            "code blocks": re.findall(r"```.*?```", text, re.S),
            "inline code": sorted(re.findall(r"`([^`\n]+)`", prose)),
            "table rows": sum(1 for line in lines if line.startswith("|")),
            "list items": sum(1 for line in lines if re.match(r"(-|\d+\.) ", line)),
            "urls": sorted(url.rstrip(".,;:") for url in re.findall(r"https://[^\s)]+", prose)),
        }

    def test_the_three_languages_state_the_same_facts(self):
        english = self.shape("README.md")
        for name in LANGUAGES[1:]:
            with self.subTest(name):
                self.assertEqual(self.shape(name), english)

    def test_each_language_links_the_other_two(self):
        for name in LANGUAGES:
            text = (build_plugin.PLUGIN / name).read_text(encoding="utf-8")
            links = set(re.findall(r"\]\((README(?:\.[A-Z]{2})?\.md)\)", text))
            self.assertEqual(links, set(LANGUAGES) - {name}, name)


class OpenAIListingTests(unittest.TestCase):
    """make check refuses a desktop-only listing OpenAI's directory would reject."""

    def setUp(self):
        manifest = json.loads((build_plugin.PLUGIN / "plugin.json").read_text())
        self.listing = manifest["extensions"]["com.openai"]

    def changed(self, edit) -> dict:
        listing = json.loads(json.dumps(self.listing))
        edit(listing)
        return listing

    def test_the_shipped_listing_passes(self):
        validate_skill._check_openai_listing(self.listing)

    def test_listings_the_directory_would_reject_are_refused(self):
        cases = {
            "no local executor": lambda data: data.pop("requires_local_executor"),
            "long subtitle": lambda data: data["interface"].update(shortDescription="x" * 31),
            "long name": lambda data: data["interface"].update(displayName="x" * 31),
            "four prompts": lambda data: data["interface"]["defaultPrompt"].append("More"),
            "plain http": lambda data: data["interface"].update(websiteURL="http://example.com"),
            "icon outside assets": lambda data: data["interface"].update(logo="./LICENSE"),
            "escaping icon": lambda data: data["interface"].update(logo="./assets/../../x.svg"),
        }
        for name, edit in cases.items():
            with self.subTest(name), self.assertRaises(validate_skill.CheckFailure):
                validate_skill._check_openai_listing(self.changed(edit))

    def test_a_non_square_icon_is_refused(self):
        temporary = Path(tempfile.mkdtemp(prefix="harness-icon-")).resolve()
        self.addCleanup(shutil.rmtree, temporary, True)
        shutil.copytree(build_plugin.PLUGIN / "assets", temporary / "assets")
        (temporary / "assets/logo.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 256"></svg>\n'
        )
        with patch.object(validate_skill, "PLUGIN", temporary):
            with self.assertRaises(validate_skill.CheckFailure):
                validate_skill._check_openai_listing(self.listing)


class ReleaseAssetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = Path(tempfile.mkdtemp(prefix="harness-release-")).resolve()
        self.addCleanup(shutil.rmtree, self.temporary, True)
        self.dist = self.temporary / "dist"
        self.dist.mkdir()
        self.content = b"PK synthetic wheel\n"
        (self.dist / WHEEL).write_bytes(self.content)
        self.digest = hashlib.sha256(self.content).hexdigest()
        self.sums = self.temporary / "SHA256SUMS"
        self.record = self.temporary / "distribution.json"
        self.destination = self.temporary / "release"

    def record_digests(self, sums: str, verified: str) -> None:
        self.sums.write_text(
            f"{sums}  dist/{WHEEL}\n{'0' * 64}  dist/harness-1.0.0.tar.gz\n"
        )
        self.record.write_text(json.dumps({"artifacts": {f"dist/{WHEEL}": verified}}))

    def assets(self):
        with (
            patch.object(build_plugin, "DIST", self.dist),
            patch.object(build_plugin, "SUMS", self.sums),
            patch.object(build_plugin, "DISTRIBUTION", self.record),
        ):
            return quietly(build_plugin.release_assets, self.destination)

    def test_the_recorded_wheel_and_a_checksum_naming_it_are_written(self):
        self.record_digests(self.digest, self.digest)
        status, output = self.assets()
        self.assertEqual(status, 0)
        self.assertEqual(tree(self.destination), {WHEEL, "SHA256SUMS"})
        self.assertEqual((self.destination / WHEEL).read_bytes(), self.content)
        self.assertEqual(
            (self.destination / "SHA256SUMS").read_text(), f"{self.digest}  {WHEEL}\n"
        )
        self.assertIn(self.digest, output)

    def test_a_wheel_that_either_record_disagrees_with_is_refused(self):
        for sums, verified in ((self.digest, "f" * 64), ("f" * 64, self.digest)):
            with self.subTest(sums=sums[:4], verified=verified[:4]):
                self.record_digests(sums, verified)
                with self.assertRaises(SystemExit):
                    self.assets()
                self.assertFalse(self.destination.exists())

    def test_a_missing_wheel_is_refused(self):
        self.record_digests(self.digest, self.digest)
        (self.dist / WHEEL).unlink()
        with self.assertRaises(SystemExit) as raised:
            self.assets()
        self.assertIn("make release", str(raised.exception))


SOURCE = "a" * 40
# Git without the user's configuration (signing, hooks, templates) and with a fixed identity.
GIT_ENVIRONMENT = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def git(cwd: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class PublishTests(unittest.TestCase):
    """The public repository changes only by fast-forward pushes of the export."""

    def setUp(self):
        environment = patch.dict(os.environ, GIT_ENVIRONMENT)
        environment.start()
        self.addCleanup(environment.stop)
        self.temporary = Path(tempfile.mkdtemp(prefix="harness-publish-")).resolve()
        self.addCleanup(shutil.rmtree, self.temporary, True)
        self.origin = self.temporary / "origin.git"
        git(self.temporary, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        self.public = self.temporary / "harness-plugin"
        quietly(build_plugin.export_public_repository, self.public)
        git(self.public, "init", "--quiet", "-b", "main")
        git(self.public, "remote", "add", "origin", str(self.origin))
        self.remotes = {str(self.origin)}

    def push(self, **options):
        return quietly(
            lambda: public_plugin.push(
                self.public, remotes=self.remotes, source=SOURCE, **options
            )
        )

    def published(self, *arguments: str) -> str:
        return git(self.origin, *arguments)

    def test_the_first_push_publishes_the_export_with_its_source_commit(self):
        status, _ = self.push()
        self.assertEqual(status, 0)
        message = self.published("log", "-1", "--format=%B", "main")
        self.assertTrue(message.startswith("Harness plugin 1.0.0\n"), message)
        self.assertIn(f"Exported from source commit {SOURCE}.", message)
        files = set(self.published("ls-tree", "-r", "--name-only", "main").splitlines())
        self.assertEqual(files, tree(self.public))
        self.assertIn("plugins/harness/plugin.json", files)

    def test_an_unchanged_tree_pushes_nothing(self):
        self.push()
        status, output = self.push()
        self.assertEqual(status, 0)
        self.assertIn("nothing to push", output)
        self.assertEqual(self.published("rev-list", "--count", "main"), "1")

    def changed_readme(self):
        readme = self.temporary / "README.md"
        readme.write_text("# Older public README\n")
        return patch.object(build_plugin, "PUBLIC_README", readme)

    def test_a_changed_plugin_under_an_unreleased_version_is_pushed(self):
        with self.changed_readme():
            self.push()
        self.push()
        self.assertEqual(self.published("rev-list", "--count", "main"), "2")

    def changed_skill(self):
        payload, _ = quietly(build_plugin._payload)
        older = {**payload, "skills/setup/SKILL.md": payload["skills/setup/SKILL.md"] + b"\nOld\n"}
        return patch.object(build_plugin, "_payload", lambda: older)

    def release_tag(self):
        git(self.public, "tag", "v1.0.0")
        git(self.public, "push", "--quiet", "origin", "v1.0.0")

    def test_a_changed_skill_under_a_released_version_is_refused(self):
        with self.changed_skill():
            self.push()
        self.release_tag()
        with self.assertRaises(public_plugin.PublishError) as raised:
            self.push()
        self.assertIn("raise the version", str(raised.exception))
        self.assertIn("plugins/harness/skills/setup/SKILL.md", str(raised.exception))
        self.assertEqual(self.published("rev-list", "--count", "main"), "1")
        self.assertEqual(git(self.public, "diff", "--cached", "--name-only"), "")

    def test_readmes_under_a_released_version_are_pushed_and_the_tag_stays(self):
        with self.changed_readme():
            self.push()
        self.release_tag()
        tagged = self.published("rev-parse", "v1.0.0")
        status, _ = self.push()
        self.assertEqual(status, 0)
        self.assertEqual(self.published("rev-list", "--count", "main"), "2")
        self.assertEqual(
            self.published("log", "-1", "--format=%s", "main"),
            "Harness plugin 1.0.0: documentation (v1.0.0 unchanged)",
        )
        self.assertEqual(
            self.published("diff", "--name-only", "v1.0.0", "main").splitlines(), ["README.md"]
        )
        self.assertEqual(self.published("rev-parse", "v1.0.0"), tagged)

    def test_a_foreign_origin_is_refused(self):
        self.remotes = {"https://github.com/devsolux/harness-plugin.git"}
        with self.assertRaises(public_plugin.PublishError):
            self.push()
        self.assertEqual(self.published("for-each-ref"), "")

    def test_a_public_checkout_behind_origin_is_refused_never_forced(self):
        self.push()
        other = self.temporary / "other"
        git(self.temporary, "clone", "--quiet", str(self.origin), str(other))
        (other / "NOTES.md").write_text("pushed elsewhere\n")
        git(other, "add", "NOTES.md")
        git(other, "commit", "--quiet", "-m", "elsewhere")
        git(other, "push", "--quiet", "origin", "main")
        remote = self.published("rev-parse", "main")
        with self.assertRaises(public_plugin.PublishError) as raised:
            self.push()
        self.assertIn("pull --ff-only", str(raised.exception))
        self.assertEqual(self.published("rev-parse", "main"), remote)

    def test_the_source_must_be_clean_and_pushed(self):
        source = self.temporary / "source"
        origin = self.temporary / "source.git"
        git(self.temporary, "init", "--quiet", "--bare", "-b", "main", str(origin))
        git(self.temporary, "clone", "--quiet", str(origin), str(source))
        (source / "README.md").write_text("source\n")
        git(source, "add", "README.md")
        git(source, "commit", "--quiet", "-m", "first")
        git(source, "push", "--quiet", "origin", "main")
        self.assertEqual(public_plugin.source_commit(source), git(source, "rev-parse", "HEAD"))
        (source / "scratch.txt").write_text("untracked\n")
        with self.assertRaises(public_plugin.PublishError):
            public_plugin.source_commit(source)
        git(source, "add", "scratch.txt")
        git(source, "commit", "--quiet", "-m", "local only")
        with self.assertRaises(public_plugin.PublishError):
            public_plugin.source_commit(source)

    def assets(self) -> Path:
        dist = self.temporary / "dist"
        dist.mkdir()
        content = b"PK synthetic wheel\n"
        (dist / WHEEL).write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        sums = self.temporary / "SHA256SUMS"
        sums.write_text(f"{digest}  dist/{WHEEL}\n")
        record = self.temporary / "distribution.json"
        record.write_text(json.dumps({"artifacts": {f"dist/{WHEEL}": digest}}))
        for name, value in (("DIST", dist), ("SUMS", sums), ("DISTRIBUTION", record)):
            patcher = patch.object(build_plugin, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return self.temporary / "release"

    def fake_gh(self, alter: bool = False):
        calls = []

        def gh(*arguments):
            calls.append(arguments)
            if arguments[:2] == ("release", "create"):
                self.uploaded = [Path(path) for path in arguments[3:5]]
            elif arguments[:2] == ("release", "download"):
                target = Path(arguments[arguments.index("--dir") + 1])
                for path in self.uploaded:
                    content = path.read_bytes()
                    (target / path.name).write_bytes(content + (b"x" if alter else b""))
            return ""

        return calls, patch.object(public_plugin, "_gh", side_effect=gh)

    def release(self, assets: Path):
        return quietly(
            lambda: public_plugin.release(self.public, assets, remotes=self.remotes)
        )

    def test_a_release_tags_the_pushed_tree_and_verifies_its_assets(self):
        self.push()
        assets = self.assets()
        calls, gh = self.fake_gh()
        with gh:
            status, _ = self.release(assets)
        self.assertEqual(status, 0)
        create = calls[0]
        self.assertEqual(create[:3], ("release", "create", "v1.0.0"))
        self.assertEqual(create[create.index("--target") + 1], self.published("rev-parse", "main"))
        notes = Path(create[create.index("--notes-file") + 1])
        self.assertFalse(notes.exists(), "the notes file lives in a removed temporary directory")
        self.assertEqual(calls[1][:3], ("release", "download", "v1.0.0"))

    def test_release_notes_name_the_install_digest_and_status(self):
        self.push()
        notes = public_plugin.release_notes(
            self.public, "devsolux/harness-plugin", "1.0.0", "f" * 64
        )
        self.assertIn("claude plugin marketplace add https://github.com/devsolux/harness-plugin", notes)
        self.assertIn("f" * 64, notes)
        self.assertIn("## Status\n\nVersion 1.0.0.", notes)

    def test_a_release_whose_downloaded_assets_differ_fails(self):
        self.push()
        assets = self.assets()
        _, gh = self.fake_gh(alter=True)
        with gh, self.assertRaises(public_plugin.PublishError):
            self.release(assets)

    def test_an_existing_tag_is_never_replaced(self):
        self.push()
        git(self.public, "tag", "v1.0.0")
        git(self.public, "push", "--quiet", "origin", "v1.0.0")
        calls, gh = self.fake_gh()
        with gh, self.assertRaises(public_plugin.PublishError) as raised:
            self.release(self.assets())
        self.assertIn("never replaced", str(raised.exception))
        self.assertEqual(calls, [])

    def test_an_unpushed_public_tree_is_not_released(self):
        with self.changed_readme():
            self.push()
        calls, gh = self.fake_gh()
        with gh, self.assertRaises(public_plugin.PublishError) as raised:
            self.release(self.assets())
        self.assertIn("make public-plugin-push", str(raised.exception))
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
