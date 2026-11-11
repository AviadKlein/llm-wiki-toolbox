"""Tests for ``assets status`` (git fixture), ``images status`` and the lazy CLI."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.cli import main


def run(*argv: str) -> tuple[int, dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(list(argv))
    return code, json.loads(out.getvalue())


class VaultCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / "SCHEMA.md").write_text("# s\n", encoding="utf-8")
        for folder in ("raw/assets/automated", "raw/images", "pages/person"):
            (self.root / folder).mkdir(parents=True)

    def tearDown(self) -> None:
        self.temp.cleanup()


class TestAssetsStatus(VaultCase):
    def test_splits_uncommitted_assets_into_ingested_and_pending(self) -> None:
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(self.root)]
        subprocess.run([*git, "init", "-q"], check=True)
        (self.root / "raw" / "assets" / "old.md").write_text("x", encoding="utf-8")
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "init"], check=True)
        for name in ("done (1).md", "todo.md", "automated/meet.md", "automated/_ledger.json", "automated/_ledger.abc123.json"):
            (self.root / "raw" / "assets" / name).write_text("x", encoding="utf-8")
        (self.root / "pages" / "person" / "p.md").write_text(
            '---\nsources:\n  - "raw/assets/done (1).md"\n  - raw/assets/automated/meet.md\n  - raw/assets/old.md\n---\n', encoding="utf-8")
        code, report = run("assets", "status", "--vault", str(self.root), "--json")
        self.assertEqual(code, 0)
        self.assertEqual(report, {"ingested": ["automated/meet.md", "done (1).md"], "pending": ["todo.md"]})


class TestImagesStatus(VaultCase):
    def test_counts_duplicates_and_trashes_unreferenced(self) -> None:
        images = self.root / "raw" / "images"
        for name, data in (("a.png", b"1"), ("b copy.png", b"1"), ("c.png", b"2")):
            (images / name).write_bytes(data)
        (self.root / "pages" / "person" / "p.md").write_text("![a](../../raw/images/a.png) ![b](b%20copy.png)", encoding="utf-8")
        code, report = run("images", "status", "--vault", str(self.root), "--json")
        self.assertEqual(code, 0)
        self.assertEqual((report["images"], report["redundant_copies"], report["unreferenced"]), (3, 1, ["raw/images/c.png"]))
        code, report = run("images", "status", "--vault", str(self.root), "--json", "--trash")
        self.assertFalse((images / "c.png").exists())
        self.assertTrue((self.root / report["trashed"][0]).is_file())


class TestLazyCli(unittest.TestCase):
    def test_trace_does_not_import_other_groups(self) -> None:
        code = ("import sys; from llm_wiki_toolbox.cli import build_parser; build_parser('trace'); "
                "print(sorted(m for m in sys.modules if m.startswith('llm_wiki_toolbox.') and "
                "m.split('.')[1] in ('prep', 'gmail', 'assets', 'images')))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), "[]")
