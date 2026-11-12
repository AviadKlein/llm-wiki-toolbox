"""Tests for the llm-wiki CLI (``fm`` group): output and exit codes."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.cli import main
from tests.helpers import make_vault


class TestFrontmatterCli(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = make_vault(Path(self.temp.name))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_kinds_prints_guide_hierarchy_and_kinds(self) -> None:
        code, out, _ = self.run_cli("fm", "kinds", "--vault", str(self.vault))
        self.assertEqual(code, 0)
        self.assertIn("Projects contain tasks.", out)
        self.assertIn("project\n└─ task   (field `project`; parent lists it under '## Tasks')", out)
        self.assertIn("- synthesis  (syntheses/)", out)

    def test_spec_json_lists_fields_and_example(self) -> None:
        code, out, _ = self.run_cli("fm", "spec", "task", "--json", "--vault", str(self.vault))
        card = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(card["parent"], {"kind": "project", "field": "project", "listed_in": "## Tasks"})
        self.assertEqual(card["example_set_payload"]["project"], "pages/project/<slug>.md")

    def test_spec_unknown_kind_exits_2(self) -> None:
        code, _, err = self.run_cli("fm", "spec", "ghost", "--vault", str(self.vault))
        self.assertEqual(code, 2)
        self.assertEqual(err, "error: unknown kind 'ghost'; this vault defines: project, task, person, synthesis\n")

    def test_set_then_check(self) -> None:
        page = self.vault / "pages/person/john-doe.md"
        page.write_text("John.\n", encoding="utf-8")
        code, out, _ = self.run_cli("fm", "set", str(page), "--json", '{"title": "John Doe"}', "--today", "2026-11-02")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^ok: pages/person/john-doe.md \[person\] id=\w{10}\n$")
        self.assertEqual(self.run_cli("fm", "check", str(page))[0], 0)

    def test_set_refusal_exits_1(self) -> None:
        code, _, err = self.run_cli("fm", "set", "pages/person/jane-doe.md", "--vault", str(self.vault), "--json", '{"title": ""}')
        self.assertEqual(code, 1)
        self.assertEqual(err, "refused — nothing written:\npages/person/jane-doe.md: title: String should have at least 1 character (got '')\n")

    def test_check_all_exit_code(self) -> None:
        self.assertEqual(self.run_cli("fm", "check", "--all", "--vault", str(self.vault))[0], 0)
        (self.vault / "pages/person/bad.md").write_text("no frontmatter\n", encoding="utf-8")
        self.assertEqual(self.run_cli("fm", "check", "--all", "--vault", str(self.vault))[0], 1)

    def test_missing_vault_exits_2(self) -> None:
        code, _, err = self.run_cli("fm", "kinds", "--vault", str(Path(self.temp.name) / "nowhere"))
        self.assertEqual(code, 2)
        self.assertIn("error: no kinds.py in", err)


class TestOutputEncoding(unittest.TestCase):
    def test_non_ascii_output_survives_a_legacy_code_page(self) -> None:
        import subprocess
        import sys

        code = "from llm_wiki_toolbox.cli import _utf8_streams; _utf8_streams(); print('✓ — ok')"
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, env={**__import__("os").environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.decode("utf-8").strip(), "✓ — ok")
