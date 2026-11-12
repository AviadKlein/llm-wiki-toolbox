"""Merge drivers: field rules, body merge, index merge, and real git merges between two clones."""
from __future__ import annotations

import datetime as dt
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from llm_wiki_toolbox.frontmatter.document import Page
from llm_wiki_toolbox.gitfiles import attribute_lines
from llm_wiki_toolbox.merge import Conflict, ensure_merge_drivers, merge_frontmatter, merge_index, merge_page
from llm_wiki_toolbox.vaultconf import FilesPolicy


def page(fields: dict, body: str) -> str:
    return "---\n" + yaml.safe_dump(fields, sort_keys=False) + "---\n\n" + body


BASE = {"id": "a1", "title": "Alpha", "updated": dt.date(2026, 1, 1), "status": "active", "sources": ["raw/a.md"], "tags": ["x"]}


class TestFrontmatterRules(unittest.TestCase):
    def test_lists_union_updated_max_and_one_sided_changes(self) -> None:
        ours = {**BASE, "sources": ["raw/a.md", "raw/b.md"], "updated": dt.date(2026, 2, 1), "tags": ["x", "y"]}
        theirs = {**BASE, "sources": ["raw/a.md", "raw/c.md"], "updated": dt.date(2026, 3, 1), "status": "done"}
        merged = merge_frontmatter(BASE, ours, theirs)
        self.assertEqual(merged["sources"], ["raw/a.md", "raw/b.md", "raw/c.md"])
        self.assertEqual(merged["updated"], dt.date(2026, 3, 1))
        self.assertEqual((merged["status"], merged["tags"]), ("done", ["x", "y"]))

    def test_scalar_changed_on_both_sides_is_a_conflict(self) -> None:
        with self.assertRaises(Conflict) as cm:
            merge_frontmatter(BASE, {**BASE, "status": "paused"}, {**BASE, "status": "done"})
        self.assertEqual(str(cm.exception), "status")

    def test_field_added_on_one_side_is_kept(self) -> None:
        self.assertEqual(merge_frontmatter(BASE, BASE, {**BASE, "summary": "New."})["summary"], "New.")


class TestMergePage(unittest.TestCase):
    def test_clean_merge_of_frontmatter_and_body(self) -> None:
        base = page(BASE, "Intro.\n\n## A\n\nOne.\n\n## B\n\nTwo.\n")
        ours = page({**BASE, "sources": ["raw/a.md", "raw/b.md"]}, "Intro.\n\n## A\n\nOne, more.\n\n## B\n\nTwo.\n")
        theirs = page({**BASE, "sources": ["raw/a.md", "raw/c.md"]}, "Intro.\n\n## A\n\nOne.\n\n## B\n\nTwo, more.\n")
        text, clean = merge_page(base, ours, theirs)
        self.assertTrue(clean)
        merged = Page.from_text(text)
        self.assertEqual(merged.frontmatter["sources"], ["raw/a.md", "raw/b.md", "raw/c.md"])  # type: ignore[index]
        self.assertIn("One, more.", merged.body)
        self.assertIn("Two, more.", merged.body)

    def test_body_conflict_leaves_markers(self) -> None:
        base = page(BASE, "Line.\n")
        text, clean = merge_page(base, page(BASE, "Ours.\n"), page(BASE, "Theirs.\n"))
        self.assertFalse(clean)
        self.assertIn("<<<<<<< ours", text)
        self.assertIn("title: Alpha", text)

    def test_frontmatter_conflict_falls_back_to_whole_file(self) -> None:
        text, clean = merge_page(page(BASE, "x\n"), page({**BASE, "status": "paused"}, "x\n"), page({**BASE, "status": "done"}, "x\n"))
        self.assertFalse(clean)
        self.assertIn("<<<<<<< ours", text)


