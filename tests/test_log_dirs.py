"""Tests for ``log append`` and ``fm dirs``."""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.log import render_entry, separator
from tests.helpers import git, make_vault


def run(*argv: str, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class TestLog(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = make_vault(Path(self.temp.name), with_git=True)
        git(self.vault, "config", "user.name", "Jane Doe")
        self.log = self.vault / "log.md"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_render_entry(self) -> None:
        block = render_entry(dt.date(2026, 11, 12), "ingest", "  Big  deck ", [("source", "pages/source/x.md\nmore")], "Jane")
        self.assertEqual(block, "## [2026-11-12] ingest | Big deck\n\n- by: Jane\n- source: pages/source/x.md more")

    def test_separator_gives_one_blank_line(self) -> None:
        self.assertEqual([separator(t) for t in ("", "a\n\n", "a\n", "a")], ["", "", "\n", "\n\n"])

    def test_append_creates_log_and_attributes_git_user(self) -> None:
        code, out, _ = run("log", "append", "--vault", str(self.vault), "--op", "ingest", "--title", "Deck",
                           "--item", "source=pages/source/deck.md", "--item", "touched=a.md, b.md", "--date", "2026-11-12")
        self.assertEqual(code, 0)
        self.assertEqual(self.log.read_text(encoding="utf-8"), (
            "# Log\n\n> Append-only chronological record. Newest at the bottom.\n\n"
            "## [2026-11-12] ingest | Deck\n\n- by: Jane Doe\n- source: pages/source/deck.md\n- touched: a.md, b.md\n"))
        run("log", "append", "--vault", str(self.vault), "--stdin", "--date", "2026-11-13",
            stdin=json.dumps({"op": "query", "title": "Q", "items": [["synthesis", "syntheses/q.md"]]}))
        self.assertTrue(self.log.read_text(encoding="utf-8").endswith(
            "- touched: a.md, b.md\n\n## [2026-11-13] query | Q\n\n- by: Jane Doe\n- synthesis: syntheses/q.md\n"))

    def test_bad_input_is_a_usage_error_and_writes_nothing(self) -> None:
        for argv in (("--op", "Ingest!", "--title", "x"), ("--op", "ingest", "--title", "x", "--item", "novalue")):
            code, _, err = run("log", "append", "--vault", str(self.vault), *argv)
            self.assertEqual(code, 2)
            self.assertTrue(err.startswith("ERROR: "))
        self.assertFalse(self.log.exists())

    def test_dry_run_and_empty_by(self) -> None:
        code, out, _ = run("log", "append", "--vault", str(self.vault), "--op", "lint", "--title", "t", "--by", "", "--dry-run",
                           "--date", "2026-01-01")
        self.assertEqual((code, out), (0, "## [2026-01-01] lint | t\n\n"))
        self.assertFalse(self.log.exists())


class TestDirs(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = make_vault(Path(self.temp.name))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_matching_layout_is_ok(self) -> None:
        self.assertEqual(run("fm", "dirs", "--vault", str(self.vault))[:2], (0, "ok: 4 kind folder(s) match\n"))

    def test_missing_orphaned_and_create(self) -> None:
        (self.vault / "pages" / "task").rename(self.vault / "pages" / "Task")
        (self.vault / "pages" / "misc").mkdir()
        code, out, _ = run("fm", "dirs", "--json", "--vault", str(self.vault))
        report = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(report["missing"], ["pages/task"])
        self.assertEqual(report["orphaned"], ["pages/Task", "pages/misc"])
        self.assertEqual(report["case_clashes"], ["pages/Task / pages/task"])
        (self.vault / "pages" / "Task").rename(self.vault / "pages" / "tmp-gone")
        code, out, _ = run("fm", "dirs", "--create", "--json", "--vault", str(self.vault))
        report = json.loads(out)
        self.assertEqual((report["created"], report["missing"]), (["pages/task"], []))
        self.assertTrue((self.vault / "pages" / "task").is_dir())
