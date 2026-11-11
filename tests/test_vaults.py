"""Tests for the per-user vault registry and name lookup through --vault."""
from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.userdirs import CONFIG_ENV
from tests.helpers import make_vault


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class TestVaults(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.vault = make_vault(base)
        self.env = mock.patch.dict(os.environ, {CONFIG_ENV: str(base / "config")})
        self.env.start()
        self.config = base / "config" / "config.toml"

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    def test_add_uses_declared_name_and_first_is_default(self) -> None:
        self.assertEqual(run("vaults", "add", str(self.vault))[:2], (0, f"registered demo → {self.vault} (default)\n"))
        self.assertEqual(run("vaults", "show")[1], f"{self.vault}\n")
        listing = json.loads(run("vaults", "list", "--json")[1])
        self.assertEqual(listing["vaults"], [{"name": "demo", "path": str(self.vault), "default": True, "exists": True}])

    def test_names_work_as_vault_argument(self) -> None:
        run("vaults", "add", str(self.vault), "--name", "mine")
        code, out, _ = run("fm", "dirs", "--vault", "mine")
        self.assertEqual((code, out), (0, "ok: 4 kind folder(s) match\n"))

    def test_user_comments_survive_edits_and_remove_keeps_files(self) -> None:
        self.config.parent.mkdir(parents=True)
        self.config.write_text("# my notes\ncaption_model = \"x\"  # keep\n", encoding="utf-8")
        run("vaults", "add", str(self.vault))
        text = self.config.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# my notes\ncaption_model = \"x\"  # keep\n"))
        self.assertEqual(run("vaults", "remove", "demo")[0], 0)
        self.assertNotIn("demo", self.config.read_text(encoding="utf-8"))
        self.assertTrue((self.vault / "SCHEMA.md").is_file())

    def test_name_clash_and_unknown_name(self) -> None:
        run("vaults", "add", str(self.vault))
        other = make_vault(self.vault.parent / "other")
        code, _, err = run("vaults", "add", str(other), "--name", "demo")
        self.assertEqual(code, 2)
        self.assertIn("'demo' is already registered to", err)
        self.assertEqual(run("vaults", "show", "nope")[0], 3)
