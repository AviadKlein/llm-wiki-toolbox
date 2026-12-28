"""Tests for the Gmail add-on (``llm-wiki gmail …``); synthetic fixtures only."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Dict, List, Optional
import base64
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.gmail import commands, ledger, models, parse
from llm_wiki_toolbox.userdirs import CONFIG_ENV

MOJIBAKE_MEMO = "ð\x9f\x93\x9d"
MOJIBAKE_BOOK = "ð\x9f\x93\x96"

wga = SimpleNamespace(**{
    name: getattr(module, name)
    for module in (models, parse, ledger, commands)
    for name in dir(module)
    if not name.startswith("__")
})
wga.run = lambda argv: main(["gmail", *argv[2:], *argv[:2]])  # ["--vault", V, cmd, …] → gmail cmd … --vault V


def three_tab_doc(title: str = "Roadmap review: finalize - 2026/10/06 15:59 IDT - Notes by Gemini", file_id: str = "DOC1") -> Dict[str, str]:
    content = "\n".join([
        "# **✍️ Quick notes**  ",
        "## **Topic A**",
        "Quick bullet.",
        f"# **{MOJIBAKE_MEMO} Full notes***  ",
        "### **Summary**",
        "Full summary.",
        f"# **{MOJIBAKE_BOOK} Transcript***  ",
        "### **00:00:29**",
        "Speaker: hello “world”.",
        "### **Transcription ended after 00:47:36**",
    ])
    return {"fileContent": content, "title": title, "viewUrl": f"https://docs.google.com/document/d/{file_id}/edit?usp=drivesdk"}


def thread(messages: List[Dict[str, str]]) -> Dict[str, object]:
    return {"id": messages[0]["threadId"], "messages": messages}


def email_message(message_id: str = "MSG1", thread_id: str = "THR1", epoch_ms: int = 1_791_298_330_000, body: Optional[str] = None) -> Dict[str, str]:
    default_body = (
        "Notes from “Roadmap review: finalize”\n\nOpen meeting notes\n\n"
        "The content was auto-generated on October 6, 2026, 4:57 PM IDT and may\ncontain errors.\n\n"
        "Quick Notes\n\nEmail quick bullet.\n\nMeeting records Document Notes by Gemini\n"
    )
    return {
        "id": message_id,
        "threadId": thread_id,
        "internalDate": str(epoch_ms),
        "subject": "Notes: “Roadmap review: finalize” Oct 6, 2026",
        "plaintextBody": default_body if body is None else body,
    }


class VaultTestCase(unittest.TestCase):
    """Builds a throwaway vault with SCHEMA.md and raw/assets/."""

    def setUp(self) -> None:
        self.__tmp = TemporaryDirectory()
        self.vault = Path(self.__tmp.name)
        (self.vault / "SCHEMA.md").write_text("# schema\n", encoding="utf-8")
        (self.vault / "raw" / "assets").mkdir(parents=True)
        self.automated = self.vault / "raw" / "assets" / "automated"
        # Keep the developer's own config (e.g. a default mailbox → _ledger.<id>.json) out of the tests.
        self.__env = mock.patch.dict(os.environ, {CONFIG_ENV: str(self.vault / ".config")})
        self.__env.start()

    def tearDown(self) -> None:
        self.__env.stop()
        self.__tmp.cleanup()

    def dump(self, name: str, payload: object) -> Path:
        path = self.vault / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def cli(self, *argv: str) -> tuple[int, Dict[str, object]]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = wga.run(["--vault", str(self.vault), *argv])
        return code, json.loads(buffer.getvalue())

    def write(self, doc: Dict[str, str], message: Dict[str, str]) -> tuple[int, Dict[str, object]]:
        doc_path = self.dump(f"doc-{message['id']}.json", doc)
        email_path = self.dump(f"email-{message['id']}.json", thread([message]))
        return self.cli("write", "--email-json", str(email_path), "--message-id", message["id"], "--doc-json", str(doc_path))


class TestSplitTabs(unittest.TestCase):
    def test_three_tabs_with_mojibake_headers(self) -> None:
        tabs = wga.split_tabs(three_tab_doc()["fileContent"])
        self.assertEqual(list(tabs), ["quick_notes", "full_notes", "transcript"])
        self.assertIn("Speaker: hello “world”.", tabs["transcript"])

    def test_legacy_two_tab_doc_maps_notes_to_full_notes(self) -> None:
        tabs = wga.split_tabs(f"# {MOJIBAKE_MEMO} Notes  \nbody\n# {MOJIBAKE_BOOK} Transcript*  \ntext")
        self.assertEqual(tabs, {"full_notes": "body", "transcript": "text"})

    def test_unknown_tab_is_kept(self) -> None:
        self.assertEqual(wga.split_tabs("# Action items\nx"), {"action_items": "x"})


class TestHelpers(unittest.TestCase):
    def test_sanitize_filename_matches_export_style(self) -> None:
        self.assertEqual(
            wga.sanitize_filename("A: b? - 2026/10/06 15:59 IDT - Notes by Gemini"),
            "A_ b_ - 2026_10_06 15_59 IDT - Notes by Gemini.md",
        )

    def test_sanitize_filename_rejects_empty(self) -> None:
        with self.assertRaises(ValueError) as cm:
            wga.sanitize_filename("  ")
        self.assertEqual(str(cm.exception), "cannot build a filename from an empty title, got title='  '")

    def test_parse_doc_datetime(self) -> None:
        self.assertEqual(wga.parse_doc_datetime("X - 2026/10/06 15:59 IDT - Notes by Gemini"), "2026-10-06 15:59 IDT")

    def test_detect_problem_about_notes(self) -> None:
        text = "Hello. Gemini couldn't generate notes because there was not enough conversation. Bye."
        self.assertEqual(wga.detect_gemini_problem(text), "Gemini couldn't generate notes because there was not enough conversation.")

    def test_meeting_content_is_not_a_problem(self) -> None:
        self.assertIsNone(wga.detect_gemini_problem("John was unable to generate reports with the tool."))

    def test_email_message_fields(self) -> None:
        email = wga.EmailMessage(message_id="M", thread_id="T", subject="Notes: “DS::GG” Oct 1, 2026", body=email_message()["plaintextBody"], epoch=1)
        self.assertEqual(email.meeting_title, "DS::GG")
        self.assertEqual(email.generated_at, "October 6, 2026, 4:57 PM IDT")
        self.assertEqual(email.quick_notes, "Email quick bullet.")


class TestWrite(VaultTestCase):
    def test_write_creates_asset_with_frontmatter_and_ledger(self) -> None:
        code, result = self.write(three_tab_doc(), email_message())
        self.assertEqual(code, 0)
        self.assertEqual(result["file"], "raw/assets/automated/Roadmap review_ finalize - 2026_10_06 15_59 IDT - Notes by Gemini.md")
        self.assertTrue(result["transcript_complete"])
        asset = self.vault / result["file"]
        fields = wga.read_frontmatter(asset)
        self.assertEqual(fields["gmail_message_id"], "MSG1")
        self.assertEqual(fields["drive_file_id"], "DOC1")
        self.assertEqual(fields["meeting_datetime"], "2026-10-06 15:59 IDT")
        self.assertEqual(fields["transcript_complete"], "true")
        text = asset.read_text(encoding="utf-8")
        self.assertIn("# Quick notes\n\n## **Topic A**", text)
        self.assertNotIn("ð", text)
        ledger = json.loads((self.automated / "_ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger["entries"]["MSG1"]["status"], "fetched")

    def test_second_write_is_duplicate_and_writes_nothing(self) -> None:
        self.write(three_tab_doc(), email_message())
        code, result = self.write(three_tab_doc(), email_message())
        self.assertEqual((code, result["status"]), (3, "duplicate"))
        self.assertEqual(len(list(self.automated.glob("*.md"))), 1)

    def test_same_doc_via_another_email_is_duplicate(self) -> None:
        self.write(three_tab_doc(), email_message())
        code, _ = self.write(three_tab_doc(), email_message(message_id="MSG2"))
        self.assertEqual(code, 3)

    def test_two_messages_in_one_thread_make_two_assets(self) -> None:
        self.write(three_tab_doc(file_id="DOC1"), email_message(message_id="MSG1"))
        second = three_tab_doc(title="Roadmap review: finalize - 2026/10/06 18:10 IDT - Notes by Gemini", file_id="DOC2")
        code, _ = self.write(second, email_message(message_id="MSG2", epoch_ms=1_791_310_000_000))
        self.assertEqual(code, 0)
        self.assertEqual(len(list(self.automated.glob("*.md"))), 2)

    def test_manual_export_is_recorded_as_duplicate(self) -> None:
        (self.vault / "raw" / "assets" / "Roadmap review_ finalize - 2026_10_06 15_59 IDT - Notes by Gemini.md").write_text("manual", encoding="utf-8")
        code, result = self.write(three_tab_doc(), email_message())
        self.assertEqual((code, result["status"]), (3, "manual_duplicate"))
        self.assertFalse(list(self.automated.glob("*.md")))

    def test_legacy_doc_gets_quick_notes_from_email(self) -> None:
        doc = three_tab_doc()
        doc["fileContent"] = f"# {MOJIBAKE_MEMO} Notes\nfull\n# {MOJIBAKE_BOOK} Transcript\nTranscription ended after 00:01:00"
        code, result = self.write(doc, email_message())
        self.assertEqual(code, 0)
        text = (self.vault / result["file"]).read_text(encoding="utf-8")
        self.assertIn("# Quick notes\n\nEmail quick bullet.", text)
        self.assertIn("copied from the Gemini email body", text)

    def test_missing_transcript_still_writes_with_warning(self) -> None:
        doc = three_tab_doc()
        doc["fileContent"] = "# Quick notes\nq\n# Full notes\nf"
        code, result = self.write(doc, email_message())
        self.assertEqual(code, 0)
        self.assertFalse(result["transcript_complete"])
        self.assertIn("Doc has no Transcript tab", result["gemini_warnings"])

    def test_text_only_doc_has_no_images(self) -> None:
        _, result = self.write(three_tab_doc(), email_message())
        self.assertFalse(result["has_images"])
        fields = wga.read_frontmatter(self.vault / result["file"])
        self.assertEqual((fields["has_images"], fields["image_references"]), ("false", "0"))

    def test_images_in_doc_are_flagged(self) -> None:
        doc = three_tab_doc()
        doc["fileContent"] = doc["fileContent"].replace(
            "Full summary.",
            "Full summary.\n![chart](https://lh3.googleusercontent.com/abc)\n<img src=\"x.png\">",
        )
        code, result = self.write(doc, email_message())
        self.assertEqual(code, 0)
        self.assertTrue(result["has_images"])
        expected = wga.image_warning(2)
        self.assertIn(expected, result["gemini_warnings"])
        self.assertEqual(
            expected,
            "Doc contains 2 image reference(s); images are not captured in this asset "
            "(read_file_content is text-only) — view them in the Doc via drive_url",
        )
        fields = wga.read_frontmatter(self.vault / result["file"])
        self.assertEqual((fields["has_images"], fields["image_references"]), ("true", "2"))

    def test_count_image_references_variants(self) -> None:
        text = "![[Pasted image 1.png]] ![a](b.png) <IMG src=x> https://lh3.googleusercontent.com/z plain [link](x)"
        self.assertEqual(wga.count_image_references(text), 4)

    def test_empty_doc_is_gemini_error_without_asset(self) -> None:
        doc = three_tab_doc()
        doc["fileContent"] = "Gemini couldn't create notes for this meeting because the transcript wasn't available."
        body = "Notes from “X”\n\nGemini couldn't create notes for this meeting because there was not enough conversation.\n"
        code, result = self.write(doc, email_message(body=body))
        self.assertEqual((code, result["status"]), (4, "gemini_error"))
        self.assertIn("not enough conversation", result["reason"])
        self.assertFalse(list(self.automated.glob("*.md")))

    def test_bad_view_url_raises(self) -> None:
        doc = three_tab_doc()
        doc["viewUrl"] = "https://example.com/nope"
        with self.assertRaises(ValueError) as cm:
            self.write(doc, email_message())
        self.assertEqual(str(cm.exception), "cannot read a Drive file id from viewUrl='https://example.com/nope'")

    def test_unknown_message_id_raises(self) -> None:
        email_path = self.dump("email.json", thread([email_message()]))
        with self.assertRaises(ValueError) as cm:
            wga.load_email(email_path, "NOPE")
        self.assertEqual(str(cm.exception), "message not found in thread json, got message_id='NOPE', available=['MSG1']")


PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def html_export(paragraphs_and_images: List[str], doc_id: str = "DOC1") -> Dict[str, str]:
    """Build a Drive text/html export; items starting with 'IMG' become data-URI images."""
    data_uri = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode()
    parts = [f'<img alt="" src="{data_uri}" style="width: 10px">' if item == "IMG" else f"<p><span>{item}</span></p>" for item in paragraphs_and_images]
    page = "<html><head><style>p{}</style></head><body>" + "".join(parts) + "</body></html>"
    return {"content": base64.b64encode(page.encode()).decode(), "mimeType": "text/html", "id": doc_id, "title": "t"}


class TestAttachImages(VaultTestCase):
    def setUp(self) -> None:
        super().setUp()
        doc = three_tab_doc()
        doc["fileContent"] = doc["fileContent"].replace(
            "Full summary.",
            "Full summary.\n\n* **Fee analysis:** Jane Doe demonstrated how net shares shifted toward web stores ([00:12:01](?tab=t.abc#heading=h.x)).\n\nOther paragraph here.",
        )
        _, self.written = self.write(doc, email_message())

    def attach(self, export: Dict[str, str]) -> tuple[int, Dict[str, object]]:
        return self.cli("attach-images", "--message-id", "MSG1", "--html-json", str(self.dump("html.json", export)))

    def test_image_saved_and_linked_after_its_paragraph(self) -> None:
        export = html_export(["Full summary.", "Fee analysis: Jane Doe demonstrated how net shares shifted toward web stores (00:12:01).", "IMG", "Other paragraph here."])
        code, result = self.attach(export)
        self.assertEqual((code, result["images_captured"], result["unplaced"]), (0, 1, 0))
        stem = Path(self.written["file"]).stem
        image = self.vault / "raw" / "images" / f"{stem}-fig-001.png"
        self.assertEqual(image.read_bytes(), PNG_BYTES)
        text = (self.vault / self.written["file"]).read_text(encoding="utf-8")
        link = f"![fig-001](<../../images/{stem}-fig-001.png>)"
        self.assertLess(text.index("web stores"), text.index(link))
        self.assertLess(text.index(link), text.index("Other paragraph here."))
        fields = wga.read_frontmatter(self.vault / self.written["file"])
        self.assertEqual((fields["has_images"], fields["images_captured"]), ("true", "1"))

    def test_unmatched_anchor_goes_to_trailing_section(self) -> None:
        code, result = self.attach(html_export(["Text that never appears in the markdown asset at all, really.", "IMG"]))
        self.assertEqual((code, result["unplaced"]), (0, 1))
        text = (self.vault / self.written["file"]).read_text(encoding="utf-8")
        self.assertIn("# Screenshots (position not matched)", text)

    def test_second_attach_is_duplicate(self) -> None:
        self.attach(html_export(["Full summary.", "IMG"]))
        code, result = self.attach(html_export(["Full summary.", "IMG"]))
        self.assertEqual((code, result["status"]), (3, "duplicate"))

    def test_doc_without_images_records_empty_list(self) -> None:
        code, result = self.attach(html_export(["Full summary."]))
        self.assertEqual((code, result["images_captured"]), (0, 0))
        ledger = json.loads((self.automated / "_ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger["entries"]["MSG1"]["images"], [])

    def test_no_images_flag_records_empty_list_once(self) -> None:
        code, result = self.cli("attach-images", "--message-id", "MSG1", "--no-images")
        self.assertEqual((code, result["status"]), (0, "no_images"))
        fields = wga.read_frontmatter(self.vault / self.written["file"])
        self.assertEqual(fields["images_captured"], "0")
        code, _ = self.attach(html_export(["x", "IMG"]))
        self.assertEqual(code, 3)

    def test_export_for_another_doc_raises(self) -> None:
        with self.assertRaises(ValueError) as cm:
            self.attach(html_export(["x", "IMG"], doc_id="OTHER"))
        self.assertEqual(str(cm.exception), "html export is for another Doc, got id='OTHER', expected 'DOC1'")

    def test_wrong_mime_type_raises(self) -> None:
        export = html_export(["x"])
        export["mimeType"] = "text/plain"
        with self.assertRaises(ValueError) as cm:
            self.attach(export)
        self.assertEqual(str(cm.exception), "expected Drive download_file_content text/html json, got mimeType='text/plain'")

    def attach_file(self, content: bytes, flag: str = "--html", name: str = "export.html") -> tuple[int, Dict[str, object]]:
        path = self.vault / name
        path.write_bytes(content)
        return self.cli("attach-images", "--message-id", "MSG1", flag, str(path))

    def assert_raw_html_attached(self, content: bytes, flag: str) -> None:
        code, result = self.attach_file(content, flag)
        self.assertEqual((code, result["images_captured"], result["unplaced"]), (0, 1, 0))
        self.assertEqual(result["id_check"], "skipped (raw html has no Doc id)")
        self.assertEqual((self.vault / result["images"][0]).read_bytes(), PNG_BYTES)

    def raw_page(self) -> bytes:
        anchor = "Fee analysis: Jane Doe demonstrated how net shares shifted toward web stores (00:12:01)."
        return base64.b64decode(html_export([anchor, "IMG"])["content"])

    def test_raw_html_export_is_attached(self) -> None:
        self.assert_raw_html_attached(self.raw_page(), "--html")

    def test_raw_html_export_is_accepted_by_html_json_alias(self) -> None:
        self.assert_raw_html_attached(self.raw_page(), "--html-json")

    def test_raw_html_with_bom_and_doctype_is_attached(self) -> None:
        self.assert_raw_html_attached(b"\xef\xbb\xbf\n<!DOCTYPE html>" + self.raw_page(), "--html")

    def test_json_wrapper_reports_id_check(self) -> None:
        _, result = self.attach(html_export(["Full summary.", "IMG"]))
        self.assertEqual(result["id_check"], "matched")

    def test_json_wrapper_without_id_reports_skipped_check(self) -> None:
        export = html_export(["Full summary.", "IMG"])
        del export["id"]
        _, result = self.attach(export)
        self.assertEqual(result["id_check"], "skipped (json has no Doc id)")

    def test_unreadable_export_raises_clear_error_and_records_nothing(self) -> None:
        for content in (b"just some text", b"", b"<persisted-output>Output too large", b"\x89PNG\r\n\xff", b"[1, 2]"):
            with self.subTest(content=content):
                with self.assertRaises(ValueError) as cm:
                    self.attach_file(content, name="export.txt")
                self.assertIs(type(cm.exception), ValueError)
                self.assertEqual(
                    str(cm.exception),
                    "expected a Drive text/html export (raw .html file or download_file_content json object), "
                    f"got path={str(self.vault / 'export.txt')!r} starting with {content[:40]!r}",
                )
        code, _ = self.attach_file(self.raw_page())
        self.assertEqual(code, 0)  # the failures above did not mark the entry as attached


class TestLedgerCommands(VaultTestCase):
    def test_known_ids_empty_vault(self) -> None:
        code, result = self.cli("known-ids")
        self.assertEqual(
            (code, result),
            (
                0,
                {
                    "high_water_epoch": None,
                    "message_ids": [],
                    "file_ids": [],
                    "wiki_candidate_thread_ids": [],
                    "pending_labels": {"wiki-ingested": [], "wiki-ignored": []},
                    "gemini_errors": [],
                },
            ),
        )

    def test_new_entries_are_pending_until_marked(self) -> None:
        self.write(three_tab_doc(), email_message())
        self.cli("record", "--message-id", "MSG9", "--status", "no_doc", "--reason", "none")
        _, before = self.cli("known-ids")
        self.assertEqual(before["pending_labels"], {"wiki-ingested": ["MSG1", "MSG9"], "wiki-ignored": []})
        code, result = self.cli("mark-labeled", "--label", "wiki-ingested", "--message-id", "MSG1", "MSG9")
        self.assertEqual((code, result), (0, {"gmail_label": "wiki-ingested", "message_ids": ["MSG1", "MSG9"]}))
        _, after = self.cli("known-ids")
        self.assertEqual(after["pending_labels"], {"wiki-ingested": [], "wiki-ignored": []})
        self.assertEqual(after["message_ids"], ["MSG1", "MSG9"])

    def test_skipping_a_labelled_entry_makes_it_pending_ignored(self) -> None:
        self.write(three_tab_doc(), email_message())
        self.cli("mark-labeled", "--label", "wiki-ingested", "--message-id", "MSG1")
        self.cli("set-status", "--message-id", "MSG1", "--status", "skipped")
        _, before = self.cli("known-ids")
        self.assertEqual(before["pending_labels"], {"wiki-ingested": [], "wiki-ignored": ["MSG1"]})
        self.cli("mark-labeled", "--label", "wiki-ignored", "--message-id", "MSG1")
        _, after = self.cli("known-ids")
        self.assertEqual(after["pending_labels"], {"wiki-ingested": [], "wiki-ignored": []})

    def test_mark_labeled_with_label_not_matching_status_raises(self) -> None:
        self.write(three_tab_doc(), email_message())
        with self.assertRaises(ValueError) as cm:
            self.cli("mark-labeled", "--label", "wiki-ignored", "--message-id", "MSG1")
        self.assertEqual(str(cm.exception), "label does not match ledger status, got label='wiki-ignored', mismatched=['MSG1']")

    def test_legacy_gmail_labeled_migrates_to_ingested_label(self) -> None:
        self.automated.mkdir()
        entry = {"status": "skipped", "gmail_labeled": True, "updated": "2026-10-01T00:00:00+00:00"}
        unlabeled = {"status": "fetched", "gmail_labeled": False, "updated": "2026-10-01T00:00:00+00:00"}
        (self.automated / "_ledger.json").write_text(json.dumps({"entries": {"OLD": entry, "NEW": unlabeled}}), encoding="utf-8")
        _, result = self.cli("known-ids")
        self.assertEqual(result["pending_labels"], {"wiki-ingested": ["NEW"], "wiki-ignored": ["OLD"]})

    def test_mark_labeled_unknown_id_raises(self) -> None:
        self.write(three_tab_doc(), email_message())
        with self.assertRaises(KeyError) as cm:
            self.cli("mark-labeled", "--label", "wiki-ingested", "--message-id", "MSG1", "NOPE")
        self.assertEqual(cm.exception.args[0], "message ids not in ledger, got unknown=['NOPE']")

    def test_known_ids_after_write_and_record(self) -> None:
        self.write(three_tab_doc(), email_message())
        self.cli("record", "--message-id", "MSG9", "--status", "gemini_error", "--reason", "too short", "--email-epoch-ms", "1791400000000")
        _, result = self.cli("known-ids")
        self.assertEqual(result["message_ids"], ["MSG1", "MSG9"])
        self.assertEqual(result["file_ids"], ["DOC1"])
        self.assertEqual(result["high_water_epoch"], 1_791_400_000 - 86_400)

    def test_set_status_updates_entry(self) -> None:
        self.write(three_tab_doc(), email_message())
        code, result = self.cli("set-status", "--message-id", "MSG1", "--status", "skipped")
        self.assertEqual((code, result["status"]), (0, "skipped"))

    def test_set_status_unknown_id_raises(self) -> None:
        with self.assertRaises(KeyError) as cm:
            self.cli("set-status", "--message-id", "NOPE", "--status", "ingested")
        self.assertEqual(cm.exception.args[0], "key not in ledger, got key='NOPE'")

    def test_rebuild_restores_lost_ledger(self) -> None:
        self.write(three_tab_doc(), email_message())
        (self.automated / "_ledger.json").unlink()
        _, result = self.cli("known-ids", "--rebuild")
        self.assertEqual(result["message_ids"], ["MSG1"])
        self.assertEqual(result["file_ids"], ["DOC1"])
        self.assertEqual(result["high_water_epoch"], 1_791_298_330 - 86_400)

    def test_vault_without_schema_is_a_usage_error(self) -> None:
        (self.vault / "SCHEMA.md").unlink()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = wga.run(["--vault", str(self.vault), "known-ids"])
        self.assertEqual(code, 2)
        self.assertEqual(err.getvalue().strip(), f"ERROR: {self.vault.resolve()} is not a vault (no SCHEMA.md)")


class TestLinkedEmailTypes(VaultTestCase):
    """wiki-candidate emails: general threads and Drive 'shared with you' files (ledger entries only)."""

    def register(self, email_type: str, message_id: str, thread_id: str, *extra: str) -> tuple[int, Dict[str, object]]:
        return self.cli(
            "register", "--type", email_type, "--message-id", message_id, "--thread-id", thread_id,
            "--subject", f"subject {message_id}", "--email-epoch-ms", "1799000000000", *extra,
        )

    def ledger(self) -> Dict[str, Dict[str, object]]:
        return json.loads((self.automated / "_ledger.json").read_text(encoding="utf-8"))["entries"]

    def test_existing_entries_default_to_gemini_notes(self) -> None:
        self.automated.mkdir()
        old = {"status": "ingested", "email_epoch": 1791000000, "updated": "2026-10-01T00:00:00+00:00"}
        (self.automated / "_ledger.json").write_text(json.dumps({"entries": {"OLD": old}}), encoding="utf-8")
        ledger = wga.load_ledger(self.automated)
        self.assertEqual(ledger.entries["OLD"].email_type, "gemini_notes")

    def test_register_general_email_writes_fileless_entry(self) -> None:
        code, result = self.register("general_email", "GM1", "TH1")
        self.assertEqual((code, result["key"]), (0, "GM1"))
        entry = self.ledger()["GM1"]
        self.assertEqual(
            (entry["status"], entry["email_type"], entry["thread_id"], "file" in entry),
            ("fetched", "general_email", "TH1", False),
        )
        self.assertEqual(sorted(self.automated.iterdir()), [self.automated / "_ledger.json"])

    def test_register_rejects_same_thread_twice(self) -> None:
        self.register("general_email", "GM1", "TH1")
        code, result = self.register("general_email", "GM2", "TH1")
        self.assertEqual((code, result["reason"]), (3, "thread already in ledger"))

    def test_shared_files_are_keyed_per_file(self) -> None:
        _, first = self.register("shared_with_you_email", "SH1", "TS1", "--drive-file-id", "F1", "--mime-type", "application/pdf")
        _, second = self.register("shared_with_you_email", "SH1", "TS1", "--drive-file-id", "F2")
        self.assertEqual((first["key"], second["key"]), ("SH1:F1", "SH1:F2"))
        _, known = self.cli("known-ids")
        self.assertEqual((known["message_ids"], known["file_ids"]), (["SH1"], ["F1", "F2"]))

    def test_register_rejects_known_drive_file(self) -> None:
        self.register("shared_with_you_email", "SH1", "TS1", "--drive-file-id", "F1")
        code, result = self.register("shared_with_you_email", "SH2", "TS2", "--drive-file-id", "F1")
        self.assertEqual((code, result["reason"]), (3, "drive file already in ledger"))

    def test_register_shared_without_file_id_raises(self) -> None:
        with self.assertRaises(ValueError) as cm:
            self.register("shared_with_you_email", "SH1", "TS1")
        self.assertEqual(str(cm.exception), "shared_with_you_email needs --drive-file-id, got args.drive_file_id=None")

    def test_message_label_is_ignored_only_when_every_file_is_declined(self) -> None:
        self.register("shared_with_you_email", "SH1", "TS1", "--drive-file-id", "F1")
        self.register("shared_with_you_email", "SH1", "TS1", "--drive-file-id", "F2")
        self.cli("set-status", "--message-id", "SH1:F1", "--status", "skipped")
        _, partly = self.cli("known-ids")
        self.assertEqual(partly["pending_labels"], {"wiki-ingested": ["SH1"], "wiki-ignored": []})
        self.cli("set-status", "--message-id", "SH1:F2", "--status", "skipped")
        _, fully = self.cli("known-ids")
        self.assertEqual(fully["pending_labels"], {"wiki-ingested": [], "wiki-ignored": ["SH1"]})
        code, _ = self.cli("mark-labeled", "--label", "wiki-ignored", "--message-id", "SH1")
        self.assertEqual(code, 0)
        self.assertEqual({e["gmail_label"] for e in self.ledger().values()}, {"wiki-ignored"})

    def test_unsupported_share_is_labelled_ignored(self) -> None:
        self.cli(
            "record", "--message-id", "SH9", "--status", "unsupported", "--reason", "video/mp4",
            "--type", "shared_with_you_email",
        )
        _, known = self.cli("known-ids")
        self.assertEqual(known["pending_labels"], {"wiki-ingested": [], "wiki-ignored": ["SH9"]})

    def test_no_access_share_is_keyed_per_file(self) -> None:
        _, result = self.cli(
            "record", "--message-id", "SH8", "--status", "no_access", "--reason", "403",
            "--type", "shared_with_you_email", "--file-id", "F8",
        )
        self.assertEqual(result["key"], "SH8:F8")

    def test_high_water_ignores_tagged_emails(self) -> None:
        self.write(three_tab_doc(), email_message())
        self.register("general_email", "GM1", "TH1")
        _, known = self.cli("known-ids")
        self.assertEqual(known["high_water_epoch"], 1_791_298_330 - 86_400)
        self.assertEqual(known["wiki_candidate_thread_ids"], ["TH1"])


if __name__ == "__main__":
    unittest.main()
