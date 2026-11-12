"""Per-mailbox ledgers: new entries go to the mailbox's ledger, duplicate checks read all ledgers."""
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
from llm_wiki_toolbox.userdirs import CONFIG_ENV


def run(vault: Path, *argv: str) -> tuple[int, dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(["gmail", *argv, "--vault", str(vault)])
    return code, json.loads(out.getvalue())


def register(vault: Path, message_id: str, thread_id: str, *extra: str) -> tuple[int, dict]:
    return run(vault, "register", "--type", "general_email", "--message-id", message_id, "--thread-id", thread_id,
               "--subject", "s", "--email-epoch-ms", "1791298330000", *extra)


class TestMailboxes(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.vault = base / "v"
        (self.vault / "raw" / "assets").mkdir(parents=True)
        (self.vault / "SCHEMA.md").write_text("# s\n", encoding="utf-8")
        self.automated = self.vault / "raw" / "assets" / "automated"
        self.env = mock.patch.dict(os.environ, {CONFIG_ENV: str(base / "config")})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    def test_add_is_idempotent_and_address_stays_out_of_the_vault(self) -> None:
        mailbox = run(self.vault, "mailbox", "add", "me@example.invalid")[1]["mailbox"]
        self.assertRegex(mailbox, r"^[0-9a-f]{8}$")
        self.assertEqual(run(self.vault, "mailbox", "add", "ME@example.invalid")[1]["mailbox"], mailbox)
        register(self.vault, "M1", "T1")
        self.assertEqual(sorted(p.name for p in self.automated.iterdir()), [f"_ledger.{mailbox}.json"])
        self.assertNotIn("@", (self.automated / f"_ledger.{mailbox}.json").read_text(encoding="utf-8"))
        listing = run(self.vault, "mailbox", "list")[1]
        self.assertEqual((listing["default_mailbox"], listing["in_vault"]), (mailbox, [mailbox]))

    def test_two_collaborators_dedupe_across_ledgers(self) -> None:
        run(self.vault, "mailbox", "link", "aaaaaaaa", "a@example.invalid")
        register(self.vault, "M1", "T1", "--mailbox", "aaaaaaaa")
        code, report = register(self.vault, "M2", "T1", "--mailbox", "bbbbbbbb")
        self.assertEqual((code, report["reason"]), (3, "thread already in ledger"))
        register(self.vault, "M3", "T3", "--mailbox", "bbbbbbbb")
        known = run(self.vault, "known-ids")[1]
        self.assertEqual(known["message_ids"], ["M1", "M3"])
        self.assertEqual(sorted(p.name for p in self.automated.iterdir()), ["_ledger.aaaaaaaa.json", "_ledger.bbbbbbbb.json"])

    def test_legacy_ledger_is_read_updated_in_place_then_claimed(self) -> None:
        register(self.vault, "OLD", "T0")                              # no mailbox: legacy file
        mailbox = run(self.vault, "mailbox", "add", "me@example.invalid")[1]["mailbox"]
        run(self.vault, "set-status", "--message-id", "OLD", "--status", "skipped")
        self.assertIn('"skipped"', (self.automated / "_ledger.json").read_text(encoding="utf-8"))
        register(self.vault, "NEW", "T9")
        self.assertIn("NEW", (self.automated / f"_ledger.{mailbox}.json").read_text(encoding="utf-8"))
        code, result = run(self.vault, "mailbox", "claim-legacy")
        self.assertEqual((code, result["moved_entries"]), (0, 2))
        self.assertFalse((self.automated / "_ledger.json").exists())
        self.assertTrue(Path(result["legacy_saved_to"]).is_file())
        self.assertEqual(run(self.vault, "known-ids")[1]["message_ids"], ["NEW", "OLD"])
