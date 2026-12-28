"""Ledger and email models plus the constants shared by the Gmail add-on."""
from __future__ import annotations

import re
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field, model_validator

AUTOMATED_DIRNAME = "automated"
INGESTED_LABEL = "wiki-ingested"
IGNORED_LABEL = "wiki-ignored"
LEDGER_FILENAME = "_ledger.json"
HIGH_WATER_OVERLAP_SECONDS = 86_400
FORBIDDEN_FILENAME_CHARACTERS = re.compile(r'[/\\:?*"<>|]')
DOC_ID_PATTERN = re.compile(r"/d/([A-Za-z0-9_-]+)")
TRANSCRIPT_END_MARKER = "Transcription ended after"
# read_file_content returns text only; images pasted into the Doc can at best
# surface as markup / remote links, never as files. Detect so nothing is lost silently.
# Each alternative consumes the whole reference, so a markdown/HTML image hosted
# on googleusercontent is counted once, not twice.
EMBEDDED_IMAGE_PATTERN = re.compile(r'<img\b[^>]*?src="data:image/([\w+.-]+);base64,([^"]+)"[^>]*>', re.IGNORECASE)
HTML_START_PATTERN = re.compile(r"\s*<(?:!doctype\s+html|html|head|meta|body)\b", re.IGNORECASE)
REMOTE_IMAGE_PATTERN = re.compile(r'<img\b[^>]*?src="https?://', re.IGNORECASE)
ANCHOR_LENGTHS: Tuple[int, ...] = (60, 40, 25)
IMAGE_MARKER_PATTERN = re.compile(
    r"!\[\[[^\]]*\]\]|!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>|https?://\S*googleusercontent\.com/\S*",
    re.IGNORECASE,
)
GENERATED_AT_PATTERN = re.compile(r"auto-generated on (.+?) and may", re.IGNORECASE)
SUBJECT_TITLE_PATTERN = re.compile(r"Notes:\s*[“\"](.+)[”\"]\s*(.*)$")
EMAIL_QUICK_NOTES_PATTERN = re.compile(r"\nQuick Notes\n(.*?)\n(?:Meeting records|Is the content of this email helpful)", re.DOTALL)
GEMINI_PROBLEM_PATTERNS: Tuple[str, ...] = (
    r"could(?:n['’]t| not) (?:be )?(?:generate|create|take)",
    r"(?:was|were)n['’]t able to",
    r"unable to (?:generate|create|take|produce)",
    r"not enough (?:conversation|speech|content|discussion)",
    r"(?:unsupported|isn['’]t supported|not supported) language",
    r"transcript (?:is|was)n['’]t available",
    r"no transcript (?:is |was )?available",
    r"too short to",
)
# A problem sentence must be about the notes themselves, not a meeting topic
# ("John was unable to generate reports" is content, not a Gemini failure).
GEMINI_SUBJECT_PATTERN = re.compile(r"\b(?:notes|gemini|transcript|transcription|summary)\b", re.IGNORECASE)
TAB_KEYS: Dict[str, str] = {
    "quick notes": "quick_notes",
    "full notes": "full_notes",
    "notes": "full_notes",
    "transcript": "transcript",
}
TAB_HEADINGS: Dict[str, str] = {
    "quick_notes": "Quick notes",
    "full_notes": "Full notes",
    "transcript": "Transcript",
}

LedgerStatus = Literal[
    "fetched", "skipped", "ingested", "gemini_error", "no_doc", "manual_duplicate", "unsupported", "no_access"
]
EmailType = Literal["gemini_notes", "shared_with_you_email", "general_email"]
LINKED_EMAIL_TYPES: Tuple[str, ...] = ("shared_with_you_email", "general_email")
RECORD_STATUSES: Tuple[str, ...] = ("gemini_error", "no_doc", "manual_duplicate", "unsupported", "no_access")
# Exclusive Gmail labels: 'wiki-ignored' = declined or nothing ingestible, 'wiki-ingested' = any other known email.
GmailLabel = Literal["wiki-ingested", "wiki-ignored"]
IGNORED_STATUSES: Tuple[str, ...] = ("skipped", "unsupported")
KEY_SEPARATOR = ":"


