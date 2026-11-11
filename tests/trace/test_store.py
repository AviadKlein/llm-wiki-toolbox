"""Tests for ``validate_vault``: line validation and the rules across events (plan §3.2)."""
from __future__ import annotations

import datetime as dt
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.trace.models import EndEvent, ReadEvent, SessionRef, StartEvent, new_ulid
from llm_wiki_toolbox.trace.store import append_event, validate_vault
from tests.helpers import make_vault

T0 = dt.datetime(2026, 11, 7, 10, 0, tzinfo=dt.timezone.utc)


class TestValidateVault(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = make_vault(Path(self.temp.name))
        self.query = new_ulid()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def start(self, at: dt.datetime = T0, session: str = "s1", query: str | None = None) -> None:
        append_event(self.vault, StartEvent(query_id=query or self.query, at=at, prompt="q",
                                            session=SessionRef(harness="claude-code", session_id=session),
                                            git_head="none", git_dirty=False, cwd="/"))

    def read(self, path: str, at: dt.datetime = T0, query: str | None = None) -> None:
        append_event(self.vault, ReadEvent(query_id=query or self.query, at=at, path=path, dirty=False, tool="Read"))

    def end(self, cited: tuple[str, ...], unread: tuple[str, ...], at: dt.datetime = T0, query: str | None = None) -> None:
        append_event(self.vault, EndEvent(query_id=query or self.query, at=at, cited=cited, cited_unread=unread,
                                          status="completed"))

    def raw(self, line: str) -> None:
        with (self.vault / "queries.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def test_valid_file_and_open_query(self) -> None:
        self.start()
        self.read("pages/project/alpha.md")
        self.end(("pages/project/alpha.md",), ())
        self.start(query=new_ulid())
        self.assertEqual(validate_vault(self.vault), [])

    def test_parallel_hooks_out_of_order_after_start_are_valid(self) -> None:
        self.start()
        self.read("pages/project/alpha.md", at=T0 + dt.timedelta(milliseconds=5))
        self.read("pages/task/build.md", at=T0 + dt.timedelta(milliseconds=2))
        self.assertEqual(validate_vault(self.vault), [])

    def test_missing_file_is_valid(self) -> None:
        self.assertEqual(validate_vault(self.vault), [])

    def test_bad_lines_are_reported_with_line_numbers(self) -> None:
        self.raw("{nope")
        self.raw(json.dumps({"v": 2, "event": "start"}))
        self.raw(json.dumps({"v": 1, "query_id": self.query, "at": "2026-11-07T10:00:00", "event": "read",
                             "path": "/abs.md", "dirty": False, "tool": "Read", "extra": 1}))
        problems = validate_vault(self.vault)
        self.assertEqual(problems[0], "line 1: not JSON (Expecting property name enclosed in double quotes)")
        self.assertEqual(problems[1], "line 2: unknown schema version v=2; this toolbox reads v=1")
        self.assertRegex(problems[2], r"^line 3: read\.at: Value error, timestamp must be timezone-aware, got '2026-11-07T10:00:00'")
        self.assertIn("read.path: Value error, expected a vault-relative path, got '/abs.md'", problems[2])
        self.assertIn("read.extra: Extra inputs are not permitted", problems[2])
        self.assertEqual(len(problems), 3)

    def test_rules_across_events(self) -> None:
        self.read("pages/project/alpha.md")
        self.start()
        self.read("pages/task/build.md", at=T0 - dt.timedelta(seconds=1))
        self.end((), ())
        self.end((), ())
        self.read("pages/task/build.md", at=T0 + dt.timedelta(seconds=5))
        q = self.query
        self.assertEqual(validate_vault(self.vault), [
            f"line 1: query {q}: read before any start",
            f"line 2: query {q}: start is not the first event of the query",
            f"line 3: query {q}: at 2026-11-07T09:59:59+00:00 is earlier than the query's start",
            f"line 5: query {q}: second end",
            f"line 6: query {q}: read after the end",
        ])

    def test_cited_unread_must_equal_cited_minus_session_reads(self) -> None:
        earlier = new_ulid()
        self.start(query=earlier)
        self.read("pages/task/build.md", query=earlier)
        self.end((), (), query=earlier)
        self.start()
        self.read("pages/project/alpha.md")
        self.end(("pages/project/alpha.md", "pages/task/build.md", "pages/person/jane-doe.md"), ())
        self.assertEqual(validate_vault(self.vault), [
            f"line 6: query {self.query}: cited_unread [] != cited − read ['pages/person/jane-doe.md']",
        ])


class TestModels(unittest.TestCase):
    def test_ulid_shape_and_order(self) -> None:
        first, second = new_ulid(), new_ulid()
        self.assertRegex(first, r"^[0-9A-HJKMNP-TV-Z]{26}$")
        self.assertLessEqual(first[:10], second[:10])

    def test_naive_timestamp_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, r"timestamp must be timezone-aware, got '2026-11-07T10:00:00'"):
            ReadEvent(query_id=new_ulid(), at=dt.datetime(2026, 11, 7, 10), path="pages/x.md", dirty=False, tool="Read")


if __name__ == "__main__":
    unittest.main()
