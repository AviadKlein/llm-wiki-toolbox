"""llm-wiki ci github writes one check step per vault and never overwrites a foreign workflow."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from llm_wiki_toolbox.cli import main
from tests.helpers import make_vault


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(list(argv))
    return code, out.getvalue()


class TestCi(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = make_vault(Path(self.temp.name).resolve(), with_git=True)
        self.workflow = self.vault / ".github" / "workflows" / "llm-wiki-check.yml"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_writes_valid_workflow(self) -> None:
        code, out = run("ci", "github", "--vault", str(self.vault))
        self.assertEqual(code, 0)
        self.assertIn("LLM_WIKI_TOOLBOX_DEPLOY_KEY", out)
        data = yaml.safe_load(self.workflow.read_text(encoding="utf-8"))
        steps = [step.get("run", "") for step in data["jobs"]["check"]["steps"]]
        self.assertIn("llm-wiki check --vault .", steps)
        self.assertIn('uv tool install "llm-wiki-toolbox @ ${{ vars.LLM_WIKI_TOOLBOX_SOURCE }}"', steps)
        self.assertEqual(json.loads(run("ci", "github", "--vault", str(self.vault), "--json")[1])["action"], "unchanged")

    def test_foreign_workflow_is_kept(self) -> None:
        self.workflow.parent.mkdir(parents=True)
        self.workflow.write_text("name: mine\n", encoding="utf-8")
        self.assertEqual(run("ci", "github", "--vault", str(self.vault))[0], 1)
        self.assertEqual(self.workflow.read_text(encoding="utf-8"), "name: mine\n")
