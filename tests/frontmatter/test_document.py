"""Tests for llm_wiki_toolbox.frontmatter.document: split, render, determinism."""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.frontmatter.document import Page, render_page
from llm_wiki_toolbox.vault import Vault
from tests.helpers import make_vault


class TestPage(unittest.TestCase):
    def test_split_keeps_body(self) -> None:
        page = Page.from_text("---\ntitle: X\n---\n\n# Body\ntext\n")
        self.assertEqual(page.frontmatter, {"title": "X"})
        self.assertEqual(page.body, "# Body\ntext\n")

    def test_no_frontmatter(self) -> None:
        page = Page.from_text("# Just a body\n")
        self.assertIsNone(page.frontmatter)
        self.assertEqual(page.body, "# Just a body\n")

    def test_non_mapping_frontmatter_raises(self) -> None:
        with self.assertRaises(ValueError) as caught:
            Page.from_text("---\n- a\n- b\n---\nbody")
        self.assertEqual(str(caught.exception), "frontmatter must be a YAML mapping, got list")


class TestRender(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = Vault.from_root(make_vault(Path(self.temp.name)))
        relative = "pages/task/build.md"
        page = Page.from_path(self.vault.root / relative)
        data = {**page.frontmatter, "aliases": ["B", "Build it"], "tags": ["x"], "links": ["pages/person/jane-doe.md"]}
        data["sources"] = ["raw/notes.md", {"said_by": "Jane", "date": "2026-11-02", "note": "said: yes"}]
        self.model = self.vault.by_kind["task"].model_validate(data, context=self.vault.context(relative))
        self.body = page.body

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_canonical_layout(self) -> None:
        expected = (
            "---\n"
            "id: a000000002\n"
            "vault: demo\n"
            "kind: task\n"
            "title: Build\n"
            "summary: Build the thing.\n"
            "aliases: [B, Build it]\n"
            "tags: [x]\n"
            "created: 2026-01-01\n"
            "updated: 2026-01-01\n"
            "project: pages/project/alpha.md\n"
            "sources:\n"
            "  - raw/notes.md\n"
            "  - said_by: Jane\n"
            "    date: 2026-11-02\n"
            "    note: 'said: yes'\n"
            "links:\n"
            "  - pages/person/jane-doe.md\n"
            "---\n"
            "\n"
            "Body of build.\n"
        )
        self.assertEqual(render_page(self.model, self.body), expected)

    def test_render_is_idempotent_and_keeps_body(self) -> None:
        first = render_page(self.model, self.body)
        reparsed = Page.from_text(first)
        model = type(self.model).model_validate(reparsed.frontmatter, context=self.vault.context("pages/task/build.md"))
        self.assertEqual(render_page(model, reparsed.body), first)
        self.assertEqual(reparsed.body, self.body)
