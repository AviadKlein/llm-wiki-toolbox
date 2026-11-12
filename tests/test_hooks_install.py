"""hooks install/status/uninstall: idempotent, never touches other hooks, git hook safety."""
from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.hooks import GIT_MARKER
from llm_wiki_toolbox.skills.installer import HOME_ENV
from llm_wiki_toolbox.userdirs import CONFIG_ENV
from tests.helpers import git, make_vault

OTHER_CLAUDE = {"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": [{"type": "command", "command": "guard.py", "timeout": 10}]}],
                          "Stop": [{"hooks": [{"type": "command", "command": "notify-me"}]}]},
                "theme": "dark"}


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(list(argv))
    return code, out.getvalue()


class TestAgentHooks(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.home = base / "home"
        self.env = mock.patch.dict(os.environ, {HOME_ENV: str(self.home), CONFIG_ENV: str(base / "config")})
        self.env.start()
        self.claude = self.home / ".claude" / "settings.json"
        self.claude.parent.mkdir(parents=True)
        self.claude.write_text(json.dumps(OTHER_CLAUDE), encoding="utf-8")

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    def test_install_is_idempotent_and_keeps_other_hooks(self) -> None:
        self.assertEqual(run("hooks", "install", "claude")[0], 0)
        first = self.claude.read_text(encoding="utf-8")
        again = json.loads(run("hooks", "install", "claude", "--json")[1])["results"]
        self.assertEqual([row["action"] for row in again], ["unchanged"])
        self.assertEqual(self.claude.read_text(encoding="utf-8"), first)
        data = json.loads(first)
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(data["hooks"]["PreToolUse"], OTHER_CLAUDE["hooks"]["PreToolUse"])
        stop_commands = [h["command"] for g in data["hooks"]["Stop"] for h in g["hooks"]]
        self.assertEqual(stop_commands, ["notify-me", "llm-wiki trace hook claude Stop"])
        self.assertEqual(data["hooks"]["PostToolUse"][0]["matcher"], "Read|Grep|Glob|Bash")
        self.assertEqual(run("hooks", "status", "claude")[0], 0)

    def test_uninstall_removes_only_ours_and_backs_up(self) -> None:
        run("hooks", "install", "claude", "cursor")
        cursor = json.loads((self.home / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(cursor["hooks"]["stop"], [{"command": "llm-wiki trace hook cursor stop"}])
        run("hooks", "uninstall", "claude")
        self.assertEqual(json.loads(self.claude.read_text(encoding="utf-8")), OTHER_CLAUDE)
        backups = list((Path(os.environ[CONFIG_ENV]) / ".llm-wiki" / "trash").rglob("settings*.json"))
        self.assertGreaterEqual(len(backups), 2)

    def test_partial_install_is_reported(self) -> None:
        run("hooks", "install", "claude")
        data = json.loads(self.claude.read_text(encoding="utf-8"))
        del data["hooks"]["UserPromptExpansion"]
        self.claude.write_text(json.dumps(data), encoding="utf-8")
        code, out = run("hooks", "status", "claude", "--json")
        row = json.loads(out)["hooks"][0]
        self.assertEqual((code, row["status"], row["missing_events"]), (1, "partial", ["UserPromptExpansion"]))


class TestGitHook(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.vault = make_vault(Path(self.temp.name).resolve(), with_git=True)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_installs_hook_and_sets_hooks_path(self) -> None:
        self.assertEqual(run("hooks", "install", "git", "--vault", str(self.vault))[0], 0)
        hook = self.vault / ".githooks" / "pre-commit"
        self.assertIn(GIT_MARKER, hook.read_text(encoding="utf-8"))
        self.assertTrue(os.access(hook, os.X_OK) or os.name == "nt")
        self.assertEqual(git(self.vault, "config", "core.hooksPath").strip(), ".githooks")
        self.assertIn("unchanged", run("hooks", "install", "git", "--vault", str(self.vault))[1])

    def test_foreign_hook_is_kept_unless_forced(self) -> None:
        git(self.vault, "config", "core.hooksPath", ".githooks")
        hook = self.vault / ".githooks" / "pre-commit"
        hook.parent.mkdir()
        hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        code, out = run("hooks", "install", "git", "--vault", str(self.vault))
        self.assertEqual(code, 1)
        self.assertIn("skipped_foreign", out)
        self.assertEqual(hook.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")
        self.assertEqual(run("hooks", "install", "git", "--vault", str(self.vault), "--force")[0], 0)
        self.assertTrue(list((self.vault / ".llm-wiki" / "trash").rglob("pre-commit")))

    def test_native_hooks_block_setting_hooks_path(self) -> None:
        native = Path(git(self.vault, "rev-parse", "--git-path", "hooks").strip())
        native = native if native.is_absolute() else self.vault / native
        native.mkdir(parents=True, exist_ok=True)
        (native / "pre-push").write_text("#!/bin/sh\n", encoding="utf-8")
        code, out = run("hooks", "install", "git", "--vault", str(self.vault))
        self.assertEqual(code, 1)
        self.assertIn("skipped_native_hooks", out)
