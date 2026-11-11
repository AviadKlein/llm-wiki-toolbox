"""Vault I/O for the add-on: the ledger file, asset frontmatter, MCP JSON inputs."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict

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


def load_ledger(automated: Path) -> Ledger:
    path = automated / LEDGER_FILENAME
    return Ledger.model_validate_json(path.read_text(encoding="utf-8")) if path.is_file() else Ledger()


def save_ledger(automated: Path, ledger: Ledger) -> None:
    write_text_atomic(automated / LEDGER_FILENAME, ledger.model_dump_json(indent=2, exclude_none=True) + "\n")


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
