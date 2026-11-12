"""Vault I/O for the add-on: the ledger file, asset frontmatter, MCP JSON inputs."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Optional

from llm_wiki_toolbox.fsops import write_text_atomic
from llm_wiki_toolbox.gmail.models import AUTOMATED_DIRNAME, LEDGER_FILENAME, EmailMessage, Ledger, LedgerEntry
from llm_wiki_toolbox.gmail.parse import utc_now


def resolve_automated_dir(vault: Path) -> Path:
    if not (vault / "SCHEMA.md").is_file():
        raise FileNotFoundError(f"not a vault root (no SCHEMA.md): {vault}")
    assets = vault / "raw" / "assets"
    if not assets.is_dir():
        raise FileNotFoundError(f"raw/assets not found in vault: {assets}")
    return assets / AUTOMATED_DIRNAME


# The mailbox whose ledger receives new entries (set by the CLI); None = the legacy ``_ledger.json``.
CURRENT_MAILBOX: list[Optional[str]] = [None]
LEDGER_RE = re.compile(r"^_ledger(?:\.(?P<mailbox>[0-9a-f]{8}))?\.json$")


def ledger_name(mailbox: Optional[str]) -> str:
    return f"_ledger.{mailbox}.json" if mailbox else LEDGER_FILENAME


def ledger_files(automated: Path) -> list[Path]:
    """Every ledger in the folder: the legacy ``_ledger.json`` and one ``_ledger.<mailbox id>.json`` per mailbox."""
    return sorted(p for p in automated.glob("_ledger*.json") if LEDGER_RE.match(p.name)) if automated.is_dir() else []


def mailboxes_in(automated: Path) -> list[str]:
    return [m["mailbox"] for p in ledger_files(automated) if (m := LEDGER_RE.match(p.name)) and m["mailbox"]]


def _read(path: Path) -> Ledger:
    return Ledger.model_validate_json(path.read_text(encoding="utf-8"))


def load_ledger(automated: Path) -> Ledger:
    """All ledgers merged: duplicate checks see what every collaborator's mailbox captured."""
    entries: dict[str, LedgerEntry] = {}
    for path in ledger_files(automated):
        for key, entry in _read(path).entries.items():
            entries.setdefault(key, entry)
    return Ledger(entries=entries)


def save_ledger(automated: Path, ledger: Ledger) -> None:
    """Write entries back: a known key to the file that holds it, a new key to the current mailbox's ledger."""
    files = {path.name: _read(path) for path in ledger_files(automated)}
    owner: dict[str, str] = {}
    for name, held in files.items():
        for key in held.entries:
            owner.setdefault(key, name)
    current = ledger_name(CURRENT_MAILBOX[0])
    updated: dict[str, dict[str, LedgerEntry]] = {name: dict(held.entries) for name, held in files.items()}
    for key, entry in ledger.entries.items():
        updated.setdefault(owner.get(key, current), {})[key] = entry
    for name, entries in updated.items():
        new = Ledger(entries=entries)
        if name not in files or new != files[name]:
            write_text_atomic(automated / name, new.model_dump_json(indent=2, exclude_none=True) + "\n")


def read_frontmatter(path: Path) -> Dict[str, str]:
    """Read flat ``key: value`` frontmatter (values JSON-decoded when possible)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---":
        return {}
    fields: Dict[str, str] = {}
    for line in lines[1:]:
        if line == "---":
            break
        key, _, raw = line.partition(":")
        value = raw.strip()
        fields[key.strip()] = json.loads(value) if value.startswith('"') else value
    return fields


def rebuild_ledger_from_assets(automated: Path, ledger: Ledger) -> Ledger:
    """Re-add any asset whose frontmatter ids are missing from the ledger."""
    entries = dict(ledger.entries)
    for asset in sorted(automated.glob("*.md")):
        fields = read_frontmatter(asset)
        message_id = fields.get("gmail_message_id")
        if message_id and message_id not in entries:
            entries[message_id] = LedgerEntry(
                status="fetched",
                drive_file_id=fields.get("drive_file_id") or None,
                thread_id=fields.get("gmail_thread_id") or None,
                file=f"{AUTOMATED_DIRNAME}/{asset.name}",
                email_epoch=int(fields["email_epoch"]) if fields.get("email_epoch") else None,
                updated=utc_now(),
            )
    return Ledger(entries=entries)


def load_email(email_json: Path, message_id: str) -> EmailMessage:
    payload = json.loads(email_json.read_text(encoding="utf-8"))
    messages = payload.get("messages", [payload])
    matches = [m for m in messages if m.get("id") == message_id]
    if not matches:
        raise ValueError(f"message not found in thread json, got {message_id=}, available={[m.get('id') for m in messages]}")
    message = matches[0]
    return EmailMessage(
        message_id=message_id,
        thread_id=message.get("threadId", payload.get("id", "")),
        subject=message.get("subject", ""),
        body=message.get("plaintextBody", ""),
        epoch=int(message["internalDate"]) // 1000,
    )
