"""llm-wiki sync end to end: two clones of one wiki, a bare remote, real git."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.skills.installer import HOME_ENV
from llm_wiki_toolbox.userdirs import CONFIG_ENV, STATE_ENV

IDENTITY = {"GIT_AUTHOR_NAME": "Tester", "GIT_COMMITTER_NAME": "Tester",
            "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if out.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed ({out.returncode}):\n{out.stdout}\n{out.stderr}")
    return out.stdout


def cli(cwd: Path, *argv: str) -> tuple[int, dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), mock.patch("pathlib.Path.cwd", return_value=cwd):
        code = main([*argv, "--json"])
    return code, json.loads(out.getvalue())


def write_page(vault: Path, relative: str, title: str, summary: str, body: str, sources: list[str]) -> None:
    (vault / relative).write_text(body, encoding="utf-8")
    payload = json.dumps({"title": title, "summary": summary, "source_type": "article", "sources": sources})
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        assert main(["fm", "set", str(vault / relative), "--json", payload]) == 0, out.getvalue()


class TestSync(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.env = mock.patch.dict(os.environ, {**IDENTITY, HOME_ENV: str(base / "home"), CONFIG_ENV: str(base / "config"),
                                                STATE_ENV: str(base / "state")})
        self.env.start()
        self.remote = base / "remote.git"
        git(base, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.a = base / "a"
        with contextlib.redirect_stdout(io.StringIO()):
            assert main(["init", str(self.a), "--name", "team", "--no-register", "--remote", str(self.remote)]) == 0
        (self.a / "raw" / "assets" / "one.md").write_text("one\n", encoding="utf-8")
        write_page(self.a, "pages/source/shared.md", "Shared", "A shared page.", "Intro.\n\n## Part 1\n\nFirst.\n\n## Part 2\n\nSecond.\n",
                   ["raw/assets/one.md"])
        with contextlib.redirect_stdout(io.StringIO()):
            main(["index", "build", "--vault", str(self.a)])
        git(self.a, "add", "-A")
        git(self.a, "commit", "-qm", "seed")
        git(self.a, "push", "-q", "-u", "origin", "main")
        self.b = base / "b"
        git(base, "clone", "-q", str(self.remote), str(self.b))
        with contextlib.redirect_stdout(io.StringIO()):
            assert main(["setup", "--vault", str(self.b), "--no-user"]) == 0

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    def ingest(self, clone: Path, asset: str, old: str, new: str, title: str) -> None:
        (clone / "raw" / "assets" / asset).write_text(asset + "\n", encoding="utf-8")
        page = clone / "pages" / "source" / "shared.md"
        page.write_text(page.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            main(["fm", "patch", str(page), "--json", json.dumps({"add": {"sources": [f"raw/assets/{asset}"]}})])
            write_page(clone, f"pages/source/{asset.removesuffix('.md')}.md", title, f"{title} summary.", "Body.\n", [f"raw/assets/{asset}"])
            main(["index", "build", "--vault", str(clone)])
            main(["log", "append", "--vault", str(clone), "--op", "ingest", "--title", title, "--item", f"source=raw/assets/{asset}"])
        git(clone, "add", "-A")
        git(clone, "commit", "-qm", f"ingest: {title}")

    def test_two_people_ingest_the_same_day(self) -> None:
        self.ingest(self.a, "from-a.md", "First.", "First, extended by A.", "From A")
        self.assertEqual(cli(self.a, "sync")[1]["status"], "synced")
        self.ingest(self.b, "from-b.md", "Second.", "Second, extended by B.", "From B")
        code, report = cli(self.b, "sync")
        self.assertEqual((code, report["status"], report["pushed"]), (0, "synced", True), report)
        self.assertIn("A pages/source/from-a.md", report["changed_by_others"])
        shared = (self.b / "pages" / "source" / "shared.md").read_text(encoding="utf-8")
        for text in ("First, extended by A.", "Second, extended by B.", "raw/assets/from-a.md", "raw/assets/from-b.md"):
            self.assertIn(text, shared)
        log = (self.b / "log.md").read_text(encoding="utf-8")
        self.assertIn("ingest | From A", log)
        self.assertIn("ingest | From B", log)
        self.assertEqual(cli(self.b, "check")[0], 0)
        self.assertEqual(cli(self.a, "sync")[1]["status"], "synced")
        self.assertEqual(cli(self.a, "check")[0], 0)
        self.assertIn("From B summary.", (self.a / "index.md").read_text(encoding="utf-8"))

    def test_real_body_conflict_stops_for_a_human(self) -> None:
        self.ingest(self.a, "from-a.md", "First.", "A's version.", "From A")
        cli(self.a, "sync")
        self.ingest(self.b, "from-b.md", "First.", "B's version.", "From B")
        code, report = cli(self.b, "sync")
        self.assertEqual((code, report["status"]), (4, "conflicts"))
        self.assertIn("pages/source/shared.md", report["conflicts"])
        self.assertEqual(cli(self.b, "sync")[1]["status"], "rebase_in_progress")

    def test_uncommitted_changes_are_refused(self) -> None:
        (self.b / "log.md").write_text("edited\n", encoding="utf-8")
        (self.b / "raw" / "assets" / "pending.md").write_text("new\n", encoding="utf-8")
        code, report = cli(self.b, "sync")
        self.assertEqual((code, report["status"], report["files"]), (4, "uncommitted_changes", ["log.md"]))

    def test_dry_run_reports_and_changes_nothing(self) -> None:
        self.ingest(self.a, "from-a.md", "First.", "A.", "From A")
        cli(self.a, "sync")
        head = git(self.b, "rev-parse", "HEAD")
        code, report = cli(self.b, "sync", "--dry-run")
        self.assertEqual((code, report["behind"], report["ahead"]), (0, 1, 0))
        self.assertEqual(git(self.b, "rev-parse", "HEAD"), head)
