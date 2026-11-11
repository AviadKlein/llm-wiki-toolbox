"""Fast, load-free lookups for hooks: which vault a path is in, its git state, a page's ``id``."""
from __future__ import annotations

import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Optional

from llm_wiki_toolbox.vault import KINDS_FILE, SCHEMA_FILE

TRACE_FILE = "queries.jsonl"
_ID_LINE = re.compile(r"^id:\s*['\"]?([^'\"\s#]+)", re.MULTILINE)


@lru_cache(maxsize=256)
def vault_root_of(path: Path) -> Optional[Path]:
    """The nearest folder at or above ``path`` holding ``kinds.py`` and ``SCHEMA.md`` (same rule as ``fm``)."""
    resolved = path.resolve()
    for folder in (resolved, *resolved.parents):
        if (folder / KINDS_FILE).is_file() and (folder / SCHEMA_FILE).is_file():
            return folder
    return None


def page_id_of(file: Path) -> Optional[str]:
    """The frontmatter ``id`` of a markdown page, read from its leading ``---`` block only."""
    if file.suffix != ".md":
        return None
    with file.open(encoding="utf-8", errors="replace") as handle:
        if handle.readline().strip() != "---":
            return None
        head = []
        for line in handle:
            if line.strip() == "---":
                break
            head.append(line)
    match = _ID_LINE.search("".join(head))
    return None if match is None else match.group(1)


def _git(vault: Path, *args: str) -> Optional[str]:
    result = subprocess.run(["git", "-C", str(vault), *args], capture_output=True, text=True, timeout=10)
    return result.stdout if result.returncode == 0 else None


def git_head(vault: Path) -> str:
    """The commit checked out in the vault's repository, or ``"none"`` (no repo, or no commit yet)."""
    out = _git(vault, "rev-parse", "HEAD")
    return out.strip() if out and re.fullmatch(r"[0-9a-f]{40}", out.strip()) else "none"


def vault_dirty(vault: Path) -> bool:
    """Any uncommitted change under the vault, ignoring the trace file itself."""
    out = _git(vault, "status", "--porcelain", "--", ".", f":(exclude){TRACE_FILE}")
    return bool(out and out.strip())


def file_dirty(vault: Path, relative: str) -> bool:
    """The file is untracked or differs from ``HEAD`` (its content can't be recovered from the commit alone)."""
    out = _git(vault, "status", "--porcelain", "--", relative)
    return out is None or bool(out.strip())
