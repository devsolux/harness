"""Offline contracts for the portable plugin and its detached installation."""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "harness"


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)


class PluginContractTests(unittest.TestCase):
    def test_portable_manifest_against_pinned_official_schema(self):
        schema_path = ROOT / "tests/fixtures/agent-plugin-1.0.0.schema.json"
        source = _json(ROOT / "tests/fixtures/agent-plugin-1.0.0.schema.source.json")
        schema_bytes = schema_path.read_bytes()
        self.assertEqual(hashlib.sha256(schema_bytes).hexdigest(), source["sha256"])
        self.assertEqual(len(schema_bytes), source["bytes"])
        schema = _json(schema_path)
        manifest = _json(PLUGIN / "plugin.json")
        self.assertEqual(source["source_url"], manifest["$schema"])
        self.assertEqual(schema["$id"], manifest["$schema"])
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(manifest)

    def test_catalogs_resolve_to_one_contained_payload(self):
        claude = _json(ROOT / ".claude-plugin/marketplace.json")
        codex = _json(ROOT / ".agents/plugins/marketplace.json")
        self.assertEqual(claude["name"], "devsolux-harness")
        self.assertEqual(codex["name"], claude["name"])
        self.assertTrue(claude["description"])
        self.assertTrue(claude["owner"]["name"])
        self.assertEqual(len(claude["plugins"]), 1)
        self.assertEqual(len(codex["plugins"]), 1)
        codex_entry = codex["plugins"][0]
        self.assertEqual(codex_entry["source"]["source"], "local")
        self.assertEqual(
            codex_entry["policy"],
            {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
        )
        self.assertEqual(codex_entry["category"], "Productivity")
        for entry, source in (
            (claude["plugins"][0], claude["plugins"][0]["source"]),
            (codex_entry, codex_entry["source"]["path"]),
        ):
            self.assertEqual(entry["name"], "harness")
            self.assertTrue(source.startswith("./"))
            self.assertNotIn("..", Path(source).parts)
            self.assertEqual((ROOT / source).resolve(), PLUGIN.resolve())
            self.assertTrue((ROOT / source).is_dir())
            self.assertNotIn("version", entry, "plugin.json is the version authority")

    def test_manifests_match_runtime_identity_and_license(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["name"], "harness")
        self.assertEqual(project["version"], "1.0.0")
        portable = _json(PLUGIN / "plugin.json")
        claude = _json(PLUGIN / ".claude-plugin/plugin.json")
        for manifest in (portable, claude):
            self.assertEqual(manifest["name"], project["name"])
            self.assertEqual(manifest["version"], project["version"])
            self.assertEqual(manifest["license"], project["license"])
            # The source repository is private; users reach the public plugin repository.
            self.assertEqual(manifest["repository"], "https://github.com/devsolux/harness-plugin")
            self.assertTrue(manifest["description"])
            self.assertTrue(manifest["author"]["name"])
        self.assertEqual(claude["displayName"], "Harness")
        self.assertEqual(
            portable["$schema"],
            "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        )

    def test_detached_payload_preserves_license(self):
        self.assertEqual((PLUGIN / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())

    def test_payload_has_no_automatic_code_or_compatibility_overlay(self):
        allowed_top_level = {
            "plugin.json",
            ".claude-plugin",
            "skills",
            "references",
            "LICENSE",
            "README.md",
            "README.DE.md",
            "README.TR.md",
            "assets",
        }
        self.assertLessEqual({path.name for path in PLUGIN.iterdir()}, allowed_top_level)
        self.assertEqual(
            {path.name for path in (PLUGIN / ".claude-plugin").iterdir()},
            {"plugin.json"},
        )
        for path in PLUGIN.rglob("*"):
            self.assertFalse(path.is_symlink(), f"plugin symlink: {path}")
            self.assertTrue(path.resolve().is_relative_to(PLUGIN.resolve()))
            if path.is_file():
                self.assertTrue(
                    path.name == "LICENSE" or path.suffix in {".md", ".json", ".svg"}
                )
        for manifest in (
            _json(PLUGIN / "plugin.json"),
            _json(PLUGIN / ".claude-plugin/plugin.json"),
        ):
            self.assertTrue(
                {"hooks", "mcpServers", "apps", "agents", "commands"}.isdisjoint(manifest)
            )
        extension = _json(PLUGIN / "plugin.json")["extensions"]["com.openai"]
        # Desktop-only: OpenAI lists the Skills-only plugin for local execution.
        self.assertEqual(
            set(extension),
            {"onboardingSkill", "requires_local_executor", "interface", "publication"},
        )
        self.assertIs(extension["requires_local_executor"], True)
        self.assertTrue(
            {"hooks", "apps", "mcpServers"}.isdisjoint(extension),
            "OpenAI's public directory refuses hooks and app references",
        )

    def test_shared_skills_have_portable_frontmatter(self):
        skills = PLUGIN / "skills"
        self.assertEqual({path.name for path in skills.iterdir()}, {"setup", "refine", "review"})
        for folder in skills.iterdir():
            with self.subTest(skill=folder.name):
                text = (folder / "SKILL.md").read_text(encoding="utf-8")
                match = re.match(r"\A---\n(.*?)\n---\n(.+)\Z", text, re.DOTALL)
                self.assertIsNotNone(match)
                fields = dict(line.split(": ", 1) for line in match.group(1).splitlines())
                self.assertEqual(set(fields), {"name", "description"})
                self.assertEqual(fields["name"], folder.name)
                self.assertLessEqual(len(fields["description"]), 1024)
                self.assertGreater(len(fields["description"]), 20)
                self.assertIn("harness ", match.group(2))
                self.assertNotIn("../../harness/", text)

    def test_onboarding_and_references_resolve_from_detached_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            copied = Path(temporary) / "cache/devsolux-harness/harness/1.0.0"
            shutil.copytree(PLUGIN, copied)
            portable = _json(copied / "plugin.json")
            onboarding = portable["extensions"]["com.openai"]["onboardingSkill"]
            self.assertTrue(onboarding.startswith("./"))
            self.assertNotIn("..", Path(onboarding).parts)
            self.assertEqual((copied / onboarding).resolve(), copied / "skills/setup/SKILL.md")
            self.assertTrue((copied / onboarding).is_file())
            for document in copied.rglob("*.md"):
                text = document.read_text(encoding="utf-8")
                for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text):
                    if target.startswith(("https://", "http://", "#")):
                        continue
                    resolved = (document.parent / target.split("#", 1)[0]).resolve()
                    self.assertTrue(resolved.is_relative_to(copied), target)
                    self.assertTrue(resolved.is_file(), target)

    @unittest.skipUnless(shutil.which("claude"), "Claude Code is not installed")
    def test_native_claude_strict_validation_when_available(self):
        for target in (PLUGIN, ROOT):
            with self.subTest(target=target):
                result = subprocess.run(
                    ["claude", "plugin", "validate", str(target), "--strict"],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
