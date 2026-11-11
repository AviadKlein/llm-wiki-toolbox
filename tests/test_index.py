"""Tests for ``llm-wiki index build|migrate``."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.frontmatter.document import Page
from llm_wiki_toolbox.index import render_index, split_summary
from llm_wiki_toolbox.vault import Vault, VaultError
from tests.helpers import KINDS_SOURCE, make_vault

INDEXED_KINDS = KINDS_SOURCE.replace(
    'index_heading="Projects", body_sections=("## Tasks",),',
    'index_heading="Projects", body_sections=("## Tasks",), index_fields=("status", "owner"),',
).replace('index_heading="Tasks",', 'index_heading="Tasks", index_fields=("project",), index_sort="-title",')


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(list(argv))
    return code, out.getvalue()


class TestSplitSummary(unittest.TestCase):
    def test_exact_prefix_with_any_separator(self) -> None:
        self.assertEqual(split_summary("Active. Does things.", "active"), ("Does things.", True))
        self.assertEqual(split_summary("payments, finance; platform; global PSP.", "payments, finance; platform"), ("global PSP.", True))

    def test_similar_segments_are_dropped(self) -> None:
        values = ("MMM budget allocation", "regularised regression with priors, one model per platform x KPI", "rejected")
        rest = "MMM budget allocation; regularised regression with priors, model per platform × KPI; rejected. Evaluated once."
        self.assertEqual(split_summary(rest, "; ".join(values), values), ("Evaluated once.", True))

    def test_different_text_is_kept_whole(self) -> None:
        self.assertEqual(split_summary("Internal; co-owner of X.", "Team A; Analyst", ("Team A", "Analyst")),
                         ("Internal; co-owner of X.", False))


class TestIndex(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault_path = make_vault(Path(self.temp.name), kinds_source=INDEXED_KINDS)
        self.vault = Vault.from_root(self.vault_path)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_render_uses_fields_titles_and_sort(self) -> None:
        text = render_index(self.vault, "# My index\n\nIntro kept.\n\n## Old Section\n\nhand text\n")
        self.assertEqual(text, (
            "# My index\n\nIntro kept.\n\n"
            "## Projects\n\n- [Alpha](pages/project/alpha.md) — Active. First project.\n\n"
            "## Tasks\n\n- [Build](pages/task/build.md) — Alpha. Build the thing.\n\n"
            "## People\n\n- [Jane Doe](pages/person/jane-doe.md) — Engineer.\n\n"
            "## Old Section\n\nhand text\n"
        ))

    def test_build_check_and_trash(self) -> None:
        index = self.vault_path / "index.md"
        index.write_text("# Index\n\n## Projects\n\n- [Alpha](pages/project/alpha.md) — old\n", encoding="utf-8")
        code, out = run("index", "build", "--check", "--vault", str(self.vault_path))
        self.assertEqual(code, 1)
        self.assertIn("index.md is stale", out)
        code, _ = run("index", "build", "--vault", str(self.vault_path))
        self.assertEqual(code, 0)
        trashed = list((self.vault_path / ".llm-wiki" / "trash").glob("*/index.md"))
        self.assertEqual([p.read_text(encoding="utf-8") for p in trashed], ["# Index\n\n## Projects\n\n- [Alpha](pages/project/alpha.md) — old\n"])
        self.assertEqual(run("index", "build", "--check", "--vault", str(self.vault_path)), (0, "index.md is up to date\n"))

    def test_migrate_moves_summaries_without_bumping_updated(self) -> None:
        page = self.vault_path / "pages" / "project" / "alpha.md"
        page.write_text(page.read_text(encoding="utf-8").replace("summary: First project.\n", ""), encoding="utf-8")
        (self.vault_path / "index.md").write_text(
            "# Index\n\n## Projects\n\n- [Alpha](pages/project/alpha.md) — Active. A big project.\n"
            "- [Gone](pages/project/gone.md) — dead link\n", encoding="utf-8")
        code, out = run("index", "migrate", "--vault", str(self.vault_path))
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual((report["migrated"], report["not_a_page"], report["review"]), (1, ["pages/project/gone.md"], []))
        data = Page.from_path(page).frontmatter or {}
        self.assertEqual((data["summary"], str(data["updated"])), ("A big project.", "2026-01-02"))
        self.assertTrue((self.vault_path / report["originals_saved_to"] / "pages" / "project" / "alpha.md").is_file())

    def test_unknown_index_field_is_rejected(self) -> None:
        (self.vault_path / "kinds.py").write_text(INDEXED_KINDS.replace('index_fields=("project",)', 'index_fields=("nope",)'),
                                                  encoding="utf-8")
        with self.assertRaises(VaultError) as cm:
            Vault.from_root(self.vault_path)
        self.assertIn("Task.info.index_fields names unknown field(s) ['nope']", str(cm.exception))