class LedgerEntry(BaseModel):
    """One processed email (or, for shared-with-you emails, one shared file), keyed as described in the module doc."""

    status: LedgerStatus = Field(description="Lifecycle state of this item")
    email_type: EmailType = Field(default="gemini_notes", description="Which email type registry row produced it")
    subject: Optional[str] = Field(default=None, description="Email subject / shared file title (linked types)")
    mime_type: Optional[str] = Field(default=None, description="Drive mimeType of a shared file")
    drive_file_id: Optional[str] = Field(default=None, description="Immutable Drive id of the notes Doc / shared file")
    thread_id: Optional[str] = Field(default=None, description="Gmail thread id (provenance only)")
    file: Optional[str] = Field(default=None, description="Asset path relative to raw/assets/")
    reason: Optional[str] = Field(default=None, description="Why the item was not fetched / why it failed")
    email_epoch: Optional[int] = Field(default=None, ge=0, description="Gmail internalDate in seconds")
    gmail_label: Optional[GmailLabel] = Field(default=None, description="Label applied in Gmail (with mark-read); None = not yet")
    images: Optional[List[str]] = Field(default=None, description="Screenshots saved to raw/images/ (None = not attempted)")
    updated: str = Field(description="ISO-8601 UTC timestamp of the last change")

    @model_validator(mode="before")
    @classmethod
    def migrate_gmail_labeled(cls, data: object) -> object:
        """Ledgers before 2026-10-19 stored ``gmail_labeled: true``, which always meant 'wiki-ingested'."""
        if isinstance(data, dict) and "gmail_labeled" in data:
            labeled = data["gmail_labeled"]
            data = {key: value for key, value in data.items() if key != "gmail_labeled"}
            if labeled and data.get("gmail_label") is None:
                data["gmail_label"] = INGESTED_LABEL
        return data

    @property
    def expected_label(self) -> GmailLabel:
        return IGNORED_LABEL if self.status in IGNORED_STATUSES else INGESTED_LABEL


def message_id_of(key: str) -> str:
    """The Gmail message id behind a ledger key (``<message id>`` or ``<message id>:<drive file id>``)."""
    return key.split(KEY_SEPARATOR, 1)[0]


def entry_key(message_id: str, email_type: str, drive_file_id: Optional[str]) -> str:
    return f"{message_id}{KEY_SEPARATOR}{drive_file_id}" if email_type == "shared_with_you_email" and drive_file_id else message_id


class Ledger(BaseModel):
    """Persistent record of every email (and shared file) the automation has seen."""

    entries: Dict[str, LedgerEntry] = Field(default_factory=dict)

    @property
    def message_ids(self) -> List[str]:
        return sorted({message_id_of(key) for key in self.entries})

    @property
    def file_ids(self) -> List[str]:
        return sorted({entry.drive_file_id for entry in self.entries.values() if entry.drive_file_id})

    @property
    def wiki_candidate_thread_ids(self) -> List[str]:
        return sorted({e.thread_id for e in self.entries.values() if e.email_type == "general_email" and e.thread_id})

    def keys_for_message(self, message_id: str) -> List[str]:
        return sorted(key for key in self.entries if message_id_of(key) == message_id)

    def expected_label_for_message(self, message_id: str) -> GmailLabel:
        """One Gmail label per message: 'wiki-ignored' only when every entry of the message is declined/unsupported."""
        labels = {self.entries[key].expected_label for key in self.keys_for_message(message_id)}
        return IGNORED_LABEL if labels == {IGNORED_LABEL} else INGESTED_LABEL

    @property
    def pending_labels(self) -> Dict[str, List[str]]:
        """Message ids whose Gmail label is missing or no longer matches their status, keyed by the label to apply."""
        pending: Dict[str, List[str]] = {INGESTED_LABEL: [], IGNORED_LABEL: []}
        for message_id in self.message_ids:
            expected = self.expected_label_for_message(message_id)
            if any(self.entries[key].gmail_label != expected for key in self.keys_for_message(message_id)):
                pending[expected].append(message_id)
        return pending

    @property
    def high_water_epoch(self) -> Optional[int]:
        """Gmail ``after:`` bound for the Gemini query; tagged emails are excluded (a label can land on any old email)."""
        epochs = [
            entry.email_epoch
            for entry in self.entries.values()
            if entry.email_epoch is not None and entry.email_type == "gemini_notes"
        ]
        return max(epochs) - HIGH_WATER_OVERLAP_SECONDS if epochs else None


class EmailMessage(BaseModel):
    """The fields of one Gmail message this script relies on."""

    message_id: str
    thread_id: str
    subject: str
    body: str
    epoch: int = Field(ge=0)

    @property
    def meeting_title(self) -> str:
        match = SUBJECT_TITLE_PATTERN.search(self.subject)
        return match.group(1).strip() if match else self.subject.strip()

    @property
    def generated_at(self) -> Optional[str]:
        match = GENERATED_AT_PATTERN.search(" ".join(self.body.split()))
        return match.group(1).strip() if match else None

    @property
    def quick_notes(self) -> Optional[str]:
        match = EMAIL_QUICK_NOTES_PATTERN.search(self.body)
        return match.group(1).strip() if match else None

    @property
    def problem(self) -> Optional[str]:
        from llm_wiki_toolbox.gmail.parse import detect_gemini_problem

        return detect_gemini_problem(self.body)

