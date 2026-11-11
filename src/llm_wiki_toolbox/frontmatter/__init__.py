"""Typed page frontmatter. Public API for vault ``kinds.py`` files."""
from llm_wiki_toolbox.frontmatter.base import BaseFrontmatter, KindInfo, Parent, Synthesis
from llm_wiki_toolbox.frontmatter.types import (
    AnyRef,
    NameOrRef,
    ExternalSource,
    NoteSource,
    PageId,
    PartialDate,
    Ref,
    SourceEntry,
    Tag,
    mint_id,
)

__all__ = [
    "AnyRef",
    "BaseFrontmatter",
    "KindInfo",
    "NameOrRef",
    "ExternalSource",
    "NoteSource",
    "PageId",
    "Parent",
    "PartialDate",
    "Ref",
    "SourceEntry",
    "Synthesis",
    "Tag",
    "mint_id",
]
