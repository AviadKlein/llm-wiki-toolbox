"""``llm-wiki gmail …``: argument parsing for the Gmail add-on."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Optional

from llm_wiki_toolbox.cliutil import EXIT_USAGE, warn
from llm_wiki_toolbox.gmail import __doc__ as gmail_doc
from llm_wiki_toolbox.gmail.commands import (
    command_attach_images,
    command_inspect_email,
    command_known_ids,
    command_mark_labeled,
    command_record,
    command_record_no_images,
    command_register,
    command_set_status,
    command_write,
)
from llm_wiki_toolbox.fsops import write_text_atomic
from llm_wiki_toolbox.gmail.ledger import CURRENT_MAILBOX, _read as load_one, ledger_name, load_email, mailboxes_in, resolve_automated_dir
from llm_wiki_toolbox.gmail.models import LEDGER_FILENAME, Ledger
from llm_wiki_toolbox.gmail.models import IGNORED_LABEL, INGESTED_LABEL, LINKED_EMAIL_TYPES, RECORD_STATUSES
from llm_wiki_toolbox.vault import VaultError, resolve_root


def register(groups: argparse._SubParsersAction) -> None:
    """Add the ``gmail`` command group (the Gmail add-on)."""
    parser = groups.add_parser("gmail", help="Gmail add-on: ledger and Gemini-notes assets (fed by the Gmail/Drive MCP connectors)",
                               description=gmail_doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    vault = argparse.ArgumentParser(add_help=False)
    vault.add_argument("--vault", type=Path, help="vault folder (default: $LLM_WIKI_VAULT, else walk up from cwd)")
    vault.add_argument("--mailbox", help="mailbox id whose ledger receives new entries (default: `gmail mailbox use`)")
    parser.set_defaults(handler=run)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_with_parent(vault))

    mailbox = commands.add_parser("mailbox", help="mailboxes on this machine: add | link | use | list | claim-legacy")
    mailbox.add_argument("action", choices=("add", "link", "use", "list", "claim-legacy"))
    mailbox.add_argument("values", nargs="*", help="add <address> | link <id> <address> | use <id>")

    known = commands.add_parser("known-ids", help="ids to exclude and the Gmail high-water mark")
    known.add_argument("--rebuild", action="store_true", help="re-add assets missing from the ledger")

    inspect = commands.add_parser("inspect-email", help="parse one Gemini notes email")
    inspect.add_argument("--email-json", type=Path, required=True)
    inspect.add_argument("--message-id", required=True)

    write = commands.add_parser("write", help="write one meeting asset")
    write.add_argument("--email-json", type=Path, required=True)
    write.add_argument("--message-id", required=True)
    write.add_argument("--doc-json", type=Path, required=True)
    write.add_argument("--recapture", action="store_true",
                       help="replace this message's gemini_error ledger entry (re-capture after a fix); never other entries")

    register = commands.add_parser("register", help="record a wiki-candidate email / shared file (linked source, no asset)")
    register.add_argument("--type", required=True, choices=list(LINKED_EMAIL_TYPES))
    register.add_argument("--message-id", required=True)
    register.add_argument("--thread-id", required=True)
    register.add_argument("--subject", required=True, help="email subject, or the shared file's title")
    register.add_argument("--email-epoch-ms", type=int, required=True, help="Gmail internalDate")
    register.add_argument("--drive-file-id", help="shared file id (required for shared_with_you_email)")
    register.add_argument("--mime-type", help="shared file mimeType")

    record = commands.add_parser("record", help="record an email with no asset (failure / duplicate / unsupported / no access)")
    record.add_argument("--message-id", required=True)
    record.add_argument("--status", required=True, choices=list(RECORD_STATUSES))
    record.add_argument("--reason", required=True)
    record.add_argument("--type", default="gemini_notes", choices=["gemini_notes", *LINKED_EMAIL_TYPES])
    record.add_argument("--subject")
    record.add_argument("--file-id")
    record.add_argument("--thread-id")
    record.add_argument("--email-epoch-ms", type=int)

    status = commands.add_parser("set-status", help="update a ledger entry's status")
    status.add_argument("--message-id", required=True, help="ledger key: message id, or <message id>:<drive file id>")
    status.add_argument("--status", required=True, choices=["fetched", "skipped", "ingested"])

    labeled = commands.add_parser("mark-labeled", help="record Gmail mark-read + 'wiki-ingested' / 'wiki-ignored' label")
    labeled.add_argument("--label", required=True, choices=[INGESTED_LABEL, IGNORED_LABEL])
    labeled.add_argument("--message-id", required=True, nargs="+")

    attach = commands.add_parser("attach-images", help="save the Doc's screenshots to raw/images/ and link them")
    attach.add_argument("--message-id", required=True)
    source = attach.add_mutually_exclusive_group(required=True)
    source.add_argument("--html", "--html-json", dest="html_export", type=Path,
                        help="saved Drive download_file_content(text/html) result: raw .html file or JSON (auto-detected)")
    source.add_argument(
        "--no-images",
        action="store_true",
        help="record that the HTML export came back inline (small → no screenshots); never hand-copy base64",
    )


def _with_parent(parent: argparse.ArgumentParser) -> type[argparse.ArgumentParser]:
    """A parser class that adds ``parent``'s options (``--vault``) to every subcommand."""

    class Parser(argparse.ArgumentParser):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs.setdefault("parents", [parent])
            super().__init__(*args, **kwargs)

    return Parser


