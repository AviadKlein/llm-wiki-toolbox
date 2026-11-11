"""Reusable annotated types for page frontmatter.

Validation that needs the filesystem (does a referenced page exist? is it the right kind?) reads
the vault from Pydantic's validation context, built by ``Vault.context()``::

    {"root": Path, "vault_name": str, "folders": {kind: folder}, "path": "pages/x/y.md" | None}

Without a context, only the *shape* of values is checked (used for schema export and unit tests).
"""
from __future__ import annotations

import datetime as dt
import re
import secrets
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Callable, Mapping, Optional, Union

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    ValidationInfo,
)

MARKDOWN_LINK = re.compile(r"^\[(?P<title>.*)\]\((?P<target>[^)\s]+)\)$")
ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"  # Crockford base32, lowercase
ID_LENGTH = 10
ID_PATTERN = rf"^[{ID_ALPHABET}]{{{ID_LENGTH}}}$"
PARTIAL_DATE_PATTERN = r"^\d{4}(-(0[1-9]|1[0-2]))?$"


# --------------------------------------------------------------------------------------------
# Metadata markers (read by the loader and by `fm spec`)
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TypeLabel:
    """Human-readable type name shown by ``llm-wiki fm spec``."""

    label: str


@dataclass(frozen=True, slots=True)
class RefTo:
    """Marks a field as a reference to pages of the given kinds (empty = any kind)."""

    kinds: tuple[str, ...]
    allows_name: bool = False


# --------------------------------------------------------------------------------------------
# Paths and references
# --------------------------------------------------------------------------------------------


def normalize_path(value: Any) -> Any:
    """Unwrap ``[title](path)`` and strip ``./`` so every reference is stored as a bare path."""
    if not isinstance(value, str):
        return value
    value = value.strip()
    if match := MARKDOWN_LINK.match(value):
        value = match["target"]
    while value.startswith("./"):
        value = value[2:]
    return value


def _check_relative(value: str) -> None:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ValueError(f"expected a vault-relative path, got {value!r}")


def _context(info: ValidationInfo) -> Optional[Mapping[str, Any]]:
    return info.context if isinstance(info.context, Mapping) and "root" in info.context else None


def _check_page_ref(value: str, kinds: tuple[str, ...], info: ValidationInfo) -> str:
    _check_relative(value)
    if not value.endswith(".md"):
        raise ValueError(f"expected a path to a .md page, got {value!r}")
    context = _context(info)
    if context is None:
        return value
    folders: Mapping[str, str] = context["folders"]
    allowed = {kind: folders[kind] for kind in kinds} if kinds else dict(folders)
    parent = PurePosixPath(value).parent.as_posix()
    if parent not in allowed.values():
        expected = ", ".join(f"{folder}/ ({kind})" for kind, folder in allowed.items())
        raise ValueError(f"expected a page under {expected}; got {value!r}")
    if not (Path(context["root"]) / value).is_file():
        raise ValueError(f"page not found: {value!r}")
    return value


def _ref_validator(kinds: tuple[str, ...], allows_name: bool) -> Callable[[str, ValidationInfo], str]:
    def validate(value: str, info: ValidationInfo) -> str:
        if allows_name and "/" not in value and not value.endswith(".md"):
            if not value:
                raise ValueError("expected a name or a page path, got an empty string")
            return value
        return _check_page_ref(value, kinds, info)

    return validate


def Ref(*kinds: str) -> Any:
    """A reference to a page of one of ``kinds`` (any kind when none given), stored as a bare path.

    Accepts ``pages/x/y.md``, ``./pages/x/y.md`` or ``[Title](pages/x/y.md)``.
    """
    label = "ref→" + "|".join(kinds) if kinds else "ref→any page"
    return Annotated[
        str,
        BeforeValidator(normalize_path),
        AfterValidator(_ref_validator(kinds, allows_name=False)),
        RefTo(kinds),
        TypeLabel(label),
    ]


def NameOrRef(*kinds: str) -> Any:
    """Like :func:`Ref`, but a plain name (no ``/``, no ``.md``) is also accepted."""
    label = "name or ref→" + "|".join(kinds)
    return Annotated[
        str,
        BeforeValidator(normalize_path),
        AfterValidator(_ref_validator(kinds, allows_name=True)),
        RefTo(kinds, allows_name=True),
        TypeLabel(label),
    ]


AnyRef = Ref()


# --------------------------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------------------------


