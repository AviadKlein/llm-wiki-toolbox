"""Tests for the skills installer: install, stamp, lock, modified/outdated detection, user scope, uninstall."""
from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from llm_wiki_toolbox import __version__
from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.skills import installer
from llm_wiki_toolbox.skills.installer import CATALOG, bundled_files
from llm_wiki_toolbox.userdirs import CONFIG_ENV
from tests.helpers import make_vault


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class TestBundled(unittest.TestCase):
    def test_every_catalog_skill_ships_and_is_stamped(self) -> None:
        for name in CATALOG:
            files = bundled_files(name)
            self.assertIn(f"name: {name}\n", files["SKILL.md"])
            self.assertIn(f"llm_wiki_version: {__version__}\n---\n", files["SKILL.md"])

    def test_skill_text_calls_only_the_cli(self) -> None:
        for name in CATALOG:
            for relative, text in bundled_files(name).items():
                with self.subTest(skill=name, file=relative):
                    for banned in (".cursor/skills/wiki-", "uv run python", ".py --", "tools/which_ingested", "wiki-suggest"):
                        self.assertNotIn(banned, text)


class TestInstaller(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.vault = make_vault(base)
        self.home = base / "home"
        self.env = mock.patch.dict(os.environ, {CONFIG_ENV: str(base / "config"), installer.HOME_ENV: str(self.home)})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    def vault_run(self, *argv: str) -> tuple[int, str, str]:
        return run("skills", *argv, "--vault", str(self.vault))

    def test_install_writes_both_agents_and_lock(self) -> None:
        code, out, _ = self.vault_run("install")
        self.assertEqual(code, 0)
        for agent in (".claude", ".cursor"):
            self.assertTrue((self.vault / agent / "skills" / "wiki-ingest" / "references" / "linked-sources.md").is_file())
            self.assertFalse((self.vault / agent / "skills" / "wiki-gmail-sync").exists())  # add-on not requested
            self.assertFalse((self.vault / agent / "skills" / "wiki-query").exists())       # user scope
        lock = json.loads((self.vault / ".llm-wiki" / "skills.lock").read_text(encoding="utf-8"))
        self.assertEqual(sorted(lock["skills"]), ["wiki-commit", "wiki-design", "wiki-errata", "wiki-ingest", "wiki-prep", "wiki-sync"])
        self.assertEqual(self.vault_run("status", "--scope", "vault")[0], 0)
        again = json.loads(self.vault_run("install", "--json")[1])["skills"]
        self.assertEqual({name: sorted(parts) for name, parts in again.items()}, {name: ["unchanged"] for name in again})

    def test_modified_copy_is_kept_unless_forced(self) -> None:
        self.vault_run("install", "wiki-prep", "--agents", "claude")
        skill = self.vault / ".claude" / "skills" / "wiki-prep" / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8") + "\nmy local rule\n", encoding="utf-8")
        code, out, _ = self.vault_run("status", "--scope", "vault", "--json")
        self.assertEqual((code, json.loads(out)["wiki-prep"]["status"]), (1, "modified"))
        code, out, _ = self.vault_run("install", "wiki-prep", "--agents", "claude")
        self.assertEqual(code, 1)
        self.assertIn("kept your edited copy", out)
        self.assertIn("my local rule", skill.read_text(encoding="utf-8"))
        self.assertEqual(self.vault_run("install", "wiki-prep", "--agents", "claude", "--force")[0], 0)
        self.assertNotIn("my local rule", skill.read_text(encoding="utf-8"))
        trashed = list((self.vault / ".llm-wiki" / "trash").rglob("SKILL.md"))
        self.assertEqual(len(trashed), 1)
        self.assertIn("my local rule", trashed[0].read_text(encoding="utf-8"))

    def test_outdated_and_update(self) -> None:
        self.vault_run("install", "wiki-commit", "--agents", "cursor")
        with mock.patch.object(installer, "__version__", "9.9.9"):
            self.assertEqual(json.loads(self.vault_run("status", "--scope", "vault", "--json")[1])["wiki-commit"]["status"], "outdated")
            self.vault_run("update", "--scope", "vault")
            self.assertEqual(json.loads(self.vault_run("status", "--scope", "vault", "--json")[1])["wiki-commit"]["status"], "current")
        text = (self.vault / ".cursor" / "skills" / "wiki-commit" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("llm_wiki_version: 9.9.9", text)

    def test_deleted_file_is_missing_then_restored(self) -> None:
        self.vault_run("install", "wiki-ingest", "--agents", "claude")
        (self.vault / ".claude" / "skills" / "wiki-ingest" / "references" / "linked-sources.md").unlink()
        self.assertEqual(json.loads(self.vault_run("status", "--scope", "vault", "--json")[1])["wiki-ingest"]["status"], "outdated")
        self.vault_run("update", "--scope", "vault")
        self.assertTrue((self.vault / ".claude" / "skills" / "wiki-ingest" / "references" / "linked-sources.md").is_file())

    def test_user_scope_never_overwrites_a_hand_made_copy(self) -> None:
        mine = self.home / ".claude" / "skills" / "wiki-query" / "SKILL.md"
        mine.parent.mkdir(parents=True)
        mine.write_text("hand made\n", encoding="utf-8")
        code, out, _ = run("skills", "install", "wiki-query")
        self.assertEqual(code, 1)
        self.assertEqual(mine.read_text(encoding="utf-8"), "hand made\n")
        self.assertTrue((self.home / ".cursor" / "skills" / "wiki-query" / "SKILL.md").is_file())
        self.assertEqual(run("skills", "install", "wiki-query", "--force")[0], 0)
        self.assertIn("name: wiki-query", mine.read_text(encoding="utf-8"))

    def test_uninstall_moves_files_to_trash(self) -> None:
        self.vault_run("install", "wiki-errata", "--with", "gmail")
        self.vault_run("install", "wiki-gmail-sync")
        self.assertEqual(self.vault_run("uninstall", "wiki-gmail-sync")[0], 0)
        self.assertFalse((self.vault / ".claude" / "skills" / "wiki-gmail-sync").exists())
        self.assertTrue(list((self.vault / ".llm-wiki" / "trash").rglob("gemini-notes.md")))
        lock = json.loads((self.vault / ".llm-wiki" / "skills.lock").read_text(encoding="utf-8"))
        self.assertNotIn("wiki-gmail-sync", lock["skills"])

    def test_vault_scope_without_vault_is_an_environment_error(self) -> None:
        with mock.patch("llm_wiki_toolbox.vault.Path.cwd", return_value=self.home):
            self.home.mkdir(exist_ok=True)
            code, _, err = run("skills", "install", "wiki-prep")
        self.assertEqual(code, 3)
        self.assertIn("no vault", err)
