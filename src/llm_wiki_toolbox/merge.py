"""Git merge drivers for wiki files: ``llm-wiki merge-driver page|index %O %A %B %P``.

Git calls these (never people) for the paths ``.gitattributes`` assigns to them; ``%A`` holds
"ours" and receives the result, ``%O`` the common ancestor, ``%B`` "theirs", ``%P`` the path.

- **page** — frontmatter is merged field by field: list fields (``sources``, ``links``, ``tags``,
  ``aliases``, …) become the union of both sides (an item one side removed survives if the other
  kept it); ``updated`` takes the later date; any other field takes the side that changed it, and a
  field both sides changed differently is a conflict. The body is merged by ``git merge-file``.
  On a frontmatter conflict, or when a version has no readable frontmatter, the whole file falls
  back to ``git merge-file`` (standard conflict markers). Exit 0 = clean, 1 = conflicts left.
- **index** — ``index.md`` is generated, so it never blocks a merge: entry lines are merged per page
  path (added, removed or changed on either side), in "ours" layout; ``llm-wiki sync`` (or
  ``index build``) then regenerates the file from the merged pages. Always exit 0.

The drivers are registered per clone in ``.git/config`` (git never reads driver commands from a
committed file) by ``init``, ``setup``, ``upgrade`` and ``sync``.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

from llm_wiki_toolbox.frontmatter.document import Page, canonical_order, render_data
from llm_wiki_toolbox.fsops import write_text_atomic

DRIVERS = {
    "llm-wiki-page": ("llm-wiki page merge (frontmatter fields + body)", "llm-wiki merge-driver page %O %A %B %P"),
    "llm-wiki-index": ("llm-wiki index merge (regenerated afterwards)", "llm-wiki merge-driver index %O %A %B %P"),
}
ATTRIBUTE_LINES = ("index.md merge=llm-wiki-index", "pages/**/*.md merge=llm-wiki-page", "syntheses/**/*.md merge=llm-wiki-page")
_MISSING = object()
ENTRY_RE = re.compile(r"^- \[[^\]]*(?:\][^\]]*)*?\]\((?P<path>[^)]+)\)")


class Conflict(Exception):
    """A frontmatter field both sides changed differently."""


def ensure_merge_drivers(top: Path) -> list[str]:
    """Register the drivers in the clone's ``.git/config``; return the names that were added or changed."""
    changed = []
    for name, (label, command) in DRIVERS.items():
        current = subprocess.run(["git", "-C", str(top), "config", "--local", "--get", f"merge.{name}.driver"],
                                 capture_output=True, text=True).stdout.strip()
        if current != command:
            subprocess.run(["git", "-C", str(top), "config", "--local", f"merge.{name}.name", label], check=True)
            subprocess.run(["git", "-C", str(top), "config", "--local", f"merge.{name}.driver", command], check=True)
            changed.append(name)
    return changed


def drivers_registered(top: Path) -> bool:
    return all(subprocess.run(["git", "-C", str(top), "config", "--local", "--get", f"merge.{name}.driver"],
                              capture_output=True, text=True).stdout.strip() == command
               for name, (_, command) in DRIVERS.items())


# --------------------------------------------------------------------------------------------
# page
# --------------------------------------------------------------------------------------------


def _key(item: Any) -> str:
    return json.dumps(item, sort_keys=True, default=str)


def merge_list(base: list, ours: list, theirs: list) -> list:
    """Union, keeping "ours" order and appending what only "theirs" has."""
    merged = list(ours)
    seen = {_key(item) for item in ours}
    for item in theirs:
        if _key(item) not in seen:
            merged.append(item)
            seen.add(_key(item))
    return merged


def merge_field(name: str, base: Any, ours: Any, theirs: Any) -> Any:
    if _key(ours) == _key(theirs):
        return ours
    if isinstance(ours, list) or isinstance(theirs, list):
        as_list = lambda value: value if isinstance(value, list) else [] if value is _MISSING or value is None else [value]  # noqa: E731
        return merge_list(as_list(base), as_list(ours), as_list(theirs))
    if name == "updated" and ours is not _MISSING and theirs is not _MISSING:
        return max(ours, theirs, key=lambda value: str(value))
    if _key(base) == _key(ours):
        return theirs
    if _key(base) == _key(theirs):
        return ours
    raise Conflict(name)


def merge_frontmatter(base: dict, ours: dict, theirs: dict) -> dict:
    """Field-by-field 3-way merge (raises ``Conflict`` with the field name)."""
    merged: dict[str, Any] = {}
    for name in [*ours, *(k for k in theirs if k not in ours), *(k for k in base if k not in ours and k not in theirs)]:
        value = merge_field(name, base.get(name, _MISSING), ours.get(name, _MISSING), theirs.get(name, _MISSING))
        if value is not _MISSING:
            merged[name] = value
    return canonical_order(merged)


