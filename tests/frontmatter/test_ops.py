"""Tests for llm_wiki_toolbox.frontmatter.ops: check, set, patch, format."""
from __future__ import annotations

import datetime as dt
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.frontmatter.document import Page
from llm_wiki_toolbox.frontmatter.ops import (
    FrontmatterError,
    check_page,
    check_vault,
    format_page,
    patch_frontmatter,
    set_frontmatter,
)
from llm_wiki_toolbox.frontmatter.types import ID_PATTERN
from llm_wiki_toolbox.vault import Vault
from tests.helpers import PERSON_PAGE, git, make_vault

TODAY = dt.date(2026, 11, 2)


class VaultTestCase(unittest.TestCase):
    with_git = False

    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = Vault.from_root(make_vault(Path(self.temp.name), with_git=self.with_git))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, relative: str, text: str) -> None:
        path = self.vault.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def read(self, relative: str) -> str:
        return (self.vault.root / relative).read_text(encoding="utf-8")

    def messages(self, relative: str) -> list[str]:
        return [str(issue) for issue in check_page(self.vault, relative)]


class TestCheck(VaultTestCase):
    def test_fixture_pages_are_valid(self) -> None:
        self.assertEqual(check_vault(self.vault), [])

    def test_unknown_kind(self) -> None:
        self.write("pages/person/x.md", PERSON_PAGE.replace("kind: person", "kind: ghost"))
        self.assertEqual(self.messages("pages/person/x.md"), ["pages/person/x.md: kind: unknown kind 'ghost'; this vault defines: project, task, person, synthesis"])

    def test_kind_folder_mismatch(self) -> None:
        self.write("pages/project/x.md", PERSON_PAGE)
        self.assertEqual(self.messages("pages/project/x.md"), ["pages/project/x.md: kind: kind 'person' lives in pages/person/, file is in pages/project/"])

    def test_unknown_folder(self) -> None:
        self.write("pages/misc/x.md", PERSON_PAGE)
        self.assertEqual(
            self.messages("pages/misc/x.md"),
            ["pages/misc/x.md: folder belongs to no kind; valid folders: pages/project/, pages/task/, pages/person/, syntheses/"],
        )

    def test_no_frontmatter(self) -> None:
        self.write("pages/person/x.md", "# body only\n")
        self.assertEqual(self.messages("pages/person/x.md"), ["pages/person/x.md: no frontmatter block"])

    def test_extra_field(self) -> None:
        self.write("pages/person/x.md", PERSON_PAGE.replace("kind: person", "kind: person\nstatus: active"))
        self.assertEqual(self.messages("pages/person/x.md"), ["pages/person/x.md: status: field not allowed for this kind (see `llm-wiki fm spec`)"])

    def test_wrong_vault(self) -> None:
        self.write("pages/person/x.md", PERSON_PAGE.replace("vault: demo", "vault: personal"))
        self.assertEqual(self.messages("pages/person/x.md"), ["pages/person/x.md: vault must be 'demo', got 'personal'"])

    def test_missing_id_is_reported_and_rest_still_checked(self) -> None:
        self.write("pages/person/x.md", PERSON_PAGE.replace("id: a000000003\n", "").replace("title: Jane Doe\n", ""))
        self.assertEqual(
            self.messages("pages/person/x.md"),
            [
                "pages/person/x.md: id: missing (tool-managed; `llm-wiki fm format` adds it)",
                "pages/person/x.md: title: Field required",
            ],
        )

    def test_sources_required_by_default(self) -> None:
        self.write("pages/project/beta.md", self.read("pages/project/alpha.md").replace("sources:\n  - raw/notes.md\n", ""))
        self.assertEqual(self.messages("pages/project/beta.md"), ["pages/project/beta.md: sources: Field required"])

    def test_kind_can_relax_sources(self) -> None:
        self.assertEqual(self.messages("pages/person/jane-doe.md"), [])

    def test_unlisted_child_is_a_warning(self) -> None:
        self.write("pages/project/alpha.md", self.read("pages/project/alpha.md").replace("- [Build](pages/task/build.md)\n", ""))
        issues = check_page(self.vault, "pages/task/build.md")
        self.assertEqual([issue.severity for issue in issues], ["warning"])
        self.assertEqual(issues[0].message, "parent pages/project/alpha.md does not link this page under '## Tasks'")

    def test_listing_heading_may_carry_a_suffix(self) -> None:
        self.write("pages/project/alpha.md", self.read("pages/project/alpha.md").replace("## Tasks\n", "## Tasks (two-way strategy)\n"))
        self.assertEqual(check_page(self.vault, "pages/task/build.md"), [])

    def test_listing_heading_must_match_whole_words(self) -> None:
        self.write("pages/project/alpha.md", self.read("pages/project/alpha.md").replace("## Tasks\n", "## Tasksheet\n"))
        self.assertEqual([issue.severity for issue in check_page(self.vault, "pages/task/build.md")], ["warning"])

    def test_duplicate_ids(self) -> None:
        self.write("pages/person/twin.md", PERSON_PAGE)
        duplicates = [str(issue) for issue in check_vault(self.vault) if "duplicate" in issue.message]
        self.assertEqual(
            duplicates,
            ["pages/person/jane-doe.md: id: duplicate id 'a000000003'", "pages/person/twin.md: id: duplicate id 'a000000003'"],
        )


