"""Human/agent-readable descriptions of a vault's kinds (``fm kinds``, ``fm spec``, ``fm tree``)."""
from __future__ import annotations

import datetime as dt
import types
import typing
from typing import Any, Literal, Optional

from pydantic.fields import FieldInfo

from llm_wiki_toolbox.frontmatter.base import TOOL_MANAGED_FIELDS, BaseFrontmatter
from llm_wiki_toolbox.frontmatter.document import Page
from llm_wiki_toolbox.frontmatter.types import RefTo, TypeLabel, normalize_path
from llm_wiki_toolbox.vault import Vault


def describe_type(annotation: Any, metadata: Optional[list[Any]] = None) -> str:
    """Return a short readable type for ``annotation`` (labels from ``TypeLabel`` win)."""
    for marker in [*(metadata or []), *getattr(annotation, "__metadata__", ())]:
        if isinstance(marker, TypeLabel):
            return marker.label
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is typing.Annotated:
        return describe_type(args[0], list(args[1:]))
    if origin is Literal:
        return "one of: " + " | ".join(str(arg) for arg in args)
    if origin in (typing.Union, types.UnionType):
        return " | ".join(describe_type(arg) for arg in args if arg is not type(None))
    if origin in (tuple, list):
        return f"list of {describe_type(args[0])}" if args else "list"
    match annotation:
        case _ if annotation is dt.date:
            return "date YYYY-MM-DD"
        case _ if annotation is bool:
            return "true | false"
        case _ if annotation is str:
            return "text"
    return getattr(annotation, "__name__", str(annotation))


def _example(annotation: Any, metadata: list[Any], vault: Vault) -> Any:
    markers = [*metadata, *getattr(annotation, "__metadata__", ())]
    if refs := [marker for marker in markers if isinstance(marker, RefTo)]:
        kinds = refs[0].kinds or tuple(vault.folders)
        return f"{vault.folders[kinds[0]]}/<slug>.md"
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is typing.Annotated:
        return _example(args[0], list(args[1:]), vault)
    if origin is Literal:
        return args[0]
    if origin in (typing.Union, types.UnionType):
        return _example(next(arg for arg in args if arg is not type(None)), [], vault)
    if origin in (tuple, list):
        return [_example(args[0], [], vault)] if args else []
    match annotation:
        case _ if annotation is dt.date:
            return "YYYY-MM-DD"
        case _ if annotation is bool:
            return False
    return "<text>"


def field_rows(kind: type[BaseFrontmatter]) -> list[dict[str, Any]]:
    """Describe every field of ``kind`` (name, type, required, managed, description)."""
    rows = []
    for name, info in kind.model_fields.items():
        rows.append({
            "name": name,
            "type": describe_type(info.annotation, list(info.metadata)),
            "required": info.is_required(),
            "tool_managed": name in TOOL_MANAGED_FIELDS,
            "description": info.description or "",
        })
    return rows


def example_payload(kind: type[BaseFrontmatter], vault: Vault) -> dict[str, Any]:
    """Build a plausible ``fm set`` payload for ``kind`` (required content fields + sources/links)."""
    payload = {}
    for name, info in kind.content_fields().items():
        if info.is_required() or name in ("sources", "links"):
            payload[name] = _example(info.annotation, list(info.metadata), vault)
    if "sources" in payload:
        payload["sources"] = ["raw/assets/<file>", {"said_by": "<name>", "date": "YYYY-MM-DD", "note": "<statement>"}]
    return payload


def kind_card(kind: type[BaseFrontmatter], vault: Vault) -> dict[str, Any]:
    """Everything about one kind, as data (the ``--json`` form of ``fm spec``)."""
    info = kind.info
    return {
        "kind": kind.kind_name(),
        "vault": vault.name,
        **info.model_dump(mode="json"),
        "children": [child.kind_name() for child in vault.children_of(kind.kind_name())],
        "fields": field_rows(kind),
        "example_set_payload": example_payload(kind, vault),
    }


def _hierarchy_lines(vault: Vault) -> list[str]:
    lines = []

    def walk(kind: type[BaseFrontmatter], depth: int) -> None:
        parent = kind.info.parent
        suffix = f"   (field `{parent.field}`" + (f"; parent lists it under {parent.listed_in!r})" if parent.listed_in else ")") if parent else ""
        lines.append(("   " * (depth - 1) + "└─ " if depth else "") + kind.kind_name() + suffix)
        for child in vault.children_of(kind.kind_name()):
            walk(child, depth + 1)

    for root in [kind for kind in vault.kinds if kind.info.parent is None and vault.children_of(kind.kind_name())]:
        walk(root, 0)
    return lines


