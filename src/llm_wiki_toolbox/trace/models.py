"""Trace events: one JSON line each in ``<vault>/queries.jsonl``, plus the assembled ``Trace`` view."""
from __future__ import annotations

import datetime as dt
import os
import time
from typing import Annotated, Literal, Optional, Union

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter

SCHEMA_VERSION = 1
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_ulid() -> str:
    """Mint a ULID: 48-bit millisecond timestamp + 80 random bits, Crockford base32 (26 chars)."""
    value = (time.time_ns() // 1_000_000) << 80 | int.from_bytes(os.urandom(10), "big")
    return "".join(CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


def _aware(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        raise ValueError(f"timestamp must be timezone-aware, got {value.isoformat()!r}")
    return value


def _vault_relative(value: str) -> str:
    if value.startswith("/") or value.startswith("../") or "/../" in value or value in ("", "."):
        raise ValueError(f"expected a vault-relative path, got {value!r}")
    return value


AwareDatetime = Annotated[dt.datetime, AfterValidator(_aware)]
VaultPath = Annotated[str, AfterValidator(_vault_relative)]
Ulid = Annotated[str, Field(pattern=r"^[0-9A-HJKMNP-TV-Z]{26}$")]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TraceEvent(_Frozen):
    """Common head of every line in ``queries.jsonl``.

    Attributes:
        v: Schema version the line was written with.
        query_id: ULID minted when the query started; sortable by time.
        at: When the event happened (timezone-aware).
        event: Which event this line is.
    """

    v: Literal[1] = SCHEMA_VERSION
    query_id: Ulid
    at: AwareDatetime
    event: Literal["start", "read", "search", "end"]


class SessionRef(_Frozen):
    """Pointer into the harness transcript; the trace never copies content."""

    harness: Literal["claude-code", "cursor"]
    session_id: str = Field(min_length=1)
    turn_id: Optional[str] = None
    transcript_path: Optional[str] = None


class StartEvent(TraceEvent):
    """A ``/wiki-query`` started; written lazily, on the query's first event in this vault."""

    event: Literal["start"] = "start"
    prompt: str
    session: SessionRef
    git_head: str = Field(pattern=r"^([0-9a-f]{40}|none)$")
    git_dirty: bool
    cwd: str


class ReadEvent(TraceEvent):
    """A vault file whose content the model saw (Read tool, or a shell reader parsed from Bash)."""

    event: Literal["read"] = "read"
    path: VaultPath
    page_id: Optional[str] = None
    dirty: bool
    tool: Literal["Read", "Bash"]
    partial: bool = False
    command: Optional[str] = None
    agent_id: Optional[str] = None


class SearchEvent(TraceEvent):
    """A search that touched the vault; recorded, never counted as a read."""

    event: Literal["search"] = "search"
    tool: Literal["Grep", "Glob", "Bash"]
    pattern: str
    scope: Optional[VaultPath] = None
    hits: tuple[VaultPath, ...] = ()
    agent_id: Optional[str] = None


class EndEvent(TraceEvent):
    """The query's turn ended."""

    event: Literal["end"] = "end"
    cited: tuple[VaultPath, ...]
    cited_unread: tuple[VaultPath, ...]
    synthesis: Optional[VaultPath] = None
    status: Literal["completed", "interrupted", "error"]
    warned: bool = False                # the model was told about cited_unread once and continued (§4)


AnyEvent = Annotated[Union[StartEvent, ReadEvent, SearchEvent, EndEvent], Field(discriminator="event")]
EVENT_ADAPTER: TypeAdapter[AnyEvent] = TypeAdapter(AnyEvent)


class Trace(_Frozen):
    """One query put back together from its events in one vault."""

    query_id: str
    start: Optional[StartEvent]
    reads: tuple[ReadEvent, ...]
    searches: tuple[SearchEvent, ...]
    end: Optional[EndEvent]

    @property
    def read_paths(self) -> frozenset[str]:
        """Vault-relative paths read in this query."""
        return frozenset(read.path for read in self.reads)

    @property
    def session_id(self) -> Optional[str]:
        """The harness session this query ran in, if its start was recorded."""
        return None if self.start is None else self.start.session.session_id


def trace_json_schema() -> dict:
    """JSON Schema of one ``queries.jsonl`` line, for the current schema version."""
    return {"version": SCHEMA_VERSION, "line": EVENT_ADAPTER.json_schema()}
