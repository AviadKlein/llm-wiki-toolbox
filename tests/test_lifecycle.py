"""init (+ --adopt), setup, doctor, upgrade on throwaway vaults, with home and config redirected."""
from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from llm_wiki_toolbox import lifecycle, vaultconf
from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.skills.installer import HOME_ENV
from llm_wiki_toolbox.userdirs import CONFIG_ENV
from tests.helpers import git, make_vault


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class LifecycleCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / "home"
        self.env = mock.patch.dict(os.environ, {HOME_ENV: str(self.home), CONFIG_ENV: str(self.base / "config"),
                                                "GIT_AUTHOR_NAME": "Tester", "GIT_COMMITTER_NAME": "Tester",
                                                "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_EMAIL": "t@example.invalid"})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()


class TestInit(LifecycleCase):
    def test_new_vault_is_complete_and_passes_check(self) -> None:
        root = self.base / "notes"
        code, out, err = run("init", str(root), "--name", "notes", "--with", "gmail", "--remote", "git@example.invalid:me/notes.git")
        self.assertEqual(code, 0, err)
        for relative in ("SCHEMA.md", "kinds.py", ".llm-wiki/vault.toml", ".gitignore", ".gitattributes", ".githooks/pre-commit",
                         ".obsidian/app.json", ".claude/settings.json", ".claude/skills/wiki-ingest/SKILL.md",
                         ".cursor/skills/wiki-gmail-sync/SKILL.md", "raw/images"):
            self.assertTrue((root / relative).exists(), relative)
        settings = vaultconf.load(root)
        assert settings is not None
        self.assertEqual((settings.name, settings.addons, settings.toolbox), ("notes", ["gmail"], vaultconf.pin_for(lifecycle.__version__)))
        self.assertEqual(git(root, "config", "core.hooksPath").strip(), ".githooks")
        self.assertEqual(git(root, "remote", "get-url", "origin").strip(), "git@example.invalid:me/notes.git")
        self.assertEqual(json.loads((root / ".obsidian" / "app.json").read_text(encoding="utf-8"))["attachmentFolderPath"], "raw/images")
        self.assertIn("Bash(llm-wiki *)", json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]["allow"])
        self.assertIn("] init | vault notes created", (root / "log.md").read_text(encoding="utf-8"))
        self.assertEqual(run("vaults", "show", "notes")[1].strip(), str(root))
        code, out, _ = run("check", "--vault", str(root))
        self.assertEqual(code, 0, out)
        self.assertIn("/wiki-design", run("init", str(self.base / "two"), "--name", "two", "--no-git")[1])

    def test_refuses_a_non_empty_folder(self) -> None:
        root = self.base / "busy"
        root.mkdir()
        (root / "notes.txt").write_text("x", encoding="utf-8")
        code, _, err = run("init", str(root), "--name", "busy")
        self.assertEqual(code, 3)
        self.assertIn("--adopt", err)

    def test_dry_run_writes_nothing(self) -> None:
        root = self.base / "dry"
        self.assertEqual(run("init", str(root), "--name", "dry", "--dry-run")[0], 0)
        self.assertFalse(root.exists())

    def test_adopt_adds_tooling_and_leaves_content_alone(self) -> None:
        vault = make_vault(self.base, with_git=True)
        before = {p.relative_to(vault).as_posix(): p.read_bytes() for p in vault.rglob("*") if p.is_file() and ".git" not in p.parts}
        code, out, err = run("init", str(vault), "--adopt")
        self.assertEqual(code, 0, err)
        for relative, data in before.items():
            self.assertEqual((vault / relative).read_bytes(), data, relative)
        self.assertEqual(vaultconf.load(vault).name, "demo")  # type: ignore[union-attr]
        self.assertTrue((vault / ".claude" / "skills" / "wiki-prep" / "SKILL.md").is_file())
        self.assertFalse((vault / ".obsidian").exists())
        self.assertEqual(run("init", str(vault), "--adopt")[0], 0)  # idempotent


class TestSetupDoctorUpgrade(LifecycleCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.base / "notes"
        run("init", str(self.root), "--name", "notes", "--no-register")

    def test_setup_enables_hook_registers_and_installs_user_level(self) -> None:
        git(self.root, "config", "--unset", "core.hooksPath")
        code, out, err = run("setup", "--vault", str(self.root))
        self.assertEqual(code, 0, err)
        self.assertIn("enabled the committed git hook", out)
        self.assertEqual(run("vaults", "show", "notes")[1].strip(), str(self.root))
        self.assertTrue((self.home / ".claude" / "skills" / "wiki-query" / "SKILL.md").is_file())
        self.assertIn("llm-wiki trace hook claude Stop", (self.home / ".claude" / "settings.json").read_text(encoding="utf-8"))

    def test_setup_refuses_a_version_outside_the_pin(self) -> None:
        settings = vaultconf.load(self.root)
        vaultconf.save(self.root, settings.model_copy(update={"toolbox": ">=9.0,<10"}))  # type: ignore[union-attr]
        code, _, err = run("setup", "--vault", str(self.root))
        self.assertEqual(code, 3)
        self.assertIn("pinned to llm-wiki-toolbox >=9.0,<10", err)

    def test_doctor_reports_each_check(self) -> None:
        code, out, _ = run("doctor", "--vault", str(self.root), "--json")
        checks = {row["check"]: row["mark"] for row in json.loads(out)["checks"]}
        self.assertEqual(code, 0)
        for name in ("git", "toolbox pin", "kinds.py", "pages", "index", "skills", "git hook", "remote", "registry"):
            self.assertIn(name, checks)
        self.assertEqual((checks["toolbox pin"], checks["pages"], checks["remote"], checks["registry"]), ("✓", "✓", "!", "!"))

    def test_upgrade_bumps_pin_and_refreshes_skills(self) -> None:
        with mock.patch.object(lifecycle, "__version__", "0.9.1"), \
                mock.patch("llm_wiki_toolbox.skills.installer.__version__", "0.9.1"):
            code, out, _ = run("upgrade", "--vault", str(self.root))
            self.assertEqual(code, 0)
            self.assertIn(">=0.9,<0.10", out)
            self.assertIn("skill wiki-ingest: updated", out)
        self.assertEqual(vaultconf.load(self.root).toolbox, ">=0.9,<0.10")  # type: ignore[union-attr]
        self.assertIn("llm_wiki_version: 0.9.1", (self.root / ".cursor" / "skills" / "wiki-prep" / "SKILL.md").read_text(encoding="utf-8"))

    def test_upgrade_refuses_downgrade(self) -> None:
        settings = vaultconf.load(self.root)
        vaultconf.save(self.root, settings.model_copy(update={"toolbox": ">=9.0,<10"}))  # type: ignore[union-attr]
        self.assertEqual(run("upgrade", "--vault", str(self.root))[0], 3)
