"""``llm-wiki index build|migrate``: ``index.md`` is generated from page frontmatter.

Each kind's section is ``## <index_heading>``; each page is one line::

    - [<title>](<path>) — <index_fields joined by "; ">. <summary>

A field holding a page path shows that page's title. Lines are sorted by the kind's
``index_sort``. Text above the first ``## `` heading of the existing file is kept, and so are
sections whose heading belongs to no kind (appended after the generated ones).

``build`` saves the previous ``index.md`` to the vault trash before replacing it.
``migrate`` is the one-time move from a hand-written index: it copies each line's text into the
page's ``summary``, dropping the leading details only when they exactly match what the fields
produce; otherwise it keeps the whole text and lists the page for review. ``updated`` is not bumped.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from llm_wiki_toolbox import style
from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_FINDINGS, EXIT_OK, emit, warn
from llm_wiki_toolbox.frontmatter.document import Page, render_page, write_atomic
from llm_wiki_toolbox.frontmatter.ops import validate_data
from llm_wiki_toolbox.fsops import posix_relative, read_text, trash
from llm_wiki_toolbox.vault import Vault, VaultError

INDEX_FILE = "index.md"
DEFAULT_PREAMBLE = "# Index\n"
ENTRY_RE = re.compile(r"^- \[(?P<title>.+?)\]\((?P<path>[^)]+)\)(?: — (?P<rest>.*))?$")


@dataclass(frozen=True)
class Entry:
    """One page as the index shows it."""

    path: str
    title: str
    prefix: str
    summary: str
    values: tuple[str, ...]
    sort_values: dict[str, Any]

    def line(self) -> str:
        text = " ".join(part for part in (f"{self.prefix}." if self.prefix else "", self.summary) if part)
        text = text[:1].upper() + text[1:]
        return f"- [{self.title}]({self.path})" + (f" — {text}" if text else "")


def _one_line(text: Any) -> str:
    return " ".join(str(text).split())


def render_value(value: Any, titles: dict[str, str]) -> str:
    """A field value as index text: page paths become titles, lists are joined with ", "."""
    match value:
        case None | "" | () | []:
            return ""
        case bool():
            return ""
        case list() | tuple():
            return ", ".join(part for part in (render_value(item, titles) for item in value) if part)
        case dict():
            return ""
        case dt.date():
            return value.isoformat()
        case _:
            text = _one_line(value)
            return titles.get(text, text)


def collect(vault: Vault) -> tuple[dict[str, list[Entry]], dict[str, dict[str, Any]]]:
    """Entries per index heading (sorted), and every page's raw frontmatter."""
    frontmatter = {relative: Page.from_path(vault.root / relative).frontmatter or {} for relative in vault.page_paths()}
    titles = {relative: _one_line(data.get("title") or Path(relative).stem) for relative, data in frontmatter.items()}
    sections: dict[str, list[Entry]] = {kind.info.index_heading: [] for kind in vault.kinds}
    for relative, data in frontmatter.items():
        kind = vault.kind_for_path(relative)
        if kind is None:
            continue
        shown = tuple(text for text in (render_value(data.get(name), titles) for name in kind.info.index_fields) if text)
        sections[kind.info.index_heading].append(Entry(
            path=relative, title=titles[relative], prefix="; ".join(shown), values=shown, summary=_one_line(data.get("summary") or ""),
            sort_values={"title": titles[relative].casefold(), "path": relative,
                         "created": str(data.get("created") or ""), "updated": str(data.get("updated") or "")},
        ))
    for kind in vault.kinds:
        order = kind.info.index_sort
        key = order.lstrip("-")
        sections[kind.info.index_heading].sort(key=lambda entry: (entry.sort_values[key], entry.path), reverse=order.startswith("-"))
    return sections, frontmatter


def split_existing(text: str, headings: set[str]) -> tuple[str, str]:
    """(preamble before the first ``## ``, verbatim sections whose heading belongs to no kind)."""
    lines = text.splitlines(keepends=True)
    first = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
    preamble = "".join(lines[:first]).rstrip("\n") + "\n" if "".join(lines[:first]).strip() else DEFAULT_PREAMBLE
    extra: list[str] = []
    keep = False
    for line in lines[first:]:
        if line.startswith("## "):
            keep = line[3:].strip() not in headings
        if keep:
            extra.append(line)
    return preamble, "".join(extra).strip("\n")


def render_index(vault: Vault, existing: str = "") -> str:
    """The full generated ``index.md``."""
    sections, _ = collect(vault)
    preamble, extra = split_existing(existing, set(sections))
    blocks = [preamble.rstrip("\n")]
    for heading, entries in sections.items():
        if entries:
            blocks.append(f"## {heading}\n\n" + "\n".join(entry.line() for entry in entries))
    if extra:
        blocks.append(extra)
    return "\n\n".join(blocks) + "\n"


# --------------------------------------------------------------------------------------------
# migrate
# --------------------------------------------------------------------------------------------


def _normal(text: str) -> str:
    return " ".join(text.replace("×", "x").casefold().split())


_SEPARATORS = (".", ";", ",", ":", " —", " -")
SIMILAR = 0.75


def _similar(a: str, b: str) -> bool:
    a, b = _normal(a), _normal(b)
    return bool(a) and bool(b) and (a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR)


