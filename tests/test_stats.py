"""Tests for ``llm-wiki stats``: page and link counts."""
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
from llm_wiki_toolbox.frontmatter.document import Page
from llm_wiki_toolbox.stats import page_links, vault_stats
from llm_wiki_toolbox.vault import Vault
from tests.helpers import make_vault

PAGES = {"pages/project/alpha.md", "pages/task/build.md", "pages/person/jane-doe.md"}


class TestPageLinks(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = make_vault(Path(self.temp.name))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_root_and_folder_relative_links_count_once(self) -> None:
        page = Page.from_text("---\nlinks:\n  - pages/person/jane-doe.md\n---\n"
                              "[Jane](pages/person/jane-doe.md) and [again](../person/jane-doe.md#bio) "
                              "and [build](<../task/build.md>)\n")
        links = page_links(self.root, "pages/project/alpha.md", page, PAGES)
        self.assertEqual(links.targets, {"pages/person/jane-doe.md", "pages/task/build.md"})
        self.assertEqual((links.broken, links.external), (set(), 0))

    def test_broken_external_self_raw_images_and_code_are_told_apart(self) -> None:
        page = Page.from_text(
            "[gone](pages/person/ghost.md) [up](../person/nobody.md) [web](https://example.com) [mail](mailto:a@b.c)\n"
            "[me](pages/project/alpha.md) [raw](raw/notes.md) ![img](pages/task/build.md) [top](#top)\n"
            "`[code](pages/task/build.md)`\n```\n[fenced](pages/task/build.md)\n```\n"
        )
        links = page_links(self.root, "pages/project/alpha.md", page, PAGES)
        self.assertEqual(links.targets, set())
        self.assertEqual(links.broken, {"pages/person/ghost.md", "pages/person/nobody.md"})
        self.assertEqual(links.external, 2)


class TestVaultStats(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = make_vault(Path(self.temp.name))
        # alpha → build (body); build → alpha (body); jane-doe has no links either way.
        task = self.root / "pages/task/build.md"
        task.write_text(task.read_text(encoding="utf-8") + "\nPart of [Alpha](pages/project/alpha.md).\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_counts(self) -> None:
        stats = vault_stats(Vault.from_root(self.root), top=1)
        self.assertEqual(stats.pages_by_kind, {"project": 1, "task": 1, "person": 1})
        self.assertEqual((stats.pages, stats.links, round(stats.links_per_page, 4)), (3, 2, 0.6667))
        self.assertEqual((stats.outgoing.median, stats.outgoing.max), (1.0, 1))
        self.assertEqual(stats.outgoing.mean, stats.incoming.mean)
        self.assertEqual(stats.orphans, ("pages/person/jane-doe.md",))
        self.assertEqual(stats.dead_ends, ("pages/person/jane-doe.md",))
        self.assertEqual(stats.most_linked, (("pages/project/alpha.md", 1),))

    def test_negative_top_is_rejected(self) -> None:
        with self.assertRaises(ValueError) as caught:
            vault_stats(Vault.from_root(self.root), top=-1)
        self.assertEqual(str(caught.exception), "top must be >= 0, got -1")

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_cli_json(self) -> None:
        code, out, _ = self.run_cli("stats", "--json", "--vault", str(self.root))
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual((report["pages"], report["links"], report["links_per_page"]), (3, 2, 0.67))
        self.assertEqual(report["incoming"], {"mean": 0.67, "median": 1.0, "max": 1, "max_page": "pages/project/alpha.md"})

    def test_cli_text_is_plain_when_not_a_terminal(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FORCE_COLOR", None)
            os.environ.pop("CLICOLOR_FORCE", None)
            code, out, _ = self.run_cli("stats", "--list", "--vault", str(self.root))
        self.assertEqual(code, 0)
        self.assertNotIn("\033[", out)
        self.assertIn("demo — 3 pages, 2 links", out)
        self.assertIn("links per page     0.67", out)
        self.assertIn("                   - pages/person/jane-doe.md", out)

    def test_cli_not_a_vault_exits_3(self) -> None:
        code, _, err = self.run_cli("stats", "--vault", self.temp.name)
        self.assertEqual(code, 3)
        self.assertEqual(err, f"ERROR: {Path(self.temp.name).resolve()} is not a vault (no SCHEMA.md)\n")