def merge_file(ours: str, base: str, theirs: str) -> tuple[str, int]:
    """``git merge-file -p`` on three texts; returns (merged text, number of conflicts)."""
    with tempfile.TemporaryDirectory() as scratch:
        paths = []
        for name, text in (("ours", ours), ("base", base), ("theirs", theirs)):
            path = Path(scratch) / name
            path.write_text(text, encoding="utf-8", newline="\n")
            paths.append(str(path))
        out = subprocess.run(["git", "merge-file", "-p", "-L", "ours", "-L", "base", "-L", "theirs", *paths],
                             capture_output=True, text=True, encoding="utf-8")
    if out.returncode < 0:
        raise RuntimeError(f"git merge-file failed: {out.stderr.strip()}")
    return out.stdout, out.returncode


def merge_page(base: str, ours: str, theirs: str) -> tuple[str, bool]:
    """Merge three versions of a page; returns (text, clean)."""
    try:
        pages = [Page.from_text(text) for text in (base, ours, theirs)]
    except ValueError:
        pages = []
    if not pages or any(page.frontmatter is None for page in pages[1:]):
        text, conflicts = merge_file(ours, base, theirs)
        return text, conflicts == 0
    base_page, our_page, their_page = pages
    try:
        data = merge_frontmatter(base_page.frontmatter or {}, our_page.frontmatter or {}, their_page.frontmatter or {})
    except Conflict:
        text, conflicts = merge_file(ours, base, theirs)
        return text, conflicts == 0
    body, conflicts = merge_file(our_page.body, base_page.body, their_page.body)
    body = body.lstrip("\n")
    return render_data(data) + ("\n" + body if body else ""), conflicts == 0


# --------------------------------------------------------------------------------------------
# index
# --------------------------------------------------------------------------------------------


def _entries(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """(path → line, path → section heading)."""
    lines: dict[str, str] = {}
    sections: dict[str, str] = {}
    heading = ""
    for line in text.splitlines():
        if line.startswith("## "):
            heading = line
        elif (match := ENTRY_RE.match(line)) is not None:
            lines[match["path"]] = line
            sections[match["path"]] = heading
    return lines, sections


def merge_index(base: str, ours: str, theirs: str) -> str:
    """Per-path 3-way merge of index entry lines, in "ours" layout (see module doc)."""
    b, _ = _entries(base)
    o, _ = _entries(ours)
    t, t_sections = _entries(theirs)
    result: dict[str, Optional[str]] = {}
    for path in {*b, *o, *t}:
        old, mine, yours = b.get(path), o.get(path), t.get(path)
        result[path] = mine if mine == yours else yours if mine == old else mine if yours == old else mine or yours
    out: list[str] = []
    placed: set[str] = set()
    pending: dict[str, list[str]] = {}
    for path, line in t.items():
        if path not in o and result.get(path):
            pending.setdefault(t_sections[path], []).append(line)
    heading = ""
    lines = ours.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("## "):
            heading = line
        match = ENTRY_RE.match(line)
        if match is not None:
            path = match["path"]
            if result.get(path):
                out.append(result[path])  # type: ignore[arg-type]
                placed.add(path)
            nxt = lines[index + 1] if index + 1 < len(lines) else ""
            if not ENTRY_RE.match(nxt) and heading in pending:
                out.extend(pending.pop(heading))
            continue
        out.append(line)
    for heading, extra in pending.items():
        out.extend(["", heading or "## Other", "", *extra])
    return "\n".join(out).rstrip("\n") + "\n"


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def command(args: argparse.Namespace) -> int:
    read = lambda name: Path(name).read_text(encoding="utf-8") if Path(name).is_file() else ""  # noqa: E731
    base, ours, theirs = read(args.base), read(args.ours), read(args.theirs)
    if args.kind == "index":
        write_text_atomic(Path(args.ours), merge_index(base, ours, theirs))
        return 0
    text, clean = merge_page(base, ours, theirs)
    write_text_atomic(Path(args.ours), text)
    if not clean:
        print(f"llm-wiki merge-driver: conflicts left in {args.path}", file=sys.stderr)
    return 0 if clean else 1


def register(groups: argparse._SubParsersAction) -> None:
    parser = groups.add_parser("merge-driver", help="git merge driver for wiki pages and index.md (called by git)",
                               description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kind", choices=("page", "index"))
    parser.add_argument("base", help="%%O: common ancestor")
    parser.add_argument("ours", help="%%A: our version; receives the result")
    parser.add_argument("theirs", help="%%B: their version")
    parser.add_argument("path", nargs="?", default="", help="%%P: the path in the repository")
    parser.set_defaults(handler=command)
