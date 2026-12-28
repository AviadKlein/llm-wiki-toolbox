"""One function per ``llm-wiki gmail`` subcommand; each returns ``(exit code, JSON payload)``."""
from __future__ import annotations

import base64
import json
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from llm_wiki_toolbox.fsops import posix_relative, write_bytes_atomic, write_text_atomic
from llm_wiki_toolbox.gmail.ledger import load_ledger, rebuild_ledger_from_assets, save_ledger
from llm_wiki_toolbox.gmail.models import (
    AUTOMATED_DIRNAME,
    DOC_ID_PATTERN,
    HTML_START_PATTERN,
    IGNORED_LABEL,
    INGESTED_LABEL,
    LINKED_EMAIL_TYPES,
    RECORD_STATUSES,
    REMOTE_IMAGE_PATTERN,
    EmailMessage,
    GmailLabel,
    Ledger,
    LedgerEntry,
    LedgerStatus,
    entry_key,
    message_id_of,
)
from llm_wiki_toolbox.gmail.parse import (
    NOTES_KEYS,
    count_image_references,
    detect_gemini_problem,
    doc_language,
    extract_embedded_images,
    image_warning,
    parse_doc_datetime,
    place_image_links,
    render_asset,
    sanitize_filename,
    set_frontmatter_fields,
    split_tabs,
    transcript_complete,
    utc_now,
)


def command_known_ids(automated: Path, rebuild: bool) -> Tuple[int, Dict[str, object]]:
    ledger = load_ledger(automated)
    if rebuild and automated.is_dir():
        ledger = rebuild_ledger_from_assets(automated, ledger)
        save_ledger(automated, ledger)
    return 0, {
        "high_water_epoch": ledger.high_water_epoch,
        "message_ids": ledger.message_ids,
        "file_ids": ledger.file_ids,
        "wiki_candidate_thread_ids": ledger.wiki_candidate_thread_ids,
        "pending_labels": ledger.pending_labels,
        "gemini_errors": sorted(key for key, entry in ledger.entries.items() if entry.status == "gemini_error"),
    }


def command_inspect_email(email: EmailMessage) -> Tuple[int, Dict[str, object]]:
    return 0, {
        "message_id": email.message_id,
        "thread_id": email.thread_id,
        "meeting_title": email.meeting_title,
        "generated_at": email.generated_at,
        "email_epoch": email.epoch,
        "email_utc": datetime.fromtimestamp(email.epoch, timezone.utc).isoformat(),
        "has_quick_notes": email.quick_notes is not None,
        "gemini_problem": email.problem,
        "notes_language": email.notes_language,
        "untitled_meeting": email.untitled_meeting,
    }


def record_entry(automated: Path, message_id: str, entry: LedgerEntry) -> None:
    ledger = load_ledger(automated)
    save_ledger(automated, Ledger(entries={**ledger.entries, message_id: entry}))