def _mailbox(args: argparse.Namespace) -> int:
    from llm_wiki_toolbox import config
    from llm_wiki_toolbox.fsops import trash

    try:
        automated: Optional[Path] = resolve_automated_dir(resolve_root(args.vault))
    except (VaultError, FileNotFoundError):
        automated = None
    try:
        match args.action, args.values:
            case "add", [address]:
                result: dict[str, object] = {"mailbox": config.add_mailbox(address), "address": address}
            case "link", [mailbox_id, address]:
                config.link_mailbox(mailbox_id, address)
                result = {"mailbox": mailbox_id, "address": address}
            case "use", [mailbox_id]:
                config.use_mailbox(mailbox_id)
                result = {"default_mailbox": mailbox_id}
            case "list", []:
                result = {"config": str(config.config_path()), "mailboxes": config.mailboxes(),
                          "default_mailbox": config.current_mailbox(),
                          "in_vault": mailboxes_in(automated) if automated else []}
            case "claim-legacy", []:
                mailbox_id = args.mailbox or config.current_mailbox()
                legacy = automated / LEDGER_FILENAME if automated else None
                if not mailbox_id or legacy is None or not legacy.is_file():
                    raise config.ConfigError("needs a configured mailbox and a legacy raw/assets/automated/_ledger.json")
                target = automated / ledger_name(mailbox_id)  # type: ignore[operator]
                merged = {**load_one(legacy).entries, **(load_one(target).entries if target.is_file() else {})}
                write_text_atomic(target, Ledger(entries=merged).model_dump_json(indent=2, exclude_none=True) + "\n")
                saved = trash(automated.parent.parent.parent, legacy)  # type: ignore[union-attr]
                result = {"mailbox": mailbox_id, "moved_entries": len(merged), "ledger": target.name, "legacy_saved_to": str(saved)}
            case _:
                raise config.ConfigError(f"usage: gmail mailbox add <address> | link <id> <address> | use <id> | list | claim-legacy")
    except config.ConfigError as error:
        warn(f"ERROR: {error}")
        return EXIT_USAGE
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def run(args: argparse.Namespace) -> int:
    from llm_wiki_toolbox import config

    if args.command == "mailbox":
        return _mailbox(args)
    try:
        automated = resolve_automated_dir(resolve_root(args.vault))
    except (VaultError, FileNotFoundError) as error:
        warn(f"ERROR: {error}")
        return EXIT_USAGE
    CURRENT_MAILBOX[0] = args.mailbox or config.current_mailbox()
    match args.command:
        case "known-ids":
            code, result = command_known_ids(automated, args.rebuild)
        case "inspect-email":
            code, result = command_inspect_email(load_email(args.email_json, args.message_id))
        case "write":
            code, result = command_write(automated, load_email(args.email_json, args.message_id), args.doc_json, args.recapture)
        case "register":
            code, result = command_register(automated, args)
        case "record":
            code, result = command_record(automated, args)
        case "set-status":
            code, result = command_set_status(automated, args.message_id, args.status)
        case "mark-labeled":
            code, result = command_mark_labeled(automated, args.label, args.message_id)
        case "attach-images" if args.no_images:
            code, result = command_record_no_images(automated, args.message_id)
        case "attach-images":
            code, result = command_attach_images(automated, args.message_id, args.html_export)
        case _:
            raise ValueError(f"unknown command, got {args.command=}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code
