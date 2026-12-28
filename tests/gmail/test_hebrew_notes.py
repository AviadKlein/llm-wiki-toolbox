"""Gemini notes taken in Hebrew: email parsing, Hebrew Doc tabs, the asset, and re-capturing a wrong
``gemini_error`` entry. All fixtures are synthetic (invented names, ids and text)."""
from __future__ import annotations

from typing import Dict, Optional
import json
import unittest

from tests.gmail.test_gmail_sync import MOJIBAKE_MEMO, VaultTestCase, email_message, three_tab_doc, thread, wga

HEBREW_TITLE = "Dana/Omer - weekly - 2026/12/21 09:59 IST - Notes by Gemini"


def hebrew_doc(
    title: str = HEBREW_TITLE,
    file_id: str = "HEDOC1",
    end_line: Optional[str] = None,
    quick_heading: Optional[str] = None,
) -> Dict[str, str]:
    """A Hebrew Gemini Doc as Drive read_file_content returns it (summary tab + transcript tab)."""
    quick = [f"# **✍️ {quick_heading}**", "נקודה מהירה ראשונה."] if quick_heading else []
    content = "\n".join([
        *quick,
        f"# **{MOJIBAKE_MEMO} סיכום**",
        " דצמ׳ 21, 2026",
        "## **Dana/Omer - weekly**",
        "הוזמנו [Dana Levi](mailto:dana@example.com) [Omer Tal](mailto:omer@example.com)",
        "קבצים מצורפים [Dana/Omer - weekly](https://example.com/event)",
        "תוצרי הפגישה [תמליל](?tab=t.1) [הסיכום של Gemini לפגישה (אנגלית)](https://docs.google.com/document/d/ENDOC1/edit)",
        "### **סיכום**",
        "דנה ועומר סקרו את תוכנית הרבעון.",
        "### **החלטות**",
        "## **דברים שהוסכמו**",
        "* להעביר את הדוח ליום חמישי.",
        "### **מה הלאה?**",
        "* [ ] דנה: לשלוח טיוטה.",
        "### **פרטים**",
        "* דיון קצר על לוחות זמנים.",
        f"# **{MOJIBAKE_MEMO} תמליל**",
        "## **Dana/Omer - weekly - תמליל**",
        "### **00:00:01**",
        "**Dana Levi:** בוקר טוב, נתחיל.",
        "### **00:00:42**",
        "**Omer Tal:** בסדר גמור.",
        *([end_line] if end_line else []),
    ])
    return {"fileContent": content, "title": title, "viewUrl": f"https://docs.google.com/document/d/{file_id}/edit?usp=drivesdk"}


def hebrew_email(message_id: str = "HEMSG1", titled: bool = True) -> Dict[str, str]:
    heading = "Notes from “Dana/Omer - weekly”" if titled else "Notes from meeting Dec 21, 2026 at 9:59 AM IST"
    body = (
        f"{heading}\n\nFor this meeting, notes were taken in Hebrew. Open the notes document to read them.\n\n"
        "Meeting records Document Notes by Gemini\n"
    )
    message = email_message(message_id=message_id, thread_id=f"T-{message_id}", epoch_ms=1_798_444_800_000, body=body)
    message["subject"] = "Notes: “Dana/Omer - weekly” Dec 21, 2026" if titled else "Notes: meeting Dec 21, 2026"
    return message


