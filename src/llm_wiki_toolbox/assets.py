"""``llm-wiki assets status``: which uncommitted ``raw/assets`` files are already ingested.

An asset counts as *ingested* when some page lists it in frontmatter as ``raw/assets/<name>``
(a filename match, so it can be fooled by a rename after ingest, and an asset edited after
ingest shows up as uncommitted although a page exists). Everything else uncommitted is *pending*.
"""
from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_OK, emit, warn
from llm_wiki_toolbox.fsops import read_text
from llm_wiki_toolbox.vault import VaultError, resolve_root

ASSET_REFERENCE = re.compile(r'^\s*-?\s*"?raw/assets/(.+?)"?\s*$', re.MULTILINE)
UNCOMMITTED_CODES = frozenset("?AMDRCU")
PAGE_FOLDERS = ("pages", "syntheses")


def is_bookkeeping(name: str) -> bool:
    """Ledgers written by automations into ``raw/assets`` subfolders are never sources."""
    base = name.rsplit("/", 1)[-1]
    return base.startswith("_ledger") and base.endswith(".json")


def ingested_names(root: Path) -> set[str]:
    """``raw/assets``-relative names referenced by any page."""
    names: set[str] = set()
    for folder in PAGE_FOLDERS:
        for page in (root / folder).rglob("*.md") if (root / folder).is_dir() else ():
            names.update(match.group(1) for match in ASSET_REFERENCE.finditer(read_text(page)))
    return names


def uncommitted_names(root: Path) -> set[str]:
    """``raw/assets``-relative POSIX names that are untracked or modified in git."""
    assets = root / "raw" / "assets"
    top = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True, cwd=root).stdout.strip())
    out = subprocess.run(["git", "status", "--porcelain=v1", "-z", "-uall", "--", str(assets)],
                         capture_output=True, text=True, check=True, cwd=root).stdout
    tokens = [token for token in out.split("\0") if token]
    names: set[str] = set()
    index = 0
    while index < len(tokens):
        status, path = tokens[index][:2], tokens[index][3:]
        if status[0] in ("R", "C"):
            index += 1  # skip the original-path token of a rename/copy
        if any(code in UNCOMMITTED_CODES for code in status.strip()):
            full = (top / Path(path)).resolve()
            if full.is_relative_to(assets.resolve()):
                names.add(full.relative_to(assets.resolve()).as_posix())
        index += 1
    return {name for name in names if not is_bookkeeping(name)}


def command(args: argparse.Namespace) -> int:
    try:
        root = resolve_root(args.vault)
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    if not (root / "raw" / "assets").is_dir():
        warn(f"ERROR: no raw/assets folder in {root}")
        return EXIT_ENVIRONMENT
    try:
        uncommitted = uncommitted_names(root)
    except (subprocess.CalledProcessError, FileNotFoundError) as error:
        warn(f"ERROR: git failed in {root}: {error}")
        return EXIT_ENVIRONMENT
    ingested = ingested_names(root)
    result = {"ingested": sorted(uncommitted & ingested), "pending": sorted(uncommitted - ingested)}
    if args.json:
        emit(result)
    else:
        for label in ("ingested", "pending"):
            print(f"{label} ({len(result[label])}):")
            for name in result[label]:
                print(f"  {name}")
    return EXIT_OK


def register(groups: argparse._SubParsersAction) -> None:
    assets = groups.add_parser("assets", help="raw/assets bookkeeping")
    commands = assets.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="uncommitted raw/assets files: ingested vs pending", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    status.add_argument("--vault", type=Path, help="vault folder (default: $LLM_WIKI_VAULT, else walk up from cwd)")
    status.add_argument("--json", action="store_true", help="one JSON object on stdout")
    status.set_defaults(handler=command)
