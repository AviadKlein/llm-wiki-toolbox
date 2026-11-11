"""``llm-wiki log append``: add one attributed entry to the vault's ``log.md``.

Entry format (kept from the hand-written logs)::

    ## [YYYY-MM-DD] <op> | <title>

    - by: <git user.name>
    - <key>: <value>
    …

The log is append-only: entries are added at the end under a file lock and never rewritten, so
two people's entries merge cleanly (``log.md merge=union``). Agents on any OS can avoid shell
quoting by passing ``--stdin`` with ``{"op": …, "title": …, "items": [["key", "value"], …]}``.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence

from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_OK, EXIT_USAGE, emit, warn
from llm_wiki_toolbox.userdirs import locked
from llm_wiki_toolbox.vault import VaultError, resolve_root

LOG_FILE = "log.md"
NEW_LOG = "# Log\n\n> Append-only chronological record. Newest at the bottom.\n"
OP_RE = re.compile(r"^[a-z][a-z0-9-]*$")
KEY_RE = re.compile(r"^[a-z][a-z0-9_ -]*$")


def one_line(text: str) -> str:
    return " ".join(str(text).split())


def git_user(root: Path) -> Optional[str]:
    """``git config user.name`` as seen from the vault (repo-local overrides global)."""
    try:
        out = subprocess.run(["git", "-C", str(root), "config", "user.name"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def render_entry(date: dt.date, op: str, title: str, items: Sequence[tuple[str, str]], by: Optional[str]) -> str:
    """The markdown block for one entry (no surrounding blank lines).

    Raises:
        ValueError: on an op that is not a lowercase slug, an empty title, or a malformed key.
    """
    if not OP_RE.match(op):
        raise ValueError(f"op must be a lowercase slug like 'ingest' or 'errata-remediate', got {op!r}")
    title = one_line(title)
    if not title:
        raise ValueError("title must not be empty")
    lines = [f"## [{date.isoformat()}] {op} | {title}", ""]
    if by:
        lines.append(f"- by: {one_line(by)}")
    for key, value in items:
        key = one_line(key)
        if not KEY_RE.match(key):
            raise ValueError(f"item key must be lowercase words, got {key!r}")
        lines.append(f"- {key}: {one_line(value)}")
    return "\n".join(lines)


def separator(current: str) -> str:
    """What to write before a new entry so exactly one blank line precedes it."""
    if not current or current.endswith("\n\n"):
        return ""
    return "\n" if current.endswith("\n") else "\n\n"


def append_entry(root: Path, block: str) -> Path:
    """Append ``block`` to ``<root>/log.md`` (created when absent) with exactly one blank line before it."""
    path = root / LOG_FILE
    if not path.exists():
        path.write_text(NEW_LOG, encoding="utf-8", newline="\n")
    with path.open("a+", encoding="utf-8", newline="\n") as handle, locked(handle):
        handle.seek(0)
        current = handle.read()
        handle.write(separator(current) + block + "\n")
    return path


def parse_items(raw: Sequence[str]) -> list[tuple[str, str]]:
    """``key=value`` strings → pairs (raises ``ValueError`` on a missing ``=``)."""
    pairs = []
    for item in raw:
        key, sep, value = item.partition("=")
        if not sep:
            raise ValueError(f"--item must be key=value, got {item!r}")
        pairs.append((key.strip(), value.strip()))
    return pairs


def command(args: argparse.Namespace) -> int:
    try:
        root = resolve_root(args.vault)
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    try:
        if args.stdin:
            payload = json.loads(sys.stdin.read())
            op, title = payload.get("op", ""), payload.get("title", "")
            raw_items = payload.get("items", [])
            items = [(k, v) for k, v in (raw_items.items() if isinstance(raw_items, dict) else raw_items)]
        else:
            if not args.op or not args.title:
                raise ValueError("--op and --title are required (or pass --stdin)")
            op, title, items = args.op, args.title, parse_items(args.item)
        by = args.by if args.by is not None else git_user(root)
        block = render_entry(args.date, op, title, items, by or None)
    except (ValueError, json.JSONDecodeError, TypeError) as error:
        warn(f"ERROR: {error}")
        return EXIT_USAGE
    if not args.dry_run:
        append_entry(root, block)
    if args.json:
        emit({"appended": not args.dry_run, "entry": block})
    else:
        print(block)
    return EXIT_OK


def register(groups: argparse._SubParsersAction) -> None:
    log = groups.add_parser("log", help="append attributed entries to log.md", description=__doc__,
                            formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = log.add_subparsers(dest="command", required=True)
    append = commands.add_parser("append", help="append one entry to log.md")
    append.add_argument("--op", help="operation: ingest, query, lint, errata, sync, init, … (lowercase slug)")
    append.add_argument("--title", help="one-line title")
    append.add_argument("--item", action="append", default=[], metavar="KEY=VALUE", help="a '- key: value' line (repeatable)")
    append.add_argument("--stdin", action="store_true", help='read {"op", "title", "items": [[key, value], …]} as JSON from stdin')
    append.add_argument("--by", help="author (default: git user.name; pass '' to omit)")
    append.add_argument("--date", type=dt.date.fromisoformat, default=dt.date.today(), help="entry date (default: today)")
    append.add_argument("--vault", type=Path, help="vault folder (default: $LLM_WIKI_VAULT, else walk up from cwd)")
    append.add_argument("--dry-run", action="store_true", help="print the entry; write nothing")
    append.add_argument("--json", action="store_true", help="one JSON object on stdout")
    append.set_defaults(handler=command)
