"""Tests for llm_wiki_toolbox.frontmatter.types: refs, sources, ids, partial dates."""
from __future__ import annotations

import datetime as dt
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter, ValidationError

from llm_wiki_toolbox.frontmatter.types import (
    ID_PATTERN,
    ExternalSource,
    NameOrRef,
    NoteSource,
    PartialDate,
    Ref,
    SourceEntry,
    Tag,
    mint_id,
    normalize_path,
)
from llm_wiki_toolbox.vault import Vault
from tests.helpers import make_vault


class TestNormalizePath(unittest.TestCase):
    def test_unwraps_markdown_link_and_dot_slash(self) -> None:
        self.assertEqual(normalize_path("[Jane](pages/person/jane-doe.md)"), "pages/person/jane-doe.md")
        self.assertEqual(normalize_path(" ./pages/person/jane-doe.md "), "pages/person/jane-doe.md")


class TestRef(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = Vault.from_root(make_vault(Path(self.temp.name)))
        self.person = TypeAdapter(Ref("person"))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def validate(self, adapter: TypeAdapter, value: object) -> object:
        return adapter.validate_python(value, context=self.vault.context())

    def test_valid_ref_is_stored_as_bare_path(self) -> None:
        self.assertEqual(self.validate(self.person, "[Jane](pages/person/jane-doe.md)"), "pages/person/jane-doe.md")

    def test_wrong_kind_folder_raises(self) -> None:
        with self.assertRaisesRegex(ValidationError, r"expected a page under pages/person/ \(person\); got 'pages/project/alpha.md'"):
            self.validate(self.person, "pages/project/alpha.md")

    def test_missing_page_raises(self) -> None:
        with self.assertRaisesRegex(ValidationError, r"page not found: 'pages/person/nobody.md'"):
            self.validate(self.person, "pages/person/nobody.md")

    def test_parent_traversal_raises(self) -> None:
        with self.assertRaisesRegex(ValidationError, r"expected a vault-relative path, got '../x.md'"):
            self.validate(self.person, "../x.md")

    def test_shape_only_without_context(self) -> None:
        self.assertEqual(self.person.validate_python("pages/person/nobody.md"), "pages/person/nobody.md")
        with self.assertRaisesRegex(ValidationError, r"expected a path to a .md page, got 'pages/person/x.txt'"):
            self.person.validate_python("pages/person/x.txt")

    def test_name_or_ref_accepts_plain_name(self) -> None:
        adapter = TypeAdapter(NameOrRef("person"))
        self.assertEqual(self.validate(adapter, "Some Contractor"), "Some Contractor")
        with self.assertRaisesRegex(ValidationError, r"page not found"):
            self.validate(adapter, "pages/person/ghost.md")


class TestSourceEntry(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = Vault.from_root(make_vault(Path(self.temp.name)))
        self.adapter = TypeAdapter(SourceEntry)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def validate(self, value: object) -> object:
        return self.adapter.validate_python(value, context=self.vault.context())

    def test_each_variant(self) -> None:
        self.assertEqual(self.validate("raw/notes.md"), "raw/notes.md")
        self.assertEqual(self.validate("pages/project/alpha.md"), "pages/project/alpha.md")
        self.assertEqual(self.validate("[Doc](https://example.com/d)"), "[Doc](https://example.com/d)")
        note = self.validate({"said_by": "Jane", "date": "2026-11-02", "note": "Sam is a team lead"})
        self.assertEqual(note, NoteSource(said_by="Jane", date=dt.date(2026, 11, 2), note="Sam is a team lead"))

    def test_external_variant(self) -> None:
        external = self.validate({"external": "ngrm-ui-tool repo: README.md", "date": "2026-10-01"})
        self.assertEqual(external, ExternalSource(external="ngrm-ui-tool repo: README.md", date=dt.date(2026, 10, 1)))
        self.assertIsNone(self.validate({"external": "goonhammer.com currency guide"}).date)

    def test_external_with_note_fields_raises(self) -> None:
        with self.assertRaisesRegex(ValidationError, r"said_by\n.*Extra inputs are not permitted"):
            self.validate({"external": "x", "said_by": "y"})

    def test_free_text_raises(self) -> None:
        with self.assertRaisesRegex(ValidationError, r"a note \{said_by, date, note\}, or an external \{external, date\?\}"):
            self.validate("Conversation with Jane (2026-09-22)")

    def test_missing_raw_file_raises(self) -> None:
        with self.assertRaisesRegex(ValidationError, r"raw file not found: 'raw/gone.md'"):
            self.validate("raw/gone.md")

    def test_link_title_may_contain_brackets(self) -> None:
        link = "[Acme Roadmap [Q4] - Review](https://example.com/r)"
        self.assertEqual(self.validate(link), link)

    def test_untitled_link_raises(self) -> None:
        with self.assertRaisesRegex(ValidationError, r"linked source needs a title"):
            self.validate("[ ](https://example.com)")


class TestTag(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = TypeAdapter(Tag)

    def test_normalizes_case_spaces_and_underscores(self) -> None:
        self.assertEqual(self.adapter.validate_python("Data Science"), "data-science")
        self.assertEqual(self.adapter.validate_python("pRevenue"), "prevenue")
        self.assertEqual(self.adapter.validate_python("ab_test"), "ab-test")

    def test_yaml_int_becomes_string(self) -> None:
        self.assertEqual(self.adapter.validate_python(2026), "2026")

    def test_punctuation_raises(self) -> None:
        with self.assertRaisesRegex(ValidationError, r"expected a lowercase, hyphen-separated tag \(letters and digits only\), got 'c\+\+'"):
            self.adapter.validate_python("C++")


class TestIdsAndDates(unittest.TestCase):
    def test_mint_id_matches_pattern(self) -> None:
        self.assertTrue(all(re.match(ID_PATTERN, mint_id()) for _ in range(50)))

    def test_partial_date(self) -> None:
        adapter = TypeAdapter(PartialDate)
        self.assertEqual(adapter.validate_python("2026-10"), "2026-10")
        self.assertEqual(adapter.validate_python(dt.date(2026, 10, 5)), dt.date(2026, 10, 5))
        with self.assertRaisesRegex(ValidationError, r"should match pattern"):
            adapter.validate_python("2026-13")