def render_kinds(vault: Vault) -> str:
    """Text for ``llm-wiki fm kinds``."""
    out = [f"Vault {vault.name!r} — {len(vault.kinds)} kinds (defined in {vault.root / 'kinds.py'})", ""]
    if vault.guide:
        out += ["## How to choose a kind", "", vault.guide, ""]
    if hierarchy := _hierarchy_lines(vault):
        out += ["## Hierarchy (child → parent through frontmatter)", "", *hierarchy, ""]
    out += ["## Kinds", ""]
    for kind in vault.kinds:
        info = kind.info
        out.append(f"- {kind.kind_name()}  ({info.folder}/) — {info.purpose}")
        if info.use_when:
            out.append(f"    use when: {info.use_when}")
        if info.not_when:
            out.append(f"    not when: {info.not_when}")
    out += ["", "Next: `llm-wiki fm spec <kind>` before writing a page of that kind."]
    return "\n".join(out)


def render_spec(kind: type[BaseFrontmatter], vault: Vault) -> str:
    """Text for ``llm-wiki fm spec <kind>``."""
    import json

    card, info = kind_card(kind, vault), kind.info
    out = [f"# kind: {card['kind']}  (vault {vault.name!r}, folder {info.folder}/)", "", info.purpose, ""]
    for label, value in (("Use when", info.use_when), ("Not when", info.not_when)):
        if value:
            out.append(f"{label}: {value}")
    if info.parent:
        out.append(f"Parent: {info.parent.kind} via `{info.parent.field}`" + (f"; the parent lists this page under {info.parent.listed_in!r}" if info.parent.listed_in else ""))
    if card["children"]:
        out.append(f"Children: {', '.join(card['children'])}")
    out += [f"Filename: {info.filename}  (regex {info.filename_pattern})", "", "## Fields (you supply)", ""]
    for row in card["fields"]:
        if not row["tool_managed"]:
            required = "required" if row["required"] else "optional"
            out.append(f"- {row['name']}: {row['type']} [{required}]" + (f" — {row['description']}" if row["description"] else ""))
    managed = ", ".join(row["name"] for row in card["fields"] if row["tool_managed"])
    out += ["", f"Tool-managed (never in a payload): {managed}", ""]
    if info.body_sections:
        out += ["## Body sections", "", *[f"- {section}" for section in info.body_sections], ""]
    shown = "; ".join(f"<{name}>" for name in info.index_fields)
    generated = f"[<title>](<path>) — {shown + '. ' if shown else ''}<summary>"
    out += ["## Index", "", f"Section `## {info.index_heading}`, generated by `llm-wiki index build` as: {generated}",
            f"Put only the prose in `summary` ({info.index_line}); never edit index.md by hand.", ""]
    if info.lint_notes:
        out += ["## Checks you must do yourself", "", *[f"- {note}" for note in info.lint_notes], ""]
    out += [
        "## Write it",
        "",
        "1. Write the body (no `---` block) to the page file.",
        f"2. llm-wiki fm set {info.folder}/<slug>.md <<'JSON'",
        json.dumps(card["example_set_payload"], indent=2, ensure_ascii=False),
        "JSON",
        "Update later: llm-wiki fm patch <path> with {\"set\": {...}, \"add\": {field: [...]}, \"remove\": {field: [...]}}",
    ]
    return "\n".join(out)


def render_tree(vault: Vault, relative: str) -> str:
    """Text for ``llm-wiki fm tree <path>``: the page's parent chain and its children."""
    lines, current, depth = [], relative, 0
    chain = []
    while current is not None:
        frontmatter = Page.from_path(vault.root / current).frontmatter or {}
        kind = vault.kind_for_path(current)
        chain.append(f"{current}  [{frontmatter.get('kind', '?')}]")
        parent = kind.info.parent if kind else None
        current = normalize_path(frontmatter.get(parent.field)) if parent and frontmatter.get(parent.field) else None
    for depth, entry in enumerate(reversed(chain)):
        lines.append(("   " * (depth - 1) + "└─ " if depth else "") + entry)
    kind = vault.kind_for_path(relative)
    for child_kind in vault.children_of(kind.kind_name()) if kind else ():
        field = child_kind.info.parent.field
        for path in vault.page_paths():
            if vault.kind_for_path(path) is child_kind and (Page.from_path(vault.root / path).frontmatter or {}).get(field) and normalize_path((Page.from_path(vault.root / path).frontmatter or {})[field]) == relative:
                lines.append("   " * len(chain[:-1]) + f"   └─ {path}  [{child_kind.kind_name()}]")
    return "\n".join(lines)