class NoteSource(BaseModel):
    """A first-hand statement used as a source (e.g. something the vault owner said)."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    said_by: str = Field(min_length=1, description="Who said it.")
    date: dt.date = Field(description="When it was said (YYYY-MM-DD).")
    note: str = Field(min_length=1, description="What was said, in one or two sentences.")


class ExternalSource(BaseModel):
    """Material outside the vault with no stable link: web research, a local repo, a tool, a hosted page."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    external: str = Field(min_length=1, description="What was consulted and where (site, repo path, tool), in one line.")
    date: Optional[dt.date] = Field(default=None, description="When it was consulted (YYYY-MM-DD), if known.")


def _check_raw(value: str, info: ValidationInfo) -> str:
    _check_relative(value)
    context = _context(info)
    if context is not None and not (Path(context["root"]) / value).is_file():
        raise ValueError(f"raw file not found: {value!r}")
    return value


def _check_link(value: str) -> str:
    match = MARKDOWN_LINK.match(value)
    if match is None or not match["target"].startswith(("http://", "https://")):
        raise ValueError(f"expected a titled link [title](https://…), got {value!r}")
    if not match["title"].strip():
        raise ValueError(f"linked source needs a title, got {value!r}")
    return value


RawSource = Annotated[str, BeforeValidator(normalize_path), AfterValidator(_check_raw)]
PageSource = Annotated[str, BeforeValidator(normalize_path), AfterValidator(_ref_validator((), False))]
LinkedSource = Annotated[str, BeforeValidator(str.strip), AfterValidator(_check_link)]


def _source_tag(value: Any) -> Optional[str]:
    match value:
        case ExternalSource():
            return "external"
        case NoteSource():
            return "note"
        case dict():
            return "external" if "external" in value else "note"
        case str():
            link = MARKDOWN_LINK.match(value.strip())
            if link is not None and link["target"].startswith(("http://", "https://")):
                return "link"
            path = normalize_path(value)
            if path.startswith("raw/"):
                return "raw"
            if path.endswith(".md") and "/" in path:
                return "page"
    return None


SourceEntry = Annotated[
    Union[
        Annotated[RawSource, Tag("raw")],
        Annotated[PageSource, Tag("page")],
        Annotated[LinkedSource, Tag("link")],
        Annotated[NoteSource, Tag("note")],
        Annotated[ExternalSource, Tag("external")],
    ],
    Discriminator(
        _source_tag,
        custom_error_type="invalid_source",
        custom_error_message=(
            "expected a raw/… path, a page path, a [title](https://…) link, "
            "a note {said_by, date, note}, or an external {external, date?}"
        ),
    ),
    TypeLabel("source: raw/… path | page path | [title](https://…) | {said_by, date, note} | {external, date?}"),
]


# --------------------------------------------------------------------------------------------
# Tags
# --------------------------------------------------------------------------------------------

TAG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"


def _normalize_tag(value: Any) -> Any:
    """Lowercase and hyphenate (``"Data Science"`` → ``"data-science"``); YAML ints become strings."""
    match value:
        case bool():
            return value
        case int():
            return str(value)
        case str():
            return re.sub(r"[\s_]+", "-", value.strip().lower())
    return value


def _check_tag(value: str) -> str:
    if not re.match(TAG_PATTERN, value):
        raise ValueError(f"expected a lowercase, hyphen-separated tag (letters and digits only), got {value!r}")
    return value


Tag = Annotated[
    str,
    BeforeValidator(_normalize_tag),
    AfterValidator(_check_tag),
    TypeLabel("tag: lowercase-hyphenated"),
]


# --------------------------------------------------------------------------------------------
# Ids and dates
# --------------------------------------------------------------------------------------------

PageId = Annotated[str, Field(pattern=ID_PATTERN), TypeLabel("page id (tool-managed)")]


def mint_id() -> str:
    """Return a new random page id (10 Crockford-base32 characters)."""
    return "".join(secrets.choice(ID_ALPHABET) for _ in range(ID_LENGTH))


PartialDate = Annotated[
    Union[dt.date, Annotated[str, Field(pattern=PARTIAL_DATE_PATTERN)]],
    Field(union_mode="left_to_right"),
    TypeLabel("date: YYYY-MM-DD | YYYY-MM | YYYY"),
]


def dedupe(values: tuple[Any, ...]) -> tuple[Any, ...]:
    """Drop repeated entries, keeping first-seen order."""
    return tuple(dict.fromkeys(values))
