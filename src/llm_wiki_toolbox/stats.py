"""``llm-wiki stats`` — size and link structure of a vault.

Pages are the ``.md`` files under the folders that hold kinds (as ``llm-wiki check`` sees them).
A *link* is one page pointing at another page: a markdown link in the body (vault-root-relative,
as SCHEMA.md asks, or relative to the page's folder) or an entry of the ``links`` frontmatter
field. Each (page → page) pair counts once, however often it is written; self-links,
``index.md`` and links into ``raw/`` are left out. Links to ``.md`` files that do not exist are
counted as *broken*, links with a scheme (``https:``, ``mailto:``…) as *external*.

Every link leaves one page and enters another, so the mean incoming and mean outgoing counts are
both links ÷ pages; the median and the maximum show how unevenly they spread.
"""
from __future__ import annotations

import argparse
import posixpath
import re
import statistics
import textwrap
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote

from llm_wiki_toolbox import style
from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_OK, emit, warn
from llm_wiki_toolbox.frontmatter.document import Page
from llm_wiki_toolbox.fsops import read_text
from llm_wiki_toolbox.vault import Vault, VaultError, resolve_root

# Markdown link targets, not images: [text](target) or [text](<target with spaces>)
_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(\s*(?:<([^>]+)>|([^)\s]+))")
_FENCE = re.compile(r"^(```|~~~).*?^\1", re.MULTILINE | re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
OTHER_KIND = "(no kind)"


@dataclass
class PageLinks:
    """What one page links to."""

    targets: set[str] = field(default_factory=set)
    broken: set[str] = field(default_factory=set)
    external: int = 0


@dataclass(frozen=True)
class Degree:
    """Summary of one direction (incoming or outgoing) over all pages."""

    mean: float
    median: float
    max: int
    max_page: Optional[str]

    @classmethod
    def of(cls, counts: dict[str, int]) -> Degree:
        if not counts:
            return cls(0.0, 0.0, 0, None)
        page = max(sorted(counts), key=lambda path: counts[path])
        return cls(statistics.fmean(counts.values()), float(statistics.median(counts.values())), counts[page], page)

    def as_dict(self) -> dict[str, Any]:
        return {"mean": round(self.mean, 2), "median": self.median, "max": self.max, "max_page": self.max_page}


@dataclass(frozen=True)
class VaultStats:
    """Page and link counts of a vault."""

    vault: str
    pages_by_kind: dict[str, int]
    links: int
    broken_links: int
    external_links: int
    outgoing: Degree
    incoming: Degree
    orphans: tuple[str, ...]
    dead_ends: tuple[str, ...]
    most_linked: tuple[tuple[str, int], ...]

    @property
    def pages(self) -> int:
        return sum(self.pages_by_kind.values())

    @property
    def links_per_page(self) -> float:
        return self.links / self.pages if self.pages else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "vault": self.vault,
            "pages": self.pages,
            "pages_by_kind": self.pages_by_kind,
            "links": self.links,
            "links_per_page": round(self.links_per_page, 2),
            "broken_links": self.broken_links,
            "external_links": self.external_links,
            "outgoing": self.outgoing.as_dict(),
            "incoming": self.incoming.as_dict(),
            "orphans": list(self.orphans),
            "dead_ends": list(self.dead_ends),
            "most_linked": [{"path": path, "incoming": count} for path, count in self.most_linked],
        }


def _body_targets(body: str) -> list[str]:
    body = _INLINE_CODE.sub("", _FENCE.sub("", body))
    return [unquote(a or b) for a, b in _LINK.findall(body)]


def page_links(root: Path, relative: str, page: Page, pages: set[str]) -> PageLinks:
    """The pages, broken ``.md`` targets (no such file under ``root``) and external links of the page at ``relative``."""
    found = PageLinks()
    folder = posixpath.dirname(relative)
    frontmatter_links = (page.frontmatter or {}).get("links") or []
    candidates = [str(item) for item in frontmatter_links if isinstance(item, str)] + _body_targets(page.body)
    for raw in candidates:
        if _SCHEME.match(raw):
            found.external += 1
            continue
        target = raw.split("#", 1)[0].split("?", 1)[0].strip()
        if not target:
            continue  # an anchor in the same page
        options = [posixpath.normpath(target.lstrip("/")), posixpath.normpath(posixpath.join(folder, target))]
        hit = next((option for option in options if option in pages), None)
        if hit is not None:
            if hit != relative:
                found.targets.add(hit)
        elif target.endswith(".md") and not any((root / option).is_file() for option in options):
            found.broken.add(options[1] if target.startswith(".") else options[0])
    return found


