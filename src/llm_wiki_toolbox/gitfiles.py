"""Managed blocks in a vault's ``.gitignore`` and ``.gitattributes``, generated from ``vault.toml``.

Only the text between the markers is ever rewritten; everything else in the files is the
owner's. Paths are relative to the vault folder (git reads both files relative to their folder).
"""
from __future__ import annotations

from pathlib import Path

from llm_wiki_toolbox.fsops import read_text, write_text_atomic
from llm_wiki_toolbox.vaultconf import FilesPolicy

BEGIN = "# >>> llm-wiki (managed; edit [files] in .llm-wiki/vault.toml, then `llm-wiki upgrade`) >>>"
END = "# <<< llm-wiki <<<"
UNION_MERGE = ("log.md", "queries.jsonl", "model-errata.md")


def ignore_lines(policy: FilesPolicy) -> list[str]:
    return [".llm-wiki/trash/", *policy.ignore, *(f"!{pattern}" for pattern in policy.commit)]


def attribute_lines(policy: FilesPolicy) -> list[str]:
    from llm_wiki_toolbox.merge import ATTRIBUTE_LINES

    lines = ["* text=auto eol=lf", *(f"{name} merge=union" for name in UNION_MERGE), *ATTRIBUTE_LINES]
    lines += [f"{pattern} filter=lfs diff=lfs merge=lfs -text" for pattern in policy.lfs]
    return lines


def with_block(text: str, lines: list[str]) -> str:
    """``text`` with the managed block replaced (or appended), nothing else changed."""
    block = "\n".join([BEGIN, *lines, END]) + "\n"
    if BEGIN in text and END in text:
        head, rest = text.split(BEGIN, 1)
        _, tail = rest.split(END, 1)
        return head + block + tail.lstrip("\n")
    if text and not text.endswith("\n"):
        text += "\n"
    return text + ("\n" if text else "") + block


def plan(root: Path, policy: FilesPolicy) -> dict[str, str]:
    """``file name → new text`` for the files whose managed block would change."""
    changes = {}
    for name, lines in ((".gitignore", ignore_lines(policy)), (".gitattributes", attribute_lines(policy))):
        path = root / name
        current = read_text(path) if path.is_file() else ""
        new = with_block(current, lines)
        if new != current:
            changes[name] = new
    return changes


def apply(root: Path, policy: FilesPolicy, dry_run: bool = False) -> list[str]:
    """Write the changed managed blocks; return the files changed."""
    changes = plan(root, policy)
    if not dry_run:
        for name, text in changes.items():
            write_text_atomic(root / name, text)
    return sorted(changes)
