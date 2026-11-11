"""Frontmatter operations: check, set, patch, format. Pure functions over a ``Vault`` + page path."""
from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, ValidationError

from llm_wiki_toolbox.frontmatter.base import TOOL_MANAGED_FIELDS, BaseFrontmatter
from llm_wiki_toolbox.frontmatter.document import Page, as_mapping, render_page, write_atomic
from llm_wiki_toolbox.frontmatter.types import mint_id, normalize_path
from llm_wiki_toolbox.vault import Vault

PATCH_KEYS = frozenset({"set", "add", "remove"})
HEADING = re.compile(r"^(?P<level>#{1,6})\s+(?P<title>.+?)\s*$")


class Issue(BaseModel):
    """One validation finding on one page."""

    model_config = ConfigDict(frozen=True)

    path: str
    field: str = ""
    message: str
    severity: Literal["error", "warning"] = "error"

    def __str__(self) -> str:
        where = f"{self.path}: {self.field}: " if self.field else f"{self.path}: "
        return f"{where}{self.message}" + (" [warning]" if self.severity == "warning" else "")


class FrontmatterError(ValueError):
    """A write was refused; nothing was written. ``issues`` lists every reason."""

    def __init__(self, issues: Sequence[Issue]) -> None:
        self.issues = tuple(issues)
        super().__init__("\n".join(str(issue) for issue in self.issues))


# --------------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------------


def _location_issues(vault: Vault, relative: str) -> tuple[Optional[type[BaseFrontmatter]], list[Issue]]:
    kind = vault.kind_for_path(relative)
    if kind is None:
        folders = ", ".join(f"{folder}/" for folder in vault.folders.values())
        return None, [Issue(path=relative, message=f"folder belongs to no kind; valid folders: {folders}")]
    name = PurePosixPath(relative).name
    if not re.match(kind.info.filename_pattern, name):
        return kind, [Issue(path=relative, field="filename", message=f"{name!r} breaks the {kind.kind_name()} rule: {kind.info.filename}")]
    return kind, []


BRANCH_TAG = re.compile(r"^(constrained-str|str|date|bool|function-.*|tuple\[.*\]|list\[.*\]|.*\[.*\])$")
SOURCE_TAGS = frozenset({"raw", "page", "link", "note", "external"})
QUIET_TYPES = frozenset({"missing", "extra_forbidden", "value_error"})


def _location(loc: Sequence[Any]) -> str:
    """Join a Pydantic error location, dropping union-branch tags (``started.date`` → ``started``)."""
    parts = []
    for part in loc:
        after_index = bool(parts) and isinstance(parts[-1], int)
        is_source_tag = part in SOURCE_TAGS and after_index
        is_tag = is_source_tag or (isinstance(part, str) and BRANCH_TAG.match(part) and not (part == "date" and after_index))
        if not is_tag:
            parts.append(part)
    return ".".join(str(part) for part in parts)


