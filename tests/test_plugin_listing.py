"""Claude and OpenAI listing contracts for the shared plugin."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_plugin  # noqa: E402
import validate_skill  # noqa: E402

REPOSITORY = "https://github.com/devsolux/harness"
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

    def test_plugin_readme_meets_the_directory_minimum_and_names_every_download(self):
        text = (build_plugin.PLUGIN / "README.md").read_text(encoding="utf-8")
        prose = re.sub(r"```.*?```", "", text, flags=re.S)
        self.assertGreaterEqual(len(prose.split()), 40)
        self.assertIn(REPOSITORY, text)
        setup = (build_plugin.PLUGIN / "references/runtime-setup.md").read_text(encoding="utf-8")
        for host in set(re.findall(r"https://([^/\s]+)/", setup)):
            self.assertIn(host, text, f"runtime setup fetches from {host}; the README must say so")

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
