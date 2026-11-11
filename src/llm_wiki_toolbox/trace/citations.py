"""Find the vault paths an answer cites (``pages/…``, ``syntheses/…``, ``raw/…``; links or bare)."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

CITABLE_TOPS = ("pages", "syntheses", "raw")
_TOPS = "|".join(CITABLE_TOPS)
# Markdown link targets: ](target) or ](<target with spaces>)
_LINK = re.compile(r"\]\(\s*(?:<([^>]+)>|([^)\s]+))")
# Bare mentions: a citable top folder at a word/path boundary, up to whitespace or closing punctuation.
_BARE = re.compile(rf"(?:^|(?<=[\s(\[<`'\"/|]))((?:{_TOPS})/[^\s)\]>`'\"|]+)")


def cited_paths(answer: str, vault: Path) -> tuple[str, ...]:
    """Vault-relative paths mentioned in ``answer`` that exist in ``vault``, in first-mention order."""
    if not isinstance(answer, str):
        raise TypeError(f"expected answer as str, got {type(answer).__name__}")
    candidates = [unquote(a or b) for a, b in _LINK.findall(answer)] + _BARE.findall(answer)
    found: dict[str, None] = {}
    for candidate in candidates:
        relative = _vault_relative(candidate)
        if relative is not None and (vault / relative).is_file():
            found[relative] = None
    return tuple(found)


def _vault_relative(candidate: str) -> str | None:
    """Cut a candidate down to ``<top>/…``: drop anchors, line suffixes and anything before the top folder."""
    text = candidate.split("#", 1)[0].rstrip(".,;:")
    text = re.sub(r":\d+(?:-\d+)?$", "", text)
    match = re.search(rf"(?:^|/)((?:{_TOPS})/.+)$", text)
    return None if match is None else match.group(1)
