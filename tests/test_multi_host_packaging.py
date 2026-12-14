"""Contracts for artifacts and discovery configuration derived from the shared Skills."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from scripts import build_plugin, validate_skill

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/harness"


class HostPackageTests(unittest.TestCase):
    def setUp(self):
        self.payload = {path: (PLUGIN / path).read_bytes() for path in validate_skill.PAYLOAD}

    def test_antigravity_manifest_shares_identity_and_bundled_assets(self):
        archive = build_plugin.antigravity_payload(self.payload)
        canonical = json.loads(self.payload["plugin.json"])
        adapter = json.loads(archive["plugin.json"])
        validate_skill.check_manifest_schema(adapter, "antigravity-plugin-v1")
        for field in ("name", "version", "description", "author", "repository", "license"):
            self.assertEqual(adapter[field], canonical[field])
        self.assertIn(adapter["logo"].removeprefix("./"), archive)
        self.assertEqual(set(archive), set(self.payload) - {".claude-plugin/plugin.json"})
        for path in set(archive) - {"plugin.json"}:
            self.assertEqual(archive[path], self.payload[path], path)

    def test_antigravity_rejects_an_unapproved_component_field(self):
        adapter = build_plugin.antigravity_manifest(json.loads(self.payload["plugin.json"]))
        adapter["hooks"] = {}
        with self.assertRaises(validate_skill.CheckFailure):
            validate_skill.check_manifest_schema(adapter, "antigravity-plugin-v1")

    def test_deepseek_workspace_preserves_every_skill_and_setup_reference(self):
        archive = build_plugin.dsh_workspace_payload(self.payload)
        files = {
            ".dsh/skills/setup/SKILL.md",
            ".dsh/skills/refine/SKILL.md",
            ".dsh/skills/review/SKILL.md",
            ".dsh/references/runtime-setup.md",
            "LICENSE",
        }
        self.assertEqual(set(archive), files)
        for path in files:
            self.assertEqual(archive[path], self.payload[path.removeprefix(".dsh/")])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for path, content in archive.items():
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            skill = root / ".dsh/skills/setup/SKILL.md"
            target = (skill.parent / "../../references/runtime-setup.md").resolve()
            self.assertTrue(target.is_relative_to(root))
            self.assertEqual(target.read_bytes(), self.payload["references/runtime-setup.md"])
        for path in archive:
            self.assertNotIn("..", PurePosixPath(path).parts)
            self.assertFalse(PurePosixPath(path).is_absolute())

    def test_manifest_validation_rejects_drift(self):
        mutations = (
            ("plugins/harness/.claude-plugin/plugin.json", lambda d: d.update(description="Drift")),
            ("plugins/harness/.claude-plugin/plugin.json", lambda d: d.update(hooks={})),
            ("plugins/harness/plugin.json", lambda d: d["extensions"]["com.openai"].update(mcpServers={})),
            (".claude-plugin/marketplace.json", lambda d: d["plugins"].append(d["plugins"][0])),
            (".claude-plugin/marketplace.json", lambda d: d["plugins"][0].update(source="./")),
            (".claude-plugin/marketplace.json", lambda d: d["plugins"][0].update(mcpServers={})),
            (".agents/plugins/marketplace.json", lambda d: d.update(name="drift")),
            (".agents/plugins/marketplace.json", lambda d: d["plugins"][0].update(policy={})),
        )
        read_json = validate_skill._json
        for relative, edit in mutations:
            with self.subTest(relative=relative, edit=edit):
                def read_mutated(path):
                    data = read_json(path)
                    if path == ROOT / relative:
                        edit(data)
                    return data

                with patch.object(validate_skill, "_json", side_effect=read_mutated):
                    with self.assertRaises(validate_skill.CheckFailure):
                        validate_skill.check_plugin_manifests()


class WorkspaceAdapterTests(unittest.TestCase):
    def test_workspace_guards_reject_foreign_setting_and_workflow(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in (".vscode", ".windsurf", "plugins"):
                shutil.copytree(ROOT / name, root / name)
            with (
                patch.object(validate_skill, "ROOT", root),
                patch.object(validate_skill, "PLUGIN", root / "plugins/harness"),
            ):
                validate_skill.check_workspace_adapters()
                settings = root / ".vscode/settings.json"
                original = settings.read_text()
                data = json.loads(original)
                data["other.setting"] = True
                settings.write_text(json.dumps(data))
                with self.assertRaisesRegex(validate_skill.CheckFailure, "VS Code"):
                    validate_skill.check_workspace_adapters()
                settings.write_text(original)
                workflow = root / ".windsurf/workflows/setup.md"
                workflow.write_text(workflow.read_text().replace("/setup/", "/review/"))
                with self.assertRaisesRegex(validate_skill.CheckFailure, "workflow setup"):
                    validate_skill.check_workspace_adapters()

    def test_readme_guard_rejects_an_out_of_order_host(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("README.md", "README.DE.md", "README.TR.md"):
                shutil.copyfile(ROOT / name, root / name)
            with patch.object(validate_skill, "ROOT", root):
                validate_skill.check_installation_order()
                readme = root / "README.TR.md"
                original = readme.read_text()
                readme.write_text(original.replace("### Codex CLI", "### Antigravity CLI", 1))
                with self.assertRaisesRegex(validate_skill.CheckFailure, "README.TR.md"):
                    validate_skill.check_installation_order()
                readme.write_text(original.replace("copilot plugin list", "copilot plugin remove harness"))
                with self.assertRaisesRegex(validate_skill.CheckFailure, "commands differ"):
                    validate_skill.check_installation_order()