class TestMergeIndex(unittest.TestCase):
    def test_entries_from_both_sides(self) -> None:
        base = "# Index\n\n## People\n\n- [Ann](pages/person/ann.md) — A.\n- [Bob](pages/person/bob.md) — B.\n"
        ours = "# Index\n\n## People\n\n- [Ann](pages/person/ann.md) — A, updated.\n- [Bob](pages/person/bob.md) — B.\n- [Cy](pages/person/cy.md) — C.\n"
        theirs = ("# Index\n\n## People\n\n- [Ann](pages/person/ann.md) — A.\n- [Dee](pages/person/dee.md) — D.\n\n"
                  "## Sources\n\n- [S](pages/source/s.md) — S.\n")
        merged = merge_index(base, ours, theirs)
        self.assertIn("- [Ann](pages/person/ann.md) — A, updated.", merged)
        self.assertNotIn("bob.md", merged)              # removed by theirs, unchanged by ours
        self.assertIn("- [Cy](pages/person/cy.md)", merged)
        self.assertIn("- [Dee](pages/person/dee.md)", merged)
        self.assertIn("## Sources\n\n- [S](pages/source/s.md) — S.", merged)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout


class TestTwoClones(unittest.TestCase):
    """Real merges: the drivers resolve frontmatter, log and queries automatically."""

    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name)
        self.remote = base / "remote.git"
        git(base, "init", "-q", "--bare", "-b", "main", str(self.remote))
        seed = base / "seed"
        seed.mkdir()
        git(seed, "init", "-q", "-b", "main")
        (seed / ".gitattributes").write_text("\n".join(attribute_lines(FilesPolicy())) + "\n", encoding="utf-8")
        (seed / "pages" / "person").mkdir(parents=True)
        (seed / "pages" / "person" / "x.md").write_text(page(BASE, "Intro.\n\n## Notes\n\nOld.\n\n## More\n\nKeep.\n"), encoding="utf-8")
        (seed / "log.md").write_text("# Log\n", encoding="utf-8")
        (seed / "queries.jsonl").write_text('{"n": 0}\n', encoding="utf-8")
        git(seed, "add", "-A")
        git(seed, "commit", "-qm", "seed")
        git(seed, "remote", "add", "origin", str(self.remote))
        git(seed, "push", "-q", "origin", "main")
        self.a, self.b = base / "a", base / "b"
        for clone in (self.a, self.b):
            git(base, "clone", "-q", str(self.remote), str(clone))
            ensure_merge_drivers(clone)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def edit(self, clone: Path, source: str, notes: str | None, more: str | None, log: str, query: str) -> None:
        path = clone / "pages" / "person" / "x.md"
        current = Page.from_text(path.read_text(encoding="utf-8"))
        fields = {**current.frontmatter, "sources": [*current.frontmatter["sources"], source]}  # type: ignore[index]
        body = current.body.replace("Old.", notes) if notes else current.body.replace("Keep.", more or "Keep.")
        path.write_text(page(fields, body), encoding="utf-8")
        with (clone / "log.md").open("a", encoding="utf-8") as handle:
            handle.write(f"\n## [2026-01-02] ingest | {log}\n")
        with (clone / "queries.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(query + "\n")
        git(clone, "commit", "-qam", log)

    def test_concurrent_edits_merge_automatically(self) -> None:
        self.edit(self.a, "raw/from-a.md", "New from A.", None, "A ingest", '{"n": 1}')
        git(self.a, "push", "-q", "origin", "main")
        self.edit(self.b, "raw/from-b.md", None, "Kept, extended by B.", "B ingest", '{"n": 2}')
        git(self.b, "pull", "-q", "--rebase", "origin", "main")
        merged = Page.from_text((self.b / "pages" / "person" / "x.md").read_text(encoding="utf-8"))
        self.assertEqual(merged.frontmatter["sources"], ["raw/a.md", "raw/from-a.md", "raw/from-b.md"])  # type: ignore[index]
        self.assertIn("New from A.", merged.body)
        self.assertIn("Kept, extended by B.", merged.body)
        log = (self.b / "log.md").read_text(encoding="utf-8")
        self.assertIn("A ingest", log)
        self.assertIn("B ingest", log)
        self.assertEqual((self.b / "queries.jsonl").read_text(encoding="utf-8").splitlines(), ['{"n": 0}', '{"n": 1}', '{"n": 2}'])