class TestSet(VaultTestCase):
    def test_new_page_gets_managed_fields(self) -> None:
        self.write("pages/person/john-doe.md", "John.\n")
        model = set_frontmatter(self.vault, "pages/person/john-doe.md", {"title": "John Doe", "external": True}, TODAY)
        self.assertRegex(model.id, ID_PATTERN)
        self.assertEqual((model.vault, model.kind, model.created, model.updated), ("demo", "person", TODAY, TODAY))
        self.assertTrue(self.read("pages/person/john-doe.md").endswith("---\n\nJohn.\n"))

    def test_set_twice_keeps_id_and_created(self) -> None:
        first = set_frontmatter(self.vault, "pages/person/jane-doe.md", {"title": "Jane"}, TODAY)
        second = set_frontmatter(self.vault, "pages/person/jane-doe.md", {"title": "Jane D."}, TODAY + dt.timedelta(days=1))
        self.assertEqual((first.id, second.id), ("a000000003", "a000000003"))
        self.assertEqual(second.created, dt.date(2026, 1, 1))
        self.assertEqual(second.updated, TODAY + dt.timedelta(days=1))

    def test_payload_with_tool_managed_field_is_refused(self) -> None:
        before = self.read("pages/person/jane-doe.md")
        with self.assertRaises(FrontmatterError) as caught:
            set_frontmatter(self.vault, "pages/person/jane-doe.md", {"title": "Jane", "id": "zzzzzzzzzz"}, TODAY)
        self.assertEqual(str(caught.exception), "pages/person/jane-doe.md: id: id is tool-managed; remove it from the payload")
        self.assertEqual(self.read("pages/person/jane-doe.md"), before)

    def test_invalid_payload_writes_nothing(self) -> None:
        before = self.read("pages/project/alpha.md")
        with self.assertRaisesRegex(FrontmatterError, r"status: Input should be 'active' or 'done' \(got 'paused'\)"):
            set_frontmatter(self.vault, "pages/project/alpha.md", {"title": "Alpha", "status": "paused"}, TODAY)
        self.assertEqual(self.read("pages/project/alpha.md"), before)

    def test_unknown_folder_is_refused(self) -> None:
        with self.assertRaisesRegex(FrontmatterError, r"folder belongs to no kind"):
            set_frontmatter(self.vault, "pages/misc/x.md", {"title": "X"}, TODAY)
        self.assertFalse((self.vault.root / "pages/misc/x.md").exists())

    def test_bad_filename_is_refused(self) -> None:
        with self.assertRaisesRegex(FrontmatterError, r"'Jane Doe.md' breaks the person rule: kebab-case ASCII slug"):
            set_frontmatter(self.vault, "pages/person/Jane Doe.md", {"title": "Jane"}, TODAY)


class TestSetRecoversIdFromGit(VaultTestCase):
    with_git = True

    def test_body_only_rewrite_reuses_head_id(self) -> None:
        self.write("pages/person/jane-doe.md", "Rewritten body, frontmatter dropped.\n")
        model = set_frontmatter(self.vault, "pages/person/jane-doe.md", {"title": "Jane Doe"}, TODAY)
        self.assertEqual((model.id, model.created), ("a000000003", dt.date(2026, 1, 1)))

    def test_check_against_head_detects_changed_id(self) -> None:
        self.write("pages/person/jane-doe.md", PERSON_PAGE.replace("a000000003", "b000000003"))
        issues = [str(issue) for issue in check_page(self.vault, "pages/person/jane-doe.md", against="HEAD")]
        self.assertEqual(issues, ["pages/person/jane-doe.md: id: changed since HEAD: a000000003 → b000000003"])