def command_write(automated: Path, email: EmailMessage, doc_json: Path, recapture: bool = False) -> Tuple[int, Dict[str, object]]:
    """Write one meeting asset and its ledger entry.

    Args:
        recapture: replace this message's ``gemini_error`` entry (e.g. one recorded because a Hebrew Doc
            was not recognised). Any other existing entry, or the Doc known under another message, is
            still a duplicate.
    """
    doc: Dict[str, str] = json.loads(doc_json.read_text(encoding="utf-8"))
    for key in ("fileContent", "title"):
        if key not in doc:
            raise ValueError(f"doc json is missing {key=}; expected Drive.read_file_content output")
    id_match = DOC_ID_PATTERN.search(doc.get("viewUrl", ""))
    if id_match is None:
        raise ValueError(f"cannot read a Drive file id from viewUrl={doc.get('viewUrl')!r}")
    file_id = id_match.group(1)

    ledger = load_ledger(automated)
    previous = ledger.entries.get(email.message_id)
    replacing = recapture and previous is not None and previous.status == "gemini_error"
    if recapture and not replacing:
        state = "not in the ledger" if previous is None else f"status {previous.status!r}"
        return 3, {"status": "duplicate", "reason": f"--recapture only replaces a gemini_error entry; message is {state}",
                   "message_id": email.message_id, "drive_file_id": file_id}
    other_entries = {key: entry for key, entry in ledger.entries.items() if not (replacing and key == email.message_id)}
    other_file_ids = {entry.drive_file_id for entry in other_entries.values() if entry.drive_file_id}
    if (not replacing and email.message_id in ledger.message_ids) or file_id in other_file_ids:
        reason = "message or file id already in ledger"
        if previous is not None and previous.status == "gemini_error" and not recapture:
            reason += "; it is a gemini_error entry: rerun with --recapture to replace it"
        return 3, {"status": "duplicate", "reason": reason, "message_id": email.message_id, "drive_file_id": file_id}

    filename = sanitize_filename(doc["title"])
    manual_copy = automated.parent / filename
    target = automated / filename
    base_entry = {"drive_file_id": file_id, "thread_id": email.thread_id, "email_epoch": email.epoch, "updated": utc_now()}
    if manual_copy.exists() or target.exists():
        existing = manual_copy if manual_copy.exists() else target
        reason = f"file already exists: raw/assets/{existing.relative_to(automated.parent)}"
        record_entry(automated, email.message_id, LedgerEntry(status="manual_duplicate", reason=reason, **base_entry))
        return 3, {"status": "manual_duplicate", "reason": reason, "message_id": email.message_id}

    tab_warnings: List[str] = []
    tabs = split_tabs(doc["fileContent"], tab_warnings)
    language = doc_language(doc["fileContent"])
    other_tabs = [key for key, body in tabs.items() if key not in (*NOTES_KEYS, "transcript", "preamble") and body]
    has_notes = any(key in tabs for key in NOTES_KEYS) or bool(other_tabs) or email.quick_notes is not None
    doc_problem = detect_gemini_problem(doc["fileContent"][:5000])
    warnings = [w for w in (email.problem, doc_problem) if w] + tab_warnings
    if "transcript" not in tabs:
        warnings.append("Doc has no Transcript tab")
    image_count = count_image_references(doc["fileContent"])
    if image_count:
        warnings.append(image_warning(image_count))
    if not has_notes and "transcript" not in tabs:
        reason = "; ".join(warnings) or "Doc has neither notes nor transcript"
        record_entry(automated, email.message_id, LedgerEntry(status="gemini_error", reason=reason, **base_entry))
        return 4, {"status": "gemini_error", "reason": reason, "message_id": email.message_id}

    automated.mkdir(parents=True, exist_ok=True)
    if target.resolve().parent != automated.resolve():
        raise ValueError(f"refusing to write outside {automated}: {target}")
    write_text_atomic(target, render_asset(email, doc, file_id, tabs, warnings))
    relative = f"{AUTOMATED_DIRNAME}/{filename}"
    record_entry(automated, email.message_id, LedgerEntry(status="fetched", file=relative, reason="; ".join(warnings) or None, **base_entry))
    transcript = tabs.get("transcript", "")
    return 0, {
        "status": "fetched",
        "file": f"raw/assets/{relative}",
        "meeting_title": email.meeting_title,
        "meeting_datetime": parse_doc_datetime(doc["title"]),
        "message_id": email.message_id,
        "drive_file_id": file_id,
        "tabs": [k for k in tabs if k != "preamble"],
        "transcript_characters": len(transcript),
        "transcript_complete": transcript_complete(transcript, language),
        "notes_language": language,
        "recaptured": replacing,
        "has_images": image_count > 0,
        "gemini_warnings": warnings,
    }


def command_record(automated: Path, args: Namespace) -> Tuple[int, Dict[str, object]]:
    if args.status not in RECORD_STATUSES:
        raise ValueError(f"record only accepts {'|'.join(RECORD_STATUSES)}, got {args.status=}")
    entry = LedgerEntry(
        status=args.status,
        email_type=args.type,
        subject=args.subject,
        reason=args.reason,
        drive_file_id=args.file_id,
        thread_id=args.thread_id,
        email_epoch=args.email_epoch_ms // 1000 if args.email_epoch_ms is not None else None,
        updated=utc_now(),
    )
    key = entry_key(args.message_id, args.type, args.file_id)
    record_entry(automated, key, entry)
    return 0, {"status": args.status, "key": key, "message_id": args.message_id}


