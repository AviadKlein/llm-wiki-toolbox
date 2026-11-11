"""Tests for ``llm-wiki prep images``: every reference form, copy-vs-move, no-clobber, nothing changed on failure."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.prep.images import iter_references, to_path


def run(*argv: str) -> tuple[int, dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(["prep", "images", *argv])
    return code, json.loads(out.getvalue())


class TestParsing(unittest.TestCase):
    def test_finds_every_form_in_order(self) -> None:
        text = '![[Pasted image 1.png|300]] ![a](<x y.png>) <img src="z.png"> ![b](c%20d.png "t") ![[note.md]]'
        found = [(r.form, r.target) for r in iter_references(text)]
        self.assertEqual(found, [("wikilink", "Pasted image 1.png"), ("markdown", "x y.png"), ("html", "z.png"),
                                 ("markdown", "c%20d.png"), ("wikilink", "note.md")])

    def test_windows_and_file_uri_paths(self) -> None:
        self.assertEqual(to_path(r"C:\pics\a.png"), (Path(PureWindowsPath(r"C:\pics\a.png")), True))
        self.assertEqual(to_path("file:///C:/pics/a%20b.png"), (Path(PureWindowsPath("C:/pics/a b.png")), True))
        self.assertEqual(to_path("file:///Users/x/a.png"), (Path("/Users/x/a.png"), True))
        self.assertEqual(to_path("../images/a%20b.png"), (Path("../images/a b.png"), False))


class TestPrepImages(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.root = base / "vault"
        (self.root / "raw" / "assets").mkdir(parents=True)
        (self.root / "SCHEMA.md").write_text("# schema\n", encoding="utf-8")
        self.outside = base / "elsewhere"
        self.outside.mkdir()
        self.note = self.root / "raw" / "assets" / "note.md"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_note(self, text: str) -> None:
        self.note.write_text(text, encoding="utf-8")

    def test_obsidian_paste_at_vault_root_is_moved_and_relinked(self) -> None:
        (self.root / "Pasted image 20261111135909.png").write_bytes(b"png")
        self.write_note("before\n![[Pasted image 20261111135909.png]]\nafter\n")
        code, report = run(str(self.note))
        self.assertEqual(code, 0)
        self.assertEqual(report["references"][0]["action"], "moved")
        self.assertFalse((self.root / "Pasted image 20261111135909.png").exists())
        self.assertEqual((self.root / "raw" / "images" / "Pasted image 20261111135909.png").read_bytes(), b"png")
        self.assertEqual(self.note.read_text(encoding="utf-8"),
                         "before\n![Pasted image 20261111135909](<../images/Pasted image 20261111135909.png>)\nafter\n")
        saved = self.root / report["original_saved_to"]
        self.assertEqual(saved.read_text(encoding="utf-8"), "before\n![[Pasted image 20261111135909.png]]\nafter\n")

    def test_relative_and_encoded_paths(self) -> None:
        (self.root / "raw" / "assets" / "a b.png").write_bytes(b"1")
        self.write_note("![chart](a%20b.png)\n")
        code, report = run(str(self.note))
        self.assertEqual((code, report["references"][0]["action"]), (0, "moved"))
        self.assertEqual(self.note.read_text(encoding="utf-8"), "![chart](<../images/a b.png>)\n")

    def test_absolute_path_outside_the_vault_is_copied(self) -> None:
        image = self.outside / "shot.png"
        image.write_bytes(b"2")
        self.write_note(f"![s]({image.as_posix()})\n")
        code, report = run(str(self.note))
        self.assertEqual((code, report["references"][0]["action"]), (0, "copied"))
        self.assertTrue(image.exists())
        self.assertTrue((self.root / "raw" / "images" / "shot.png").exists())

    def test_vault_root_absolute_link(self) -> None:
        (self.root / "attachments").mkdir()
        (self.root / "attachments" / "d.png").write_bytes(b"3")
        self.write_note("![d](/attachments/d.png)\n")
        code, report = run(str(self.note))
        self.assertEqual((code, report["references"][0]["action"]), (0, "moved"))

    def test_image_used_by_another_note_is_copied_not_moved(self) -> None:
        (self.root / "shared.png").write_bytes(b"4")
        (self.root / "other.md").write_text("![[shared.png]]\n", encoding="utf-8")
        self.write_note("![[shared.png]]\n")
        code, report = run(str(self.note))
        self.assertEqual((code, report["references"][0]["action"]), (0, "copied"))
        self.assertTrue((self.root / "shared.png").exists())

    def test_name_clash_with_different_content_gets_hash_suffix(self) -> None:
        (self.root / "raw" / "images").mkdir(parents=True)
        (self.root / "raw" / "images" / "p.png").write_bytes(b"old")
        (self.root / "p.png").write_bytes(b"new")
        self.write_note("![[p.png]]\n")
        code, report = run(str(self.note))
        self.assertEqual(code, 0)
        self.assertEqual((self.root / "raw" / "images" / "p.png").read_bytes(), b"old")
        destination = report["references"][0]["destination"]
        self.assertRegex(destination, r"^raw/images/p-[0-9a-f]{8}\.png$")

    def test_missing_image_changes_nothing(self) -> None:
        (self.root / "here.png").write_bytes(b"5")
        self.write_note("![[here.png]] ![[gone.png]]\n")
        code, report = run(str(self.note))
        self.assertEqual((code, report["status"]), (1, "unresolved"))
        self.assertTrue((self.root / "here.png").exists())
        self.assertEqual(self.note.read_text(encoding="utf-8"), "![[here.png]] ![[gone.png]]\n")

    def test_ambiguous_bare_name_is_reported(self) -> None:
        for folder in ("a", "b"):
            (self.root / folder).mkdir()
            (self.root / folder / "dup.png").write_bytes(folder.encode())
        self.write_note("![[dup.png]]\n")
        code, report = run(str(self.note))
        self.assertEqual(code, 1)
        self.assertEqual(report["references"][0]["action"], "ambiguous")
        self.assertEqual(report["references"][0]["candidates"], ["a/dup.png", "b/dup.png"])

    def test_dry_run_and_remote_links_touch_nothing(self) -> None:
        (self.root / "q.png").write_bytes(b"6")
        self.write_note("![[q.png]] ![r](https://example.com/r.png)\n")
        code, report = run(str(self.note), "--dry-run")
        self.assertEqual((code, report["status"]), (0, "planned"))
        self.assertEqual([r["action"] for r in report["references"]], ["moved", "remote"])
        self.assertTrue((self.root / "q.png").exists())

    def test_already_collected_markdown_link_is_left_alone(self) -> None:
        (self.root / "raw" / "images").mkdir(parents=True)
        (self.root / "raw" / "images" / "k.png").write_bytes(b"7")
        self.write_note("![k](<../images/k.png>)\n")
        code, report = run(str(self.note))
        self.assertEqual((code, report["status"]), (0, "nothing_to_do"))