class TestPatch(VaultTestCase):
    def test_add_dedupes_normalized_and_bumps_updated(self) -> None:
        model = patch_frontmatter(
            self.vault,
            "pages/task/build.md",
            {"add": {"sources": ["./raw/notes.md", "[Doc](https://example.com/d)"], "links": ["[Jane](pages/person/jane-doe.md)"]}},
            TODAY,
        )
        self.assertEqual(model.sources, ("raw/notes.md", "[Doc](https://example.com/d)"))
        self.assertEqual(model.links, ("pages/person/jane-doe.md",))
        self.assertEqual(model.updated, TODAY)
        self.assertEqual(Page.from_path(self.vault.root / "pages/task/build.md").body, "Body of build.\n")

    def test_remove_and_set(self) -> None:
        patch = {"add": {"sources": ["[Doc](https://example.com/d)"]}, "remove": {"sources": ["raw/notes.md"]}, "set": {"title": "Build v2"}}
        model = patch_frontmatter(self.vault, "pages/task/build.md", patch, TODAY)
        self.assertEqual((model.sources, model.title), (("[Doc](https://example.com/d)",), "Build v2"))

    def test_removing_the_last_source_is_refused(self) -> None:
        with self.assertRaises(FrontmatterError) as caught:
            patch_frontmatter(self.vault, "pages/task/build.md", {"remove": {"sources": ["raw/notes.md"]}}, TODAY)
        self.assertEqual(str(caught.exception), "pages/task/build.md: sources: Tuple should have at least 1 item after validation, not 0 (got [])")

    def test_setting_kind_is_refused(self) -> None:
        with self.assertRaises(FrontmatterError) as caught:
            patch_frontmatter(self.vault, "pages/task/build.md", {"set": {"kind": "project"}}, TODAY)
        self.assertEqual(str(caught.exception), "pages/task/build.md: kind: kind is tool-managed; remove it from the payload")

    def test_unknown_patch_key_is_refused(self) -> None:
        with self.assertRaisesRegex(FrontmatterError, r"unknown patch key\(s\) \['append'\]; expected set, add, remove"):
            patch_frontmatter(self.vault, "pages/task/build.md", {"append": {}}, TODAY)

    def test_patch_adds_missing_id_and_vault(self) -> None:
        self.write("pages/person/x.md", PERSON_PAGE.replace("id: a000000003\n", "").replace("vault: demo\n", ""))
        model = patch_frontmatter(self.vault, "pages/person/x.md", {"set": {"external": True}}, TODAY)
        self.assertRegex(model.id, ID_PATTERN)
        self.assertEqual((model.vault, model.external), ("demo", True))

    def test_page_without_frontmatter_is_refused(self) -> None:
        self.write("pages/person/x.md", "body\n")
        with self.assertRaisesRegex(FrontmatterError, r"no frontmatter to patch; use `llm-wiki fm set`"):
            patch_frontmatter(self.vault, "pages/person/x.md", {"set": {"title": "X"}}, TODAY)


class TestFormat(VaultTestCase):
    def test_adds_missing_id_and_vault_then_is_stable(self) -> None:
        self.write("pages/person/x.md", "---\nkind: person\ntitle: X\ncreated: 2026-01-01\nupdated: 2026-01-01\naliases: [\"X1\"]\n---\nX.\n")
        changed, issues = format_page(self.vault, "pages/person/x.md")
        self.assertTrue(changed)
        self.assertEqual(issues, [])
        frontmatter = Page.from_path(self.vault.root / "pages/person/x.md").frontmatter
        self.assertRegex(frontmatter["id"], ID_PATTERN)
        self.assertEqual(frontmatter["vault"], "demo")
        self.assertEqual(format_page(self.vault, "pages/person/x.md"), (False, []))

    def test_invalid_page_is_left_alone(self) -> None:
        text = PERSON_PAGE.replace("kind: person", "kind: person\nstatus: x")
        self.write("pages/person/x.md", text)
        changed, issues = format_page(self.vault, "pages/person/x.md")
        self.assertFalse(changed)
        self.assertEqual([issue.field for issue in issues], ["status"])
        self.assertEqual(self.read("pages/person/x.md"), text)

    def test_dry_run_writes_nothing(self) -> None:
        text = PERSON_PAGE.replace("id: a000000003\n", "")
        self.write("pages/person/x.md", text)
        self.assertEqual(format_page(self.vault, "pages/person/x.md", dry_run=True), (True, []))
        self.assertEqual(self.read("pages/person/x.md"), text)


class TestHeadIdIgnoredOutsideGit(VaultTestCase):
    def test_new_id_minted_without_git(self) -> None:
        self.write("pages/person/jane-doe.md", "body\n")
        model = set_frontmatter(self.vault, "pages/person/jane-doe.md", {"title": "Jane"}, TODAY)
        self.assertNotEqual(model.id, "a000000003")
        self.assertTrue(re.match(ID_PATTERN, model.id))