def vault_stats(vault: Vault, top: int = 5) -> VaultStats:
    """Count pages and the links between them."""
    if top < 0:
        raise ValueError(f"top must be >= 0, got {top}")
    paths = vault.page_paths()
    pages = set(paths)
    outgoing: dict[str, int] = {}
    incoming: Counter[str] = Counter({path: 0 for path in paths})
    kinds: Counter[str] = Counter()
    broken = external = 0
    for relative in paths:
        kind = vault.kind_for_path(relative)
        kinds[kind.kind_name() if kind is not None else OTHER_KIND] += 1
        try:
            page = Page.from_text(read_text(vault.root / relative))
        except (ValueError, UnicodeDecodeError):  # unreadable frontmatter: still count the body's links
            page = Page(frontmatter=None, body=read_text(vault.root / relative))
        links = page_links(vault.root, relative, page, pages)
        outgoing[relative] = len(links.targets)
        incoming.update(links.targets)
        broken += len(links.broken)
        external += links.external
    ranked = sorted(((path, count) for path, count in incoming.items() if count), key=lambda item: (-item[1], item[0]))
    return VaultStats(
        vault=vault.name,
        pages_by_kind={name: kinds[name] for name in [*vault.by_kind, OTHER_KIND] if kinds[name]},
        links=sum(outgoing.values()),
        broken_links=broken,
        external_links=external,
        outgoing=Degree.of(outgoing),
        incoming=Degree.of(dict(incoming)),
        orphans=tuple(path for path in paths if not incoming[path]),
        dead_ends=tuple(path for path in paths if not outgoing[path]),
        most_linked=tuple(ranked[:top]),
    )


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def _number(value: float) -> str:
    return f"{value:.2f}" if isinstance(value, float) and not value.is_integer() else f"{value:g}"


def render(stats: VaultStats, show_lists: bool = False) -> str:
    """Human-readable report (colored on a terminal)."""
    label = lambda text: style.bold(f"{text:<16}")  # noqa: E731
    value = lambda number: style.accent(f"{_number(number):>7}")  # noqa: E731
    kinds = textwrap.wrap(" · ".join(f"{name} {count}" for name, count in stats.pages_by_kind.items()), width=72, break_on_hyphens=False)
    lines = [
        style.heading(f"{stats.vault}") + style.dim(f" — {stats.pages} pages, {stats.links} links"),
        "",
        f"{label('pages')}{value(stats.pages)}",
        *(" " * 19 + style.dim(line) for line in kinds),
        f"{label('links')}{value(stats.links)}",
        f"{label('links per page')}{value(round(stats.links_per_page, 2))}",
        f"{label('broken links')}{style.paint(f'{stats.broken_links:>7}', 'red' if stats.broken_links else 'green')}",
        f"{label('external links')}{value(stats.external_links)}",
        "",
        " " * 16 + style.dim("   mean  median   max"),
    ]
    for name, degree in (("outgoing", stats.outgoing), ("incoming", stats.incoming)):
        where = style.dim(f"  {degree.max_page}") if degree.max_page and degree.max else ""
        lines.append(f"{label(name)}{value(round(degree.mean, 2))}{style.accent(f'{_number(degree.median):>8}')}"
                     f"{style.accent(f'{degree.max:>6}')}{where}")
    lines.append("")
    for name, paths, hint in (("orphans", stats.orphans, "no incoming link"), ("dead ends", stats.dead_ends, "no outgoing link")):
        count = style.paint(f"{len(paths):>7}", "yellow" if paths else "green")
        lines.append(f"{label(name)}{count}   {style.dim(hint)}")
        if show_lists:
            lines.extend(f"{'':19}{style.dim('-')} {path}" for path in paths)
    if stats.most_linked:
        lines += ["", style.heading("most linked")]
        lines.extend(f"  {style.accent(f'{count:>4}')}  {path}" for path, count in stats.most_linked)
    return "\n".join(lines)


def command(args: argparse.Namespace) -> int:
    try:
        vault = Vault.from_root(resolve_root(args.vault))
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    stats = vault_stats(vault, top=args.top)
    if args.json:
        emit(stats.as_dict())
    else:
        print(render(stats, show_lists=args.list))
    return EXIT_OK


def register(groups: argparse._SubParsersAction) -> None:
    stats = groups.add_parser("stats", help="pages, links and link structure of a vault", description=__doc__,
                              formatter_class=argparse.RawDescriptionHelpFormatter)
    stats.add_argument("--vault", type=Path, help="vault folder or registered name (default: $LLM_WIKI_VAULT, else walk up from cwd)")
    stats.add_argument("--top", type=int, default=5, help="how many most-linked pages to show (default 5)")
    stats.add_argument("--list", action="store_true", help="list the orphan and dead-end pages")
    stats.add_argument("--json", action="store_true", help="one JSON object on stdout")
    stats.set_defaults(handler=command)