class TestHebrewEmail(unittest.TestCase):
    def email(self, message: Dict[str, str]) -> object:
        return wga.EmailMessage(message_id=message["id"], thread_id=message["threadId"], subject=message["subject"],
                                body=message["plaintextBody"], epoch=int(message["internalDate"]) // 1000)

    def test_notes_language_from_body(self) -> None:
        email = self.email(hebrew_email())
        self.assertEqual((email.notes_language, email.meeting_title, email.untitled_meeting), ("he", "Dana/Omer - weekly", False))

    def test_hebrew_line_is_not_a_gemini_problem(self) -> None:
        self.assertIsNone(self.email(hebrew_email()).problem)

    def test_untitled_meeting(self) -> None:
        email = self.email(hebrew_email(titled=False))
        self.assertEqual(
            (email.meeting_title, email.untitled_meeting, email.notes_language),
            ("Meeting Dec 21, 2026 at 9:59 AM IST", True, "he"),
        )

    def test_title_from_body_when_subject_has_none(self) -> None:
        message = hebrew_email()
        message["subject"] = "Meeting notes"
        self.assertEqual(self.email(message).meeting_title, "Dana/Omer - weekly")

    def test_english_email_states_no_language(self) -> None:
        email = self.email(email_message())
        self.assertEqual((email.notes_language, email.untitled_meeting, email.meeting_title), (None, False, "Roadmap review: finalize"))


class TestHebrewTabs(unittest.TestCase):
    def test_summary_and_transcript_tabs(self) -> None:
        tabs = wga.split_tabs(hebrew_doc()["fileContent"])
        self.assertEqual(list(tabs), ["full_notes", "transcript"])
        self.assertIn("### **החלטות**", tabs["full_notes"])
        self.assertIn("**Omer Tal:** בסדר גמור.", tabs["transcript"])

    def test_doc_language(self) -> None:
        self.assertEqual((wga.doc_language(hebrew_doc()["fileContent"]), wga.doc_language(three_tab_doc()["fileContent"])), ("he", "en"))

    def test_normalize_keeps_hebrew_and_drops_mojibake(self) -> None:
        self.assertEqual(wga.normalize_tab_name(f"**{MOJIBAKE_MEMO} תמליל**  "), "תמליל")

    def test_unknown_leading_hebrew_tab_becomes_quick_notes(self) -> None:
        warnings: list[str] = []
        tabs = wga.split_tabs(hebrew_doc(quick_heading="נקודות עיקריות")["fileContent"], warnings)
        self.assertEqual(list(tabs), ["quick_notes", "full_notes", "transcript"])
        self.assertEqual(warnings, ["Doc tab 'נקודות עיקריות' not recognised; treated as Quick notes"])

    def test_unknown_transcript_heading_detected_by_timestamps(self) -> None:
        warnings: list[str] = []
        content = hebrew_doc()["fileContent"].replace("תמליל**", "רישום השיחה**", 1)
        tabs = wga.split_tabs(content, warnings)
        self.assertEqual(list(tabs), ["full_notes", "transcript"])
        self.assertEqual(warnings, ["Doc tab 'רישום השיחה' not recognised; treated as Transcript"])

    def test_clashing_unknown_headings_are_not_merged(self) -> None:
        self.assertEqual(wga.split_tabs("# 🙂\na\n# 🙃\nb"), {"untitled": "a", "untitled_2": "b"})

    def test_transcript_complete(self) -> None:
        self.assertEqual(
            [
                wga.transcript_complete("x\nTranscription ended after 00:10:00", "en"),
                wga.transcript_complete("x", "en"),
                wga.transcript_complete("x\n### **התמלול הסתיים אחרי 00:10:00**", "he"),
                wga.transcript_complete("x", "he"),
                wga.transcript_complete("", "he"),
            ],
            [True, False, True, None, False],
        )


class TestHebrewWrite(VaultTestCase):
    def test_hebrew_doc_writes_same_tab_structure(self) -> None:
        code, result = self.write(hebrew_doc(), hebrew_email())
        self.assertEqual(code, 0)
        self.assertEqual(
            {key: result[key] for key in ("status", "tabs", "notes_language", "transcript_complete", "recaptured")},
            {"status": "fetched", "tabs": ["full_notes", "transcript"], "notes_language": "he", "transcript_complete": None, "recaptured": False},
        )
        self.assertNotIn("Doc has no Transcript tab", result["gemini_warnings"])
        asset = self.vault / result["file"]
        fields = wga.read_frontmatter(asset)
        self.assertEqual(
            {key: fields[key] for key in ("notes_language", "transcript_complete", "meeting_title", "meeting_datetime")},
            {"notes_language": "he", "transcript_complete": "null", "meeting_title": "Dana/Omer - weekly", "meeting_datetime": "2026-12-21 09:59 IST"},
        )
        text = asset.read_text(encoding="utf-8")
        self.assertIn("# Full notes\n\nדצמ׳ 21, 2026", text)
        self.assertIn("# Transcript\n\n## **Dana/Omer - weekly - תמליל**", text)
        self.assertNotIn("ð", text)

    def test_hebrew_end_line_marks_transcript_complete(self) -> None:
        _, result = self.write(hebrew_doc(end_line="### **התמלול הסתיים אחרי 00:31:07**"), hebrew_email())
        self.assertTrue(result["transcript_complete"])

    def test_english_asset_records_notes_language_en(self) -> None:
        _, result = self.write(three_tab_doc(), email_message())
        self.assertEqual(wga.read_frontmatter(self.vault / result["file"])["notes_language"], "en")

    def test_inspect_email_reports_language_and_untitled(self) -> None:
        email_path = self.dump("email.json", thread([hebrew_email(titled=False)]))
        code, result = self.cli("inspect-email", "--email-json", str(email_path), "--message-id", "HEMSG1")
        self.assertEqual(
            (code, result["notes_language"], result["untitled_meeting"], result["gemini_problem"], result["meeting_title"]),
            (0, "he", True, None, "Meeting Dec 21, 2026 at 9:59 AM IST"),
        )


class TestRecapture(VaultTestCase):
    def record_wrong_error(self, message_id: str = "HEMSG1", file_id: str = "HEDOC1") -> None:
        """The entry an older toolbox wrote for a Hebrew Doc it could not read."""
        code, _ = self.cli("record", "--message-id", message_id, "--status", "gemini_error", "--reason", "Doc has no Transcript tab",
                           "--file-id", file_id, "--thread-id", f"T-{message_id}", "--email-epoch-ms", "1798444800000")
        self.assertEqual(code, 0)

    def write_recapture(self, doc: Dict[str, str], message: Dict[str, str]) -> tuple[int, Dict[str, object]]:
        doc_path = self.dump(f"doc-{message['id']}.json", doc)
        email_path = self.dump(f"email-{message['id']}.json", thread([message]))
        return self.cli("write", "--email-json", str(email_path), "--message-id", message["id"], "--doc-json", str(doc_path), "--recapture")

    def test_known_ids_lists_gemini_errors(self) -> None:
        self.record_wrong_error()
        _, result = self.cli("known-ids")
        self.assertEqual(result["gemini_errors"], ["HEMSG1"])

    def test_plain_write_over_gemini_error_is_duplicate_with_hint(self) -> None:
        self.record_wrong_error()
        code, result = self.write(hebrew_doc(), hebrew_email())
        self.assertEqual(
            (code, result["status"], result["reason"]),
            (3, "duplicate", "message or file id already in ledger; it is a gemini_error entry: rerun with --recapture to replace it"),
        )
        self.assertFalse(list(self.automated.glob("*.md")))

    def test_recapture_replaces_gemini_error_entry(self) -> None:
        self.record_wrong_error()
        code, result = self.write_recapture(hebrew_doc(), hebrew_email())
        self.assertEqual((code, result["status"], result["recaptured"]), (0, "fetched", True))
        entries = json.loads((self.automated / "_ledger.json").read_text(encoding="utf-8"))["entries"]
        self.assertEqual(list(entries), ["HEMSG1"])
        self.assertEqual((entries["HEMSG1"]["status"], entries["HEMSG1"]["file"]),
                         ("fetched", "automated/Dana_Omer - weekly - 2026_12_21 09_59 IST - Notes by Gemini.md"))

    def test_recapture_refuses_fetched_entry(self) -> None:
        self.write(hebrew_doc(), hebrew_email())
        code, result = self.write_recapture(hebrew_doc(), hebrew_email())
        self.assertEqual((code, result["reason"]), (3, "--recapture only replaces a gemini_error entry; message is status 'fetched'"))

    def test_recapture_refuses_unknown_message(self) -> None:
        code, result = self.write_recapture(hebrew_doc(), hebrew_email())
        self.assertEqual((code, result["reason"]), (3, "--recapture only replaces a gemini_error entry; message is not in the ledger"))
        self.assertFalse(list(self.automated.glob("*.md")))

    def test_recapture_keeps_duplicate_protection_for_doc_of_another_message(self) -> None:
        self.write(hebrew_doc(), hebrew_email(message_id="HEMSG0"))
        self.record_wrong_error()
        code, result = self.write_recapture(hebrew_doc(), hebrew_email())
        self.assertEqual((code, result["status"]), (3, "duplicate"))