def command_register(automated: Path, args: Namespace) -> Tuple[int, Dict[str, object]]:
    """Record a linked-source email (or one shared file) as ``fetched`` — no asset is written."""
    if args.type not in LINKED_EMAIL_TYPES:
        raise ValueError(f"register only accepts {'|'.join(LINKED_EMAIL_TYPES)}, got {args.type=}")
    if args.type == "shared_with_you_email" and not args.drive_file_id:
        raise ValueError(f"shared_with_you_email needs --drive-file-id, got {args.drive_file_id=}")
    ledger = load_ledger(automated)
    key = entry_key(args.message_id, args.type, args.drive_file_id)
    duplicate_reason = (
        "key already in ledger" if key in ledger.entries
        else "drive file already in ledger" if args.drive_file_id and args.drive_file_id in ledger.file_ids
        else "thread already in ledger" if args.type == "general_email" and args.thread_id in ledger.wiki_candidate_thread_ids
        else None
    )
    if duplicate_reason:
        return 3, {"status": "duplicate", "reason": duplicate_reason, "key": key}
    entry = LedgerEntry(
        status="fetched",
        email_type=args.type,
        subject=args.subject,
        mime_type=args.mime_type,
        drive_file_id=args.drive_file_id,
        thread_id=args.thread_id,
        email_epoch=args.email_epoch_ms // 1000,
        updated=utc_now(),
    )
    record_entry(automated, key, entry)
    return 0, {"status": "fetched", "key": key, "email_type": args.type, "subject": args.subject}


def command_set_status(automated: Path, key: str, status: LedgerStatus) -> Tuple[int, Dict[str, object]]:
    ledger = load_ledger(automated)
    if key not in ledger.entries:
        raise KeyError(f"key not in ledger, got {key=}")
    updated = ledger.entries[key].model_copy(update={"status": status, "updated": utc_now()})
    save_ledger(automated, Ledger(entries={**ledger.entries, key: updated}))
    return 0, {"status": status, "key": key, "message_id": message_id_of(key), "file": updated.file}


def _read_html_export(path: Path, expected_id: Optional[str]) -> Tuple[str, str]:
    """Return ``(page, id_check)`` from a saved Drive text/html export.

    The connector's result is saved either as the raw ``.html`` page or as the JSON object
    ``{"id", "mimeType", "content": <base64 html>}``; the shape is detected from the content. Only the
    JSON names its Doc, so only there can the id be compared with ``expected_id``.
    """
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
        if HTML_START_PATTERN.match(text):
            return text, "skipped (raw html has no Doc id)"
        payload = json.loads(text)
    except ValueError:  # UnicodeDecodeError or JSONDecodeError: neither shape
        payload = None
    if not isinstance(payload, dict):
        raise ValueError(
            "expected a Drive text/html export (raw .html file or download_file_content json object), "
            f"got path={str(path)!r} starting with {raw[:40]!r}"
        )
    if payload.get("mimeType") != "text/html" or "content" not in payload:
        raise ValueError(f"expected Drive download_file_content text/html json, got mimeType={payload.get('mimeType')!r}")
    doc_id = payload.get("id")
    if expected_id and doc_id not in (None, expected_id):
        raise ValueError(f"html export is for another Doc, got id={doc_id!r}, expected {expected_id!r}")
    id_check = (
        "skipped (json has no Doc id)" if doc_id is None
        else "matched" if expected_id
        else "skipped (ledger entry has no Doc id)"
    )
    return base64.b64decode(payload["content"]).decode("utf-8"), id_check


