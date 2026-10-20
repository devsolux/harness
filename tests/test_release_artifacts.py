"""The release builder's reproducible sdist: identical contents give identical bytes.

Two archives with the same members but the metadata a real `python -m build` varies
(member times and order, the building account, modes, the gzip header's name and
time) must normalize to the same bytes, keep every name, content and executable bit,
and stay unchanged when normalized again.
"""

from __future__ import annotations

import gzip
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_release  # noqa: E402

FILES = {
    "harness-1.0.0/PKG-INFO": b"Metadata-Version: 2.4\nName: harness\n",
    "harness-1.0.0/harness/__init__.py": b"__version__ = '1.0.0'\n",
    "harness-1.0.0/scripts/run.sh": b"#!/bin/sh\nexit 0\n",
}
DIRECTORIES = ("harness-1.0.0", "harness-1.0.0/harness", "harness-1.0.0/scripts")


def write_sdist(path: Path, *, mtime: float, owner: tuple, reverse: bool, header_time: int) -> None:
    uid, gid, uname, gname = owner
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name in sorted(DIRECTORIES, reverse=reverse):
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE
            info.mode, info.mtime = 0o775, mtime + 0.25
            info.uid, info.gid, info.uname, info.gname = uid, gid, uname, gname
            archive.addfile(info)
        for name in sorted(FILES, reverse=reverse):
            info = tarfile.TarInfo(name)
            info.size = len(FILES[name])
            info.mode = 0o775 if name.endswith(".sh") else 0o664
            info.mtime = mtime
            info.uid, info.gid, info.uname, info.gname = uid, gid, uname, gname
            archive.addfile(info, io.BytesIO(FILES[name]))
    packed = io.BytesIO()
    with gzip.GzipFile(filename="harness-1.0.0.tar", mode="wb", fileobj=packed, mtime=header_time) as out:
        out.write(raw.getvalue())
    path.write_bytes(packed.getvalue())


class ReproducibleSdistTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.first = self.root / "first.tar.gz"
        self.second = self.root / "second.tar.gz"
        write_sdist(self.first, mtime=1792495066.34, owner=(501, 20, "maintainer", "staff"),
                    reverse=False, header_time=1792495066)
        write_sdist(self.second, mtime=1792496816.04, owner=(1001, 1001, "runner", "docker"),
                    reverse=True, header_time=1792496816)

    def test_identical_contents_normalize_to_identical_bytes(self):
        self.assertNotEqual(self.first.read_bytes(), self.second.read_bytes())
        first = build_release.normalized_sdist(self.first)
        self.assertEqual(first, build_release.normalized_sdist(self.second))
        # A normalized sdist is a fixed point, which `make verify-dist` checks.
        normalized = self.root / "normalized.tar.gz"
        normalized.write_bytes(first)
        self.assertEqual(build_release.normalized_sdist(normalized), first)

    def test_contents_and_executable_bits_are_kept_and_metadata_fixed(self):
        normalized = self.root / "normalized.tar.gz"
        normalized.write_bytes(build_release.normalized_sdist(self.first, 1234567890))
        raw = normalized.read_bytes()
        self.assertEqual(int.from_bytes(raw[4:8], "little"), 0)  # gzip header time
        self.assertFalse(raw[3] & 0x08)  # no file name in the gzip header
        with tarfile.open(normalized) as archive:
            members = archive.getmembers()
            self.assertEqual([m.name for m in members], sorted([*FILES, *DIRECTORIES]))
            for member in members:
                self.assertEqual((member.mtime, member.uid, member.gid), (1234567890, 0, 0))
                self.assertEqual((member.uname, member.gname), ("", ""))
                if member.isdir():
                    self.assertEqual(member.mode, 0o755)
                    continue
                handle = archive.extractfile(member)
                assert handle is not None
                self.assertEqual(handle.read(), FILES[member.name])
                self.assertEqual(member.mode, 0o755 if member.name.endswith(".sh") else 0o644)

    def test_links_and_special_members_are_refused(self):
        linked = self.root / "linked.tar.gz"
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as archive:
            info = tarfile.TarInfo("harness-1.0.0/link")
            info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            archive.addfile(info)
        linked.write_bytes(gzip.compress(raw.getvalue()))
        with self.assertRaisesRegex(ValueError, "only files and directories"):
            build_release.normalized_sdist(linked)

    def test_the_distribution_record_stays_outside_the_sdist(self):
        # The record names the sdist's own checksum, so it cannot be one of its members;
        # `make verify-dist` writes it and `make check` compares it with SHA256SUMS.
        self.assertIn("exclude evidence/distribution.json", (ROOT / "MANIFEST.in").read_text())
        makefile = (ROOT / "Makefile").read_text()
        self.assertIn("--evidence evidence/distribution.json", makefile)
        self.assertEqual(build_release.SOURCE_DATE_EPOCH, 1792368000)
        # The source zip packs the record, so `make release` writes it first; otherwise
        # every release would zip the previous record and a second run would differ.
        release = makefile.split("\nrelease:\n", 1)[1].split("\n\n", 1)[0]
        steps = [line.split("$(MAKE) ", 1)[1] for line in release.splitlines() if "$(MAKE) " in line]
        self.assertLess(steps.index("verify-dist"), steps.index("source"))
        self.assertLess(steps.index("dist"), steps.index("verify-dist"))


if __name__ == "__main__":
    unittest.main()
