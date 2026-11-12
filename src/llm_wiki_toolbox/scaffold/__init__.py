"""Starter files for a new vault (package data in ``templates/``), used by ``llm-wiki init``.

``{{vault_name}}`` is replaced in every file. ``*.tmpl`` files drop the suffix (``kinds.py.tmpl``
→ ``kinds.py``) and ``gitignore.tmpl`` becomes ``.gitignore``; the suffix keeps them from being
imported or collected as code inside the package.
"""
from __future__ import annotations

import re
from importlib import resources
from pathlib import Path

from llm_wiki_toolbox.fsops import write_text_atomic

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
FOLDERS = ("raw/assets", "raw/converted", "raw/images", "pages/source", "syntheses")
RENAMES = {"gitignore.tmpl": ".gitignore"}


def template_names() -> list[str]:
    """File names under ``templates/`` (sorted)."""
    return sorted(entry.name for entry in resources.files(__package__).joinpath("templates").iterdir() if entry.is_file())


def target_name(template: str) -> str:
    return RENAMES.get(template, template.removesuffix(".tmpl"))


def render(template: str, vault_name: str) -> str:
    """One template's text with ``{{vault_name}}`` filled in."""
    text = resources.files(__package__).joinpath("templates", template).read_text(encoding="utf-8")
    return text.replace("{{vault_name}}", vault_name)


def write_starter(root: Path, vault_name: str, dry_run: bool = False) -> dict[str, list[str]]:
    """Write every starter file and folder that does not exist yet; never overwrite.

    Raises:
        ValueError: when ``vault_name`` is not a lowercase slug.
    """
    if not NAME_RE.match(vault_name):
        raise ValueError(f"vault name must be a lowercase slug, got {vault_name!r}")
    created: list[str] = []
    kept: list[str] = []
    for template in template_names():
        relative = target_name(template)
        path = root / relative
        if path.exists():
            kept.append(relative)
            continue
        created.append(relative)
        if not dry_run:
            write_text_atomic(path, render(template, vault_name))
    for folder in FOLDERS:
        if not (root / folder).is_dir():
            created.append(f"{folder}/")
            if not dry_run:
                (root / folder).mkdir(parents=True, exist_ok=True)
    return {"created": created, "kept": kept}
