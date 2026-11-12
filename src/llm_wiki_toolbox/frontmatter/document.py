"""Split, parse, render and atomically write pages (frontmatter block + markdown body).

Rendering is deterministic: the same model always yields the same bytes.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

from llm_wiki_toolbox.frontmatter.base import BaseFrontmatter
from llm_wiki_toolbox.fsops import write_text_atomic

FRONTMATTER_BLOCK = re.compile(r"\A---[ \t]*\r?\n(?P<yaml>.*?)(?:\r?\n)?---[ \t]*(?:\r?\n|\Z)", re.S)
HEAD_FIELDS = ("id", "vault", "kind", "title", "summary", "aliases", "tags", "created", "updated")
TAIL_FIELDS = ("sources", "links")
FLOW_FIELDS = frozenset({"aliases", "tags"})


class _FlowList(list):
    """A list rendered in YAML flow style: ``[a, b]``."""


class _Dumper(yaml.SafeDumper):
    """SafeDumper with indented block sequences and flow-style marker lists."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
        return super().increase_indent(flow, False)


_Dumper.add_representer(_FlowList, lambda dumper, data: dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True))


@dataclass(frozen=True, slots=True)
class Page:
    """A page split into its parsed frontmatter (``None`` when absent) and its body.

    Attributes:
        frontmatter: The parsed YAML mapping, or ``None`` when the page has no frontmatter block.
        body: Everything after the frontmatter block, with leading blank lines removed.
    """

    frontmatter: Optional[dict[str, Any]]
    body: str

    @classmethod
    def from_text(cls, text: str) -> Page:
        """Split ``text``; raises ``ValueError`` when the frontmatter block is not a YAML mapping."""
        match = FRONTMATTER_BLOCK.match(text)
        if match is None:
            return cls(frontmatter=None, body=text.lstrip("\n"))
        data = yaml.safe_load(match["yaml"]) if match["yaml"].strip() else {}
        if not isinstance(data, dict):
            raise ValueError(f"frontmatter must be a YAML mapping, got {type(data).__name__}")
        return cls(frontmatter=data, body=text[match.end():].lstrip("\n"))

    @classmethod
    def from_path(cls, path: Path) -> Page:
        """Read and split the page at ``path`` (a missing file is an empty page)."""
        return cls.from_text(path.read_text(encoding="utf-8")) if path.exists() else cls(frontmatter=None, body="")


def _plain(value: Any) -> Any:
    match value:
        case tuple() | list():
            return [_plain(item) for item in value]
        case dict():
            return {key: _plain(item) for key, item in value.items()}
        case _:
            return value


def ordered_data(model: BaseFrontmatter) -> dict[str, Any]:
    """Return the model as plain data in canonical key order (head, kind fields, tail)."""
    data = _plain(model.model_dump(mode="python", exclude_none=True))
    middle = [key for key in data if key not in HEAD_FIELDS and key not in TAIL_FIELDS]
    return {key: data[key] for key in (*HEAD_FIELDS, *middle, *TAIL_FIELDS) if key in data}


def render_frontmatter(model: BaseFrontmatter) -> str:
    """Render ``model`` as a ``---`` delimited YAML block, ending with a newline."""
    return render_data(ordered_data(model))


def canonical_order(data: dict[str, Any]) -> dict[str, Any]:
    """Plain frontmatter data in canonical key order (head, other fields, tail)."""
    middle = [key for key in data if key not in HEAD_FIELDS and key not in TAIL_FIELDS]
    return {key: data[key] for key in (*HEAD_FIELDS, *middle, *TAIL_FIELDS) if key in data}


def render_data(data: dict[str, Any]) -> str:
    """Render plain frontmatter data (already ordered) as a ``---`` block, the same way as a model."""
    data = {key: _FlowList(value) if key in FLOW_FIELDS and isinstance(value, list) else value for key, value in data.items()}
    text = yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=float("inf"), default_flow_style=False)
    return f"---\n{text}---\n"


def render_page(model: BaseFrontmatter, body: str) -> str:
    """Compose the canonical page text: frontmatter, one blank line, body."""
    body = body.lstrip("\n")
    return render_frontmatter(model) + ("\n" + body if body else "")


def write_atomic(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically (UTF-8, ``\\n`` line endings); see ``fsops.write_text_atomic``."""
    write_text_atomic(path, text)


def as_payload_value(value: Any) -> Any:
    """Turn YAML-loaded values into JSON-friendly ones (dates → ISO strings) for display."""
    match value:
        case dt.date():
            return value.isoformat()
        case list() | tuple():
            return [as_payload_value(item) for item in value]
        case dict():
            return {key: as_payload_value(item) for key, item in value.items()}
        case _:
            return value


def as_mapping(value: Any) -> Mapping[str, Any]:
    """Return ``value`` if it is a mapping, else raise ``TypeError`` naming its type."""
    if not isinstance(value, Mapping):
        raise TypeError(f"expected a JSON object, got {type(value).__name__}")
    return value
