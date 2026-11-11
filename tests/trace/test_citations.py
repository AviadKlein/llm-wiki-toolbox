"""Tests for extracting cited vault paths from an answer."""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.trace.citations import cited_paths
from tests.helpers import make_vault


class TestCitedPaths(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = make_vault(Path(self.temp.name))
        (self.vault / "raw/2026-10-29 Wiki ideas.md").write_text("x\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_links_bare_and_absolute_mentions(self) -> None:
        answer = (
            "Alpha is active ([alpha](pages/project/alpha.md#tasks)). See `pages/task/build.md:3`, "
            f"and {self.vault}/pages/person/jane-doe.md. Raw: [ideas](<raw/2026-10-29 Wiki ideas.md>), "
            "again [Alpha](../pages/project/alpha.md)."
        )
        self.assertEqual(cited_paths(answer, self.vault), (
            "pages/project/alpha.md", "raw/2026-10-29 Wiki ideas.md", "pages/task/build.md", "pages/person/jane-doe.md",
        ))

    def test_percent_encoded_link(self) -> None:
        self.assertEqual(cited_paths("[i](raw/2026-10-29%20Wiki%20ideas.md)", self.vault), ("raw/2026-10-29 Wiki ideas.md",))

    def test_paths_that_do_not_exist_or_are_not_citable_are_dropped(self) -> None:
        self.assertEqual(cited_paths("pages/project/ghost.md, index.md, SCHEMA.md, mypages/x.md", self.vault), ())

    def test_non_str_answer_raises(self) -> None:
        with self.assertRaises(TypeError) as cm:
            cited_paths(None, self.vault)  # type: ignore[arg-type]
        self.assertEqual(str(cm.exception), "expected answer as str, got NoneType")


if __name__ == "__main__":
    unittest.main()
