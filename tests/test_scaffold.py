"""The packaged starter vault loads and works with the CLI."""
from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.scaffold import template_names, write_starter
from llm_wiki_toolbox.vault import Vault


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(list(argv))
    return code, out.getvalue()


class TestScaffold(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name) / "notes"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_templates_ship_with_the_package(self) -> None:
        self.assertEqual(template_names(), ["AGENTS.md", "CLAUDE.md", "README.md", "SCHEMA.md", "gitignore.tmpl",
                                            "index.md", "kinds.py.tmpl", "log.md"])

    def test_starter_vault_loads_and_passes_checks(self) -> None:
        result = write_starter(self.root, "notes")
        self.assertIn("kinds.py", result["created"])
        self.assertIn(".gitignore", result["created"])
        vault = Vault.from_root(self.root)
        self.assertEqual(vault.name, "notes")
        self.assertEqual(run("fm", "dirs", "--vault", str(self.root))[0], 0)
        self.assertEqual(run("index", "build", "--check", "--vault", str(self.root)), (0, "index.md is up to date\n"))
        self.assertNotIn("{{", (self.root / "README.md").read_text(encoding="utf-8"))

    def test_never_overwrites(self) -> None:
        self.root.mkdir()
        (self.root / "SCHEMA.md").write_text("mine\n", encoding="utf-8")
        result = write_starter(self.root, "notes")
        self.assertEqual(result["kept"], ["SCHEMA.md"])
        self.assertEqual((self.root / "SCHEMA.md").read_text(encoding="utf-8"), "mine\n")

    def test_bad_name(self) -> None:
        with self.assertRaises(ValueError) as cm:
            write_starter(self.root, "My Notes")
        self.assertEqual(str(cm.exception), "vault name must be a lowercase slug, got 'My Notes'")
