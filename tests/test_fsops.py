"""Tests for the non-destructive, cross-platform file helpers."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from llm_wiki_toolbox import userdirs
from llm_wiki_toolbox.fsops import FsError, copy_no_clobber, move_no_clobber, posix_relative, safe_filename, trash, write_text_atomic


class TestSafeFilename(unittest.TestCase):
    def test_replaces_windows_forbidden_characters(self) -> None:
        self.assertEqual(safe_filename('A: b/c\\d?*"<>|.md'), "A_ b_c_d______.md")

    def test_strips_trailing_dots_and_spaces(self) -> None:
        self.assertEqual(safe_filename("notes. . "), "notes")

    def test_reserved_device_names_get_a_suffix(self) -> None:
        self.assertEqual(safe_filename("CON.md"), "CON_.md")
        self.assertEqual(safe_filename("nul"), "nul_")

    def test_long_names_are_cut_and_keep_the_extension(self) -> None:
        name = safe_filename("x" * 300 + ".png")
        self.assertEqual(len(name), 120)
        self.assertTrue(name.endswith(".png"))

    def test_empty_name_raises(self) -> None:
        with self.assertRaises(ValueError) as cm:
            safe_filename("???")
        self.assertEqual(str(cm.exception), "cannot build a file name from '???'")


class TestWritesAndTrash(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_write_text_atomic_uses_lf_and_utf8(self) -> None:
        path = self.root / "a" / "b.md"
        write_text_atomic(path, "שלום\nline\n")
        self.assertEqual(path.read_bytes(), "שלום\nline\n".encode("utf-8"))

    def test_trash_keeps_layout_and_never_overwrites(self) -> None:
        note = self.root / "raw" / "x.md"
        note.parent.mkdir()
        note.write_text("one", encoding="utf-8")
        first = trash(self.root, note, stamp="S", copy=True)
        second = trash(self.root, note, stamp="S")
        self.assertEqual(posix_relative(first, self.root), ".llm-wiki/trash/S/raw/x.md")
        self.assertEqual(posix_relative(second, self.root), ".llm-wiki/trash/S/raw/x.1.md")
        self.assertFalse(note.exists())
        self.assertEqual((self.root / ".llm-wiki" / "trash" / ".gitignore").read_text(encoding="utf-8"), "*\n")

    def test_move_and_copy_refuse_to_overwrite(self) -> None:
        source, target = self.root / "s.png", self.root / "t.png"
        source.write_bytes(b"1")
        target.write_bytes(b"2")
        for operation in (move_no_clobber, copy_no_clobber):
            with self.assertRaises(FsError) as cm:
                operation(source, target)
            self.assertEqual(str(cm.exception), f"refusing to overwrite {target}")
        self.assertEqual(target.read_bytes(), b"2")

    def test_posix_relative_uses_forward_slashes(self) -> None:
        self.assertEqual(posix_relative(self.root / "raw" / "images" / "a b.png", self.root / "raw" / "assets"), "../images/a b.png")


class TestUserDirs(unittest.TestCase):
    def test_overrides_win(self) -> None:
        with mock.patch.dict(os.environ, {userdirs.CONFIG_ENV: "/c", userdirs.STATE_ENV: "/s"}):
            self.assertEqual(userdirs.config_dir(), Path("/c"))
            self.assertEqual(userdirs.state_dir(), Path("/s"))

    def test_windows_uses_appdata(self) -> None:
        env = {"APPDATA": "C:/Users/u/AppData/Roaming", "LOCALAPPDATA": "C:/Users/u/AppData/Local"}
        with mock.patch.object(userdirs, "IS_WINDOWS", True), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(userdirs.config_dir(), Path("C:/Users/u/AppData/Roaming/llm-wiki"))
            self.assertEqual(userdirs.state_dir(), Path("C:/Users/u/AppData/Local/llm-wiki"))

    def test_posix_follows_xdg(self) -> None:
        with mock.patch.object(userdirs, "IS_WINDOWS", False), mock.patch.dict(os.environ, {"XDG_STATE_HOME": "/x"}, clear=True):
            self.assertEqual(userdirs.state_dir(), Path("/x/llm-wiki"))