def command_attach_images(automated: Path, message_id: str, html_export: Path) -> Tuple[int, Dict[str, object]]:
    """Save the Doc's embedded screenshots to raw/images/ and link them inline in the asset."""
    ledger = load_ledger(automated)
    if message_id not in ledger.entries:
        raise KeyError(f"message id not in ledger, got {message_id=}")
    entry = ledger.entries[message_id]
    if entry.file is None:
        raise ValueError(f"ledger entry has no asset file, got {message_id=} status={entry.status!r}")
    if entry.images is not None:
        return 3, {"status": "duplicate", "reason": "images already attached", "images": entry.images}
    page, id_check = _read_html_export(html_export, entry.drive_file_id)
    images = extract_embedded_images(page)
    remote_only = len(REMOTE_IMAGE_PATTERN.findall(page))
    asset = automated.parent / entry.file
    images_dir = automated.parent.parent / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(entry.file).stem
    saved: List[str] = []
    links: List[Tuple[str, str]] = []
    for number, (extension, data, preceding) in enumerate(images, start=1):
        target = images_dir / f"{stem}-fig-{number:03d}.{extension}"
        if target.exists() and target.read_bytes() != data:
            raise FileExistsError(f"refusing to overwrite a different image: {target}")
        write_bytes_atomic(target, data)
        saved.append(target.name)
        relative = posix_relative(target, asset.parent)
        links.append((f"![fig-{number:03d}](<{relative}>)", preceding))

    text = asset.read_text(encoding="utf-8")
    _, header, body = text.split("---\n", 2)
    new_lines, unplaced = place_image_links(body.split("\n"), links)
    updated_text = set_frontmatter_fields(
        "---\n" + header + "---\n" + "\n".join(new_lines),
        {"has_images": bool(saved), "image_references": len(saved), "images_captured": len(saved)},
    )
    write_text_atomic(asset, updated_text)
    entry_update = {"images": saved, "updated": utc_now()}
    save_ledger(automated, Ledger(entries={**ledger.entries, message_id: entry.model_copy(update=entry_update)}))
    return 0, {
        "status": "images_attached",
        "id_check": id_check,
        "file": f"raw/assets/{entry.file}",
        "images_captured": len(saved),
        "unplaced": unplaced,
        "remote_images_not_captured": remote_only,
        "images": [f"raw/images/{name}" for name in saved],
    }


def command_record_no_images(automated: Path, message_id: str) -> Tuple[int, Dict[str, object]]:
    """Record an empty screenshot list (HTML export small enough to come back inline)."""
    ledger = load_ledger(automated)
    if message_id not in ledger.entries:
        raise KeyError(f"message id not in ledger, got {message_id=}")
    entry = ledger.entries[message_id]
    if entry.images is not None:
        return 3, {"status": "duplicate", "reason": "images already attached", "images": entry.images}
    if entry.file is not None:
        asset = automated.parent / entry.file
        write_text_atomic(asset, set_frontmatter_fields(asset.read_text(encoding="utf-8"), {"images_captured": 0}))
    save_ledger(automated, Ledger(entries={**ledger.entries, message_id: entry.model_copy(update={"images": [], "updated": utc_now()})}))
    return 0, {"status": "no_images", "message_id": message_id}


def command_mark_labeled(automated: Path, label: GmailLabel, message_ids: List[str]) -> Tuple[int, Dict[str, object]]:
    """Record that these messages were marked read + given ``label`` (and stripped of the other) in Gmail.

    Applies to every ledger entry of each message (a shared-with-you email may have one entry per file).
    """
    ledger = load_ledger(automated)
    unknown = [message_id for message_id in message_ids if not ledger.keys_for_message(message_id)]
    if unknown:
        raise KeyError(f"message ids not in ledger, got {unknown=}")
    mismatched = sorted(m for m in message_ids if ledger.expected_label_for_message(m) != label)
    if mismatched:
        raise ValueError(f"label does not match ledger status, got {label=}, {mismatched=}")
    entries = {
        **ledger.entries,
        **{
            key: ledger.entries[key].model_copy(update={"gmail_label": label, "updated": utc_now()})
            for message_id in message_ids
            for key in ledger.keys_for_message(message_id)
        },
    }
    save_ledger(automated, Ledger(entries=entries))
    return 0, {"gmail_label": label, "message_ids": sorted(message_ids)}