def split_summary(rest: str, prefix: str, values: tuple[str, ...] = ()) -> tuple[str, bool]:
    """Remove the leading details from a hand-written index text when they repeat the fields.

    Matches, in order: the rendered ``prefix`` followed by a separator (``.;,:`` or a dash); or a
    leading part up to the first ". " whose ";"-separated segments each resemble the field
    ``values`` (same count, each similar). Returns (summary, matched); unmatched text is kept whole.
    """
    rest = _one_line(rest)
    if not prefix:
        return rest, True
    head = _normal(prefix)
    normal_rest = _normal(rest)
    for separator in _SEPARATORS:
        if normal_rest.startswith(head + separator.casefold()):
            for cut in range(len(prefix), len(rest) + 1):
                if _normal(rest[:cut]) == head + separator.strip():
                    return rest[cut:].strip(), True
    lead, dot, tail = rest.partition(". ")
    segments = [segment.strip() for segment in lead.split(";")]
    if dot and values and len(segments) == len(values) and all(_similar(a, b) for a, b in zip(segments, values)):
        return tail.strip(), True
    return rest, False


def migrate(vault: Vault, dry_run: bool) -> dict[str, Any]:
    """Copy summaries from the hand-written index into pages (see module doc)."""
    index_path = vault.root / INDEX_FILE
    text = read_text(index_path) if index_path.is_file() else ""
    sections, frontmatter = collect(vault)
    prefixes = {entry.path: entry.prefix for entries in sections.values() for entry in entries}
    values = {entry.path: entry.values for entries in sections.values() for entry in entries}
    report: dict[str, Any] = {"migrated": 0, "already_had_summary": 0, "review": [], "not_a_page": [], "errors": [],
                              "not_in_index": sorted(set(frontmatter) - {m["path"] for m in map(ENTRY_RE.match, text.splitlines()) if m})}
    stamp: Optional[str] = None
    for line in text.splitlines():
        match = ENTRY_RE.match(line)
        if match is None:
            continue
        relative = match["path"]
        data = frontmatter.get(relative)
        if data is None:
            report["not_a_page"].append(relative)
            continue
        if data.get("summary"):
            report["already_had_summary"] += 1
            continue
        summary, matched = split_summary(match["rest"] or "", prefixes.get(relative, ""), values.get(relative, ()))
        if not matched:
            report["review"].append({"path": relative, "fields_show": prefixes[relative], "summary_starts": summary[:80]})
        if not summary:
            continue
        model, issues = validate_data(vault, relative, {**data, "summary": summary})
        if model is None:
            report["errors"].append({"path": relative, "issues": [str(issue) for issue in issues]})
            continue
        report["migrated"] += 1
        if not dry_run:
            page = Page.from_path(vault.root / relative)
            saved = trash(vault.root, vault.root / relative, stamp=stamp, copy=True)
            stamp = stamp or saved.relative_to(vault.root / ".llm-wiki" / "trash").parts[0]
            write_atomic(vault.root / relative, render_page(model, page.body))
    if stamp:
        report["originals_saved_to"] = f".llm-wiki/trash/{stamp}"
    return report


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def _vault(args: argparse.Namespace) -> Optional[Vault]:
    try:
        return Vault.from_root(args.vault) if args.vault else Vault.discover(Path.cwd())
    except VaultError as error:
        warn(f"ERROR: {error}")
        return None


def _build(args: argparse.Namespace) -> int:
    vault = _vault(args)
    if vault is None:
        return EXIT_ENVIRONMENT
    path = vault.root / INDEX_FILE
    old = read_text(path) if path.is_file() else ""
    new = render_index(vault, old)
    if new == old:
        print(f"{INDEX_FILE} is {style.ok('up to date')}")
        return EXIT_OK
    diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), f"a/{INDEX_FILE}", f"b/{INDEX_FILE}", lineterm="", n=0))
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
    if args.check or args.dry_run:
        if args.dry_run:
            print("\n".join(diff))
        print(f"{INDEX_FILE} is {style.caution('stale')}: {added} line(s) to add, {removed} to remove; run `llm-wiki index build`")
        return EXIT_FINDINGS if args.check else EXIT_OK
    if path.is_file():
        saved = trash(vault.root, path, copy=True)
        warn(f"previous {INDEX_FILE} saved to {posix_relative(saved, vault.root)}")
    write_atomic(path, new)
    print(f"{INDEX_FILE} {style.ok('rebuilt')}: {added} line(s) added, {removed} removed")
    return EXIT_OK


def _migrate(args: argparse.Namespace) -> int:
    vault = _vault(args)
    if vault is None:
        return EXIT_ENVIRONMENT
    report = migrate(vault, args.dry_run)
    report["dry_run"] = bool(args.dry_run)
    emit(report)
    return EXIT_FINDINGS if report["errors"] else EXIT_OK


def register(groups: argparse._SubParsersAction) -> None:
    index = groups.add_parser("index", help="generate index.md from page frontmatter", description=__doc__,
                              formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = index.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="regenerate index.md (previous version goes to the vault trash)")
    build.add_argument("--check", action="store_true", help="exit 1 if index.md is stale; write nothing")
    build.add_argument("--dry-run", action="store_true", help="print the diff; write nothing")
    build.set_defaults(handler=_build)
    move = commands.add_parser("migrate", help="one-time: copy summaries from a hand-written index.md into pages")
    move.add_argument("--dry-run", action="store_true", help="report only")
    move.set_defaults(handler=_migrate)
    for parser in (build, move):
        parser.add_argument("--vault", type=Path, help="vault folder (default: walk up from cwd)")