def _short(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 80 else text[:77] + "…"


def _validation_issues(relative: str, error: ValidationError) -> list[Issue]:
    merged: dict[str, list[str]] = {}
    for item in error.errors(include_url=False):
        message = item["msg"].removeprefix("Value error, ")
        if item["type"] == "extra_forbidden":
            message = "field not allowed for this kind (see `llm-wiki fm spec`)"
        elif item["type"] not in QUIET_TYPES:
            message = f"{message} (got {_short(item['input'])})"
        messages = merged.setdefault(_location(item["loc"]), [])
        if message not in messages:
            messages.append(message)
    return [Issue(path=relative, field=field, message=" | or: ".join(messages)) for field, messages in merged.items()]


def validate_data(vault: Vault, relative: str, data: Mapping[str, Any]) -> tuple[Optional[BaseFrontmatter], list[Issue]]:
    """Validate frontmatter ``data`` for the page at ``relative``; returns the model or the issues."""
    kind, issues = _location_issues(vault, relative)
    if kind is None:
        return None, issues
    declared = data.get("kind")
    if declared not in vault.by_kind:
        issues.append(Issue(path=relative, field="kind", message=f"unknown kind {declared!r}; this vault defines: {', '.join(vault.by_kind)}"))
    elif declared != kind.kind_name():
        issues.append(Issue(path=relative, field="kind", message=f"kind {declared!r} lives in {vault.folders[declared]}/, file is in {kind.info.folder}/"))
    if issues:
        return None, issues
    try:
        model = kind.model_validate(dict(data), context=vault.context(relative))
    except ValidationError as error:
        return None, _validation_issues(relative, error)
    return model, _hierarchy_issues(vault, relative, model)


def _section_text(body: str, heading: str) -> Optional[str]:
    lines = body.splitlines()
    target = HEADING.match(heading.strip())
    if target is None:
        return None
    level, title = len(target["level"]), target["title"].strip().lower()
    for start, line in enumerate(lines):
        match = HEADING.match(line)
        found = match["title"].strip().lower() if match else ""
        if match and len(match["level"]) == level and (found == title or found.startswith(title + " ")):
            end = next((index for index in range(start + 1, len(lines)) if (other := HEADING.match(lines[index])) and len(other["level"]) <= level), len(lines))
            return "\n".join(lines[start + 1 : end])
    return None


def _hierarchy_issues(vault: Vault, relative: str, model: BaseFrontmatter) -> list[Issue]:
    parent = model.info.parent
    if parent is None or parent.listed_in is None:
        return []
    parent_path = getattr(model, parent.field)
    section = _section_text(Page.from_path(vault.root / parent_path).body, parent.listed_in)
    targets = {relative, os.path.relpath(relative, PurePosixPath(parent_path).parent.as_posix())}
    if section is not None and any(f"({target})" in section for target in targets):
        return []
    return [Issue(
        path=relative,
        field=parent.field,
        message=f"parent {parent_path} does not link this page under {parent.listed_in!r}",
        severity="warning",
    )]


def check_page(vault: Vault, relative: str, against: Optional[str] = None) -> list[Issue]:
    """Validate one page. Missing tool-managed ``id``/``vault`` are reported, then filled to check the rest."""
    try:
        page = Page.from_path(vault.root / relative)
    except (ValueError, UnicodeDecodeError) as error:  # malformed YAML is a finding, not a crash
        return [Issue(path=relative, message=f"unreadable frontmatter: {error}")]
    if page.frontmatter is None:
        _, issues = _location_issues(vault, relative)
        return [*issues, Issue(path=relative, message="no frontmatter block")]
    data = dict(page.frontmatter)
    issues = []
    for name, filler in (("id", mint_id), ("vault", lambda: vault.name)):
        if name not in data:
            issues.append(Issue(path=relative, field=name, message="missing (tool-managed; `llm-wiki fm format` adds it)"))
            data[name] = filler()
    model, found = validate_data(vault, relative, data)
    issues.extend(found)
    if model is not None and not model.summary:
        issues.append(Issue(path=relative, field="summary", severity="warning",
                            message="missing: one line for index.md (`llm-wiki index build` shows the page without it)"))
    if against is not None and "id" in page.frontmatter:
        previous = git_frontmatter(vault, relative, against)
        if previous is not None and previous.get("id") not in (None, page.frontmatter["id"]):
            issues.append(Issue(path=relative, field="id", message=f"changed since {against}: {previous['id']} → {page.frontmatter['id']}"))
    return issues


def check_vault(vault: Vault, paths: Optional[Sequence[str]] = None, against: Optional[str] = None) -> list[Issue]:
    """Check ``paths`` (default: every page); with no ``paths``, also check id uniqueness."""
    targets = list(paths) if paths else vault.page_paths()
    issues = [issue for relative in targets for issue in check_page(vault, relative, against)]
    if not paths:
        ids = {relative: Page.from_path(vault.root / relative).frontmatter for relative in targets}
        counts = Counter(data["id"] for data in ids.values() if data and "id" in data)
        issues.extend(
            Issue(path=relative, field="id", message=f"duplicate id {data['id']!r}")
            for relative, data in ids.items()
            if data and counts.get(data.get("id"), 0) > 1
        )
    return issues


# --------------------------------------------------------------------------------------------
# Writes
# --------------------------------------------------------------------------------------------


def git_frontmatter(vault: Vault, relative: str, ref: str = "HEAD") -> Optional[dict[str, Any]]:
    """Return the frontmatter of ``relative`` at git ``ref``, or ``None`` if unavailable."""
    result = subprocess.run(
        ["git", "-C", str(vault.root), "show", f"{ref}:./{relative}"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        return None
    try:
        return Page.from_text(result.stdout).frontmatter
    except ValueError:
        return None


def _reject_tool_managed(relative: str, keys: Sequence[str]) -> None:
    if managed := [key for key in keys if key in TOOL_MANAGED_FIELDS]:
        raise FrontmatterError([Issue(path=relative, field=key, message=f"{key} is tool-managed; remove it from the payload") for key in managed])


def _write(vault: Vault, relative: str, data: Mapping[str, Any], body: str) -> BaseFrontmatter:
    model, issues = validate_data(vault, relative, data)
    if model is None:
        raise FrontmatterError(issues)
    write_atomic(vault.root / relative, render_page(model, body))
    return model


def set_frontmatter(vault: Vault, relative: str, payload: Mapping[str, Any], today: dt.date) -> BaseFrontmatter:
    """Create or replace the frontmatter of ``relative`` from ``payload`` (content fields only).

    Keeps an existing ``id``/``created``; when the page has no frontmatter (e.g. rewritten body-only),
    recovers them from git ``HEAD`` before minting new ones. Nothing is written on failure.
    """
    payload = as_mapping(payload)
    _reject_tool_managed(relative, list(payload))
    kind, issues = _location_issues(vault, relative)
    if kind is None or issues:
        raise FrontmatterError(issues)
    page = Page.from_path(vault.root / relative)
    previous = page.frontmatter or git_frontmatter(vault, relative) or {}
    data = {
        "id": previous.get("id") or mint_id(),
        "vault": vault.name,
        "kind": kind.kind_name(),
        "created": previous.get("created") or today,
        "updated": today,
        **payload,
    }
    return _write(vault, relative, data, page.body)


def _managed_defaults(vault: Vault, relative: str) -> dict[str, Any]:
    """``id``/``vault`` for a page written before ids existed: the id from git HEAD, else a new one."""
    previous = git_frontmatter(vault, relative) or {}
    return {"id": previous.get("id") or mint_id(), "vault": vault.name}


def _list_key(value: Any) -> Any:
    return normalize_path(value) if isinstance(value, str) else repr(sorted(value.items())) if isinstance(value, dict) else value


def patch_frontmatter(vault: Vault, relative: str, patch: Mapping[str, Any], today: dt.date) -> BaseFrontmatter:
    """Apply ``{"set": {...}, "add": {field: [...]}, "remove": {field: [...]}}`` and bump ``updated``."""
    patch = as_mapping(patch)
    if unknown := sorted(set(patch) - PATCH_KEYS):
        raise FrontmatterError([Issue(path=relative, message=f"unknown patch key(s) {unknown}; expected set, add, remove")])
    page = Page.from_path(vault.root / relative)
    if page.frontmatter is None:
        raise FrontmatterError([Issue(path=relative, message="no frontmatter to patch; use `llm-wiki fm set`")])
    operations = {key: as_mapping(patch.get(key, {})) for key in PATCH_KEYS}
    _reject_tool_managed(relative, [key for operation in operations.values() for key in operation])
    data = {**_managed_defaults(vault, relative), **page.frontmatter, **operations["set"]}
    for field, items in operations["add"].items():
        current = list(data.get(field) or [])
        data[field] = current + [item for item in items if _list_key(item) not in {_list_key(value) for value in current}]
    for field, items in operations["remove"].items():
        dropped = {_list_key(item) for item in items}
        data[field] = [value for value in data.get(field) or [] if _list_key(value) not in dropped]
    data["updated"] = today
    return _write(vault, relative, data, page.body)


def format_page(vault: Vault, relative: str, dry_run: bool = False) -> tuple[bool, list[Issue]]:
    """Re-render a page canonically, adding a missing ``id``/``vault``. Invalid pages are left alone.

    Returns ``(changed, issues)``; ``updated`` is not bumped.
    """
    path = vault.root / relative
    page = Page.from_path(path)
    if page.frontmatter is None:
        return False, check_page(vault, relative)
    data = {**_managed_defaults(vault, relative), **page.frontmatter}
    model, issues = validate_data(vault, relative, data)
    if model is None:
        return False, issues
    text = render_page(model, page.body)
    changed = text != path.read_text(encoding="utf-8")
    if changed and not dry_run:
        write_atomic(path, text)
    return changed, issues
