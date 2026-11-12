"""vault.toml model, version pins and the managed git-file blocks."""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox import gitfiles, vaultconf
from llm_wiki_toolbox.vaultconf import FilesPolicy, VaultConfig


class TestPins(unittest.TestCase):
    def test_pin_for(self) -> None:
        self.assertEqual(vaultconf.pin_for("0.4.2"), ">=0.4,<0.5")
        self.assertEqual(vaultconf.pin_for("1.3.0"), ">=1.3,<2")

    def test_satisfies(self) -> None:
        self.assertTrue(vaultconf.satisfies("0.4.7", ">=0.4,<0.5"))
        self.assertFalse(vaultconf.satisfies("0.5.0", ">=0.4,<0.5"))
        self.assertFalse(vaultconf.satisfies("0.3.9", ">=0.4,<0.5"))
        with self.assertRaises(vaultconf.VaultConfigError):
            vaultconf.satisfies("0.4.0", "~=0.4")


class TestConfigFile(unittest.TestCase):
    def test_round_trip_keeps_comments(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            vaultconf.save(root, VaultConfig(name="notes"))
            path = vaultconf.config_path(root)
            path.write_text("# shared settings\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
            config = vaultconf.load(root)
            assert config is not None
            vaultconf.save(root, config.model_copy(update={"addons": ["gmail"]}))
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("# shared settings\n"))
            self.assertEqual(vaultconf.load(root).addons, ["gmail"])  # type: ignore[union-attr]

    def test_invalid_file_is_reported(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".llm-wiki").mkdir()
            vaultconf.config_path(root).write_text('name = "Bad Name"\n', encoding="utf-8")
            with self.assertRaises(vaultconf.VaultConfigError):
                vaultconf.load(root)


class TestGitFiles(unittest.TestCase):
    def test_block_is_added_then_replaced_and_owner_lines_kept(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".gitignore").write_text(".DS_Store\n", encoding="utf-8")
            self.assertEqual(gitfiles.apply(root, FilesPolicy(ignore=["*.zip"], commit=["keep.zip"], lfs=["*.pdf"])),
                             [".gitattributes", ".gitignore"])
            ignore = (root / ".gitignore").read_text(encoding="utf-8")
            self.assertTrue(ignore.startswith(".DS_Store\n\n# >>> llm-wiki"))
            self.assertIn(".llm-wiki/trash/\n*.zip\n!keep.zip\n# <<< llm-wiki <<<\n", ignore)
            attributes = (root / ".gitattributes").read_text(encoding="utf-8")
            self.assertIn("log.md merge=union\n", attributes)
            self.assertIn("*.pdf filter=lfs diff=lfs merge=lfs -text\n", attributes)
            (root / ".gitignore").write_text(ignore + "mine.txt\n", encoding="utf-8")
            gitfiles.apply(root, FilesPolicy(ignore=["*.mp4"]))
            ignore = (root / ".gitignore").read_text(encoding="utf-8")
            self.assertNotIn("*.zip", ignore)
            self.assertTrue(ignore.endswith("# <<< llm-wiki <<<\nmine.txt\n"))
            self.assertEqual(gitfiles.apply(root, FilesPolicy(ignore=["*.mp4"])), [])
