"""Base frontmatter model, per-kind metadata, and stock kinds shared by every vault."""
from __future__ import annotations

import datetime as dt
import re
from typing import Annotated, Any, ClassVar, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from llm_wiki_toolbox.frontmatter.types import AnyRef, PageId, SourceEntry, Tag, dedupe

TOOL_MANAGED_FIELDS = ("id", "vault", "kind", "created", "updated")
DEFAULT_FILENAME_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*\.md$"


class Parent(BaseModel):
    """Declares that a kind lives under a parent kind (e.g. ml-task → project).

    Attributes:
        kind: The parent kind.
        field: The child's frontmatter field holding the parent reference.
        listed_in: Heading of the parent body section that must link to each child (optional).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str = Field(min_length=1)
    field: str = Field(min_length=1)
    listed_in: Optional[str] = None


IndexSort = Literal["title", "-title", "path", "-path", "created", "-created", "updated", "-updated"]


class KindInfo(BaseModel):
    """Everything an agent needs to know about a kind, other than its fields.

    ``llm-wiki fm kinds`` and ``llm-wiki fm spec`` print this; it replaces the prose that used to
    live in each vault's SCHEMA.md.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    folder: str = Field(pattern=r"^[a-z0-9_-]+(/[a-z0-9_-]+)*$", description="Vault-relative folder, no trailing slash.")
    purpose: str = Field(min_length=1)
    use_when: str = ""
    not_when: str = ""
    filename: str = "kebab-case ASCII slug"
    filename_pattern: str = DEFAULT_FILENAME_PATTERN
    body_sections: tuple[str, ...] = ()
    index_heading: str = Field(min_length=1)
    index_line: str = Field(
        default="[Title](path) — one-line summary.",
        description="Prose description of the index line (shown by `fm spec`); `index_fields` drives the generator.",
    )
    index_fields: tuple[str, ...] = Field(
        default=(),
        description="Fields shown before the summary on the index line, in order: `[title](path) — a; b; c. summary`. "
        "A field that points at a page shows that page's title.",
    )
    index_sort: IndexSort = Field(default="title", description="Order of lines in the section; `-` reverses (e.g. `-path` = newest dated file first).")
    lint_notes: tuple[str, ...] = ()
    parent: Optional[Parent] = None

    @field_validator("filename_pattern")
    @classmethod
    def _compiles(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as error:
            raise ValueError(f"filename_pattern is not a valid regex: {value!r} ({error})") from error
        return value


Strings = Annotated[tuple[str, ...], AfterValidator(dedupe)]


class BaseFrontmatter(BaseModel):
    """Universal frontmatter fields. Every vault kind subclasses this and narrows ``kind``.

    ``id``, ``vault``, ``kind``, ``created`` and ``updated`` are tool-managed: the CLI fills them
    and rejects them in payloads.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    info: ClassVar[KindInfo]

    id: PageId = Field(description="Stable page id. Tool-managed; never written by hand.")
    vault: str = Field(min_length=1, description="Vault name. Tool-managed.")
    kind: str = Field(description="Page kind. Tool-managed (derived from the folder).")
    title: str = Field(min_length=1, description="Human-readable title.")
    summary: Optional[str] = Field(
        default=None,
        description="One line (prose) for index.md; the kind's index_fields are shown before it automatically, so do not repeat them.",
    )
    aliases: Strings = Field(default=(), description="Alternative names; used for fuzzy linking.")
    tags: Annotated[tuple[Tag, ...], AfterValidator(dedupe)] = Field(
        default=(), description="Free-form tags; lowercase, hyphen-separated (normalised on input)."
    )
    created: dt.date = Field(description="Date first written. Tool-managed.")
    updated: dt.date = Field(description="Date last changed. Tool-managed.")
    sources: Annotated[tuple[SourceEntry, ...], AfterValidator(dedupe)] = Field(
        min_length=1,
        description=(
            "What this page draws from (at least one): raw/… paths, page paths, "
            "[title](https://…) links, notes {said_by, date, note} for first-hand statements, or "
            "{external, date?} for material outside the vault with no stable link (web research, "
            "a local repo, a tool). "
            "A kind may relax this by redefining `sources` with a default of ()."
        ),
    )
    links: Annotated[tuple[AnyRef, ...], AfterValidator(dedupe)] = Field(
        default=(), description="Paths of other wiki pages referenced in the body."
    )

    @model_validator(mode="after")
    def _check_universal(self, info: ValidationInfo) -> BaseFrontmatter:
        if self.created > self.updated:
            raise ValueError(f"created must be <= updated, got created={self.created}, updated={self.updated}")
        context = info.context if isinstance(info.context, dict) else {}
        if "vault_name" in context and self.vault != context["vault_name"]:
            raise ValueError(f"vault must be {context['vault_name']!r}, got {self.vault!r}")
        if (path := context.get("path")) is not None and path in self.links:
            raise ValueError(f"a page must not link to itself: {path!r}")
        return self

    @classmethod
    def kind_name(cls) -> str:
        """Return the single literal value of this class's ``kind`` field."""
        annotation = cls.model_fields["kind"].annotation
        args = getattr(annotation, "__args__", ())
        if getattr(annotation, "__origin__", None) is not Literal or len(args) != 1:
            raise TypeError(f"{cls.__name__}.kind must be Literal['<one kind>'], got {annotation!r}")
        return args[0]

    @classmethod
    def content_fields(cls) -> dict[str, Any]:
        """Return the fields a payload may set (everything except tool-managed ones)."""
        return {name: field for name, field in cls.model_fields.items() if name not in TOOL_MANAGED_FIELDS}


class Synthesis(BaseFrontmatter):
    """Stock kind: a filed answer to a question, built from other pages."""

    kind: Literal["synthesis"]
    info: ClassVar[KindInfo] = KindInfo(
        folder="syntheses",
        purpose="A filed answer to a question: analysis, comparison or exploration built from other pages.",
        use_when="The human asked for the answer to be filed, or a query produced a reusable analysis they approved filing.",
        not_when="The content summarises one source (use the source kind) or describes one entity (use its kind).",
        index_heading="Syntheses",
        lint_notes=("Every claim cites a page or source; `sources` lists everything read to produce it.",),
    )
