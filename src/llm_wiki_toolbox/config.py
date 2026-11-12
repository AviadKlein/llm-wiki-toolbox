"""The per-user config file: ``<config dir>/config.toml`` (see ``userdirs`` for the folder).

It is never committed anywhere; it holds facts about *this machine*::

    default = "work"

    [vaults.work]
    path = "/Users/me/wikis/llm-wiki/work"

Comments and formatting the user adds are preserved when the tool edits the file (tomlkit).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import tomlkit
from tomlkit.items import Table
from tomlkit.toml_document import TOMLDocument

from llm_wiki_toolbox.fsops import write_text_atomic
from llm_wiki_toolbox.userdirs import config_dir

CONFIG_NAME = "config.toml"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class ConfigError(ValueError):
    """The config file is unreadable or a requested change is invalid."""


def config_path() -> Path:
    return config_dir() / CONFIG_NAME


def load() -> TOMLDocument:
    path = config_path()
    if not path.is_file():
        return tomlkit.document()
    try:
        return tomlkit.parse(path.read_text(encoding="utf-8"))
    except Exception as error:  # noqa: BLE001 — tomlkit raises several parse error types
        raise ConfigError(f"cannot parse {path}: {error}") from error


def save(document: TOMLDocument) -> None:
    write_text_atomic(config_path(), tomlkit.dumps(document))


def registered(document: Optional[TOMLDocument] = None) -> dict[str, Path]:
    """Registered vaults: name → path."""
    document = load() if document is None else document
    vaults = document.get("vaults", {})
    return {str(name): Path(str(entry["path"])) for name, entry in vaults.items() if isinstance(entry, dict) and "path" in entry}


def default_name(document: Optional[TOMLDocument] = None) -> Optional[str]:
    document = load() if document is None else document
    name = document.get("default")
    return str(name) if name else None


def add_vault(name: str, path: Path, make_default: bool = False) -> TOMLDocument:
    """Register ``path`` under ``name`` (idempotent for the same path); the first vault becomes the default.

    Raises:
        ConfigError: for a bad name, or a name already registered to another path.
    """
    if not NAME_RE.match(name):
        raise ConfigError(f"vault name must be a lowercase slug, got {name!r}")
    document = load()
    known = registered(document)
    resolved = path.resolve()
    if name in known and known[name].resolve() != resolved:
        raise ConfigError(f"{name!r} is already registered to {known[name]}; remove it first or pick another --name")
    if "vaults" not in document:
        document["vaults"] = tomlkit.table(is_super_table=True)
    vaults = document["vaults"]
    assert isinstance(vaults, Table)
    if name not in vaults:
        entry = tomlkit.table()
        entry["path"] = str(resolved)
        vaults[name] = entry
    if make_default or not default_name(document):
        document["default"] = name
    save(document)
    return document


def remove_vault(name: str) -> None:
    """Forget ``name`` (the vault's files are untouched)."""
    document = load()
    if name not in registered(document):
        raise ConfigError(f"no vault named {name!r}; registered: {sorted(registered(document))}")
    del document["vaults"][name]  # type: ignore[union-attr]
    if default_name(document) == name:
        del document["default"]
    save(document)


def lookup(name: str) -> Optional[Path]:
    """The path registered for ``name``, or None."""
    try:
        return registered().get(name)
    except ConfigError:
        return None


# ------------------------------------------------------------------------------------------------
# Gmail mailboxes: random id → address, kept here only (vaults store just the id in ledger names)
# ------------------------------------------------------------------------------------------------

MAILBOX_RE = re.compile(r"^[0-9a-f]{8}$")


def mailboxes(document: Optional[TOMLDocument] = None) -> dict[str, str]:
    document = load() if document is None else document
    return {str(mid): str(entry.get("address", "")) for mid, entry in document.get("mailboxes", {}).items() if isinstance(entry, dict)}


def _put_mailbox(document: TOMLDocument, mailbox_id: str, address: str) -> None:
    if "mailboxes" not in document:
        document["mailboxes"] = tomlkit.table(is_super_table=True)
    entry = tomlkit.table()
    entry["address"] = address
    document["mailboxes"][mailbox_id] = entry  # type: ignore[index]
    if not document.get("default_mailbox"):
        document["default_mailbox"] = mailbox_id


def add_mailbox(address: str) -> str:
    """Return the id for ``address``, creating a random one the first time."""
    import secrets

    address = address.strip()
    if "@" not in address:
        raise ConfigError(f"expected an email address, got {address!r}")
    document = load()
    for mailbox_id, known in mailboxes(document).items():
        if known.casefold() == address.casefold():
            return mailbox_id
    mailbox_id = secrets.token_hex(4)
    _put_mailbox(document, mailbox_id, address)
    save(document)
    return mailbox_id


def link_mailbox(mailbox_id: str, address: str) -> None:
    """Use an existing id (from another machine / the vault's ledger names) for ``address``."""
    if not MAILBOX_RE.match(mailbox_id):
        raise ConfigError(f"mailbox id must be 8 hex characters, got {mailbox_id!r}")
    document = load()
    _put_mailbox(document, mailbox_id, address.strip())
    save(document)


def use_mailbox(mailbox_id: str) -> None:
    document = load()
    if mailbox_id not in mailboxes(document):
        raise ConfigError(f"unknown mailbox {mailbox_id!r}; known: {sorted(mailboxes(document))}")
    document["default_mailbox"] = mailbox_id
    save(document)


def current_mailbox() -> Optional[str]:
    """The default mailbox id, or the only one configured, or None."""
    document = load()
    known = mailboxes(document)
    chosen = document.get("default_mailbox")
    if chosen and str(chosen) in known:
        return str(chosen)
    return next(iter(known)) if len(known) == 1 else None
