"""Per-session marker files, appends to ``queries.jsonl`` under a lock, assembling and checking traces."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Iterator, Optional

from pydantic import ValidationError

from llm_wiki_toolbox.fsops import write_text_atomic
from llm_wiki_toolbox.trace.locate import TRACE_FILE
from llm_wiki_toolbox.trace.models import (
    EVENT_ADAPTER,
    AnyEvent,
    AwareDatetime,
    EndEvent,
    ReadEvent,
    SearchEvent,
    SessionRef,
    StartEvent,
    Trace,
    _Frozen,
)

from llm_wiki_toolbox.userdirs import STATE_ENV, locked, state_dir  # noqa: F401  (re-exported)


# --------------------------------------------------------------------------------------------
# Markers: one per session with an open /wiki-query
# --------------------------------------------------------------------------------------------


class VaultStart(_Frozen):
    """What the marker remembers about a vault the query has touched."""

    syntheses: tuple[str, ...]


class Marker(_Frozen):
    """An open query. The start event is written to a vault on the query's first event there.

    Attributes:
        query_id: ULID of the open query.
        prompt: The question, without the ``/wiki-query`` prefix.
        session: Pointer to the harness session and turn.
        cwd: Project the query was run from.
        started_at: When the prompt was submitted.
        vaults: Vault roots that already have this query's start event.
        warned: The cited-but-not-read warning was already sent once.
        cited_before: Per vault, the paths cited by the answer that got the warning; the answer after the
            warning only holds the follow-up, so both are combined when the query closes.
    """

    query_id: str
    prompt: str
    session: SessionRef
    cwd: str
    started_at: AwareDatetime
    vaults: dict[str, VaultStart] = {}
    warned: bool = False
    cited_before: dict[str, tuple[str, ...]] = {}


def _marker_path(session_id: str) -> Path:
    return state_dir() / "trace" / f"{re.sub(r'[^A-Za-z0-9._-]', '_', session_id)}.json"


def load_marker(session_id: str) -> Optional[Marker]:
    """The open query of ``session_id``, if any."""
    path = _marker_path(session_id)
    return Marker.model_validate_json(path.read_text(encoding="utf-8")) if path.is_file() else None


def save_marker(marker: Marker) -> None:
    """Write the marker atomically."""
    path = _marker_path(marker.session.session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, marker.model_dump_json())


def drop_marker(session_id: str) -> None:
    """Close the session's open query (no-op when there is none)."""
    _marker_path(session_id).unlink(missing_ok=True)


# --------------------------------------------------------------------------------------------
# queries.jsonl
# --------------------------------------------------------------------------------------------


def append_event(vault: Path, event: StartEvent | ReadEvent | SearchEvent | EndEvent) -> None:
    """Append one validated event to ``<vault>/queries.jsonl`` under an exclusive lock."""
    line = event.model_dump_json() + "\n"
    with (vault / TRACE_FILE).open("a", encoding="utf-8", newline="\n") as handle, locked(handle):
        handle.write(line)
        handle.flush()


def iter_lines(vault: Path, file: Optional[Path] = None) -> Iterator[tuple[int, str]]:
    """Yield ``(line number, text)`` for every non-empty line of the vault's trace file (or ``file``)."""
    path = file if file is not None else vault / TRACE_FILE
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as handle:
        for number, text in enumerate(handle, start=1):
            if text.strip():
                yield number, text


def parse_line(text: str) -> AnyEvent:
    """Validate one line against the event models of its schema version; raises ``ValueError``."""
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError(f"expected a JSON object, got {type(payload).__name__}")
    match payload.get("v"):
        case 1:
            return EVENT_ADAPTER.validate_python(payload)
        case other:
            raise ValueError(f"unknown schema version v={other!r}; this toolbox reads v=1")


def load_events(vault: Path) -> list[AnyEvent]:
    """Every valid event of the vault, in file order; invalid lines are skipped (``validate`` reports them)."""
    events = []
    for _, text in iter_lines(vault):
        try:
            events.append(parse_line(text))
        except (ValueError, ValidationError):
            continue
    return events


def assemble(events: list[AnyEvent]) -> dict[str, Trace]:
    """Group events by query, keeping the first start and end of each, in order of first appearance."""
    grouped: dict[str, list[AnyEvent]] = defaultdict(list)
    for event in events:
        grouped[event.query_id].append(event)
    return {
        query_id: Trace(
            query_id=query_id,
            start=next((e for e in group if isinstance(e, StartEvent)), None),
            reads=tuple(e for e in group if isinstance(e, ReadEvent)),
            searches=tuple(e for e in group if isinstance(e, SearchEvent)),
            end=next((e for e in group if isinstance(e, EndEvent)), None),
        )
        for query_id, group in grouped.items()
    }


def _session_traces(traces: dict[str, Trace], session_id: str, upto: str) -> list[Trace]:
    """Query ``upto`` and every earlier traced query of the same session."""
    ordered = list(traces)
    earlier = ordered[: ordered.index(upto) + 1] if upto in traces else ordered
    return [traces[query_id] for query_id in earlier if traces[query_id].session_id == session_id]


def session_reads(traces: dict[str, Trace], session_id: str, upto: str) -> frozenset[str]:
    """Paths read in query ``upto`` and in every earlier traced query of the same session."""
    return frozenset(path for trace in _session_traces(traces, session_id, upto) for path in trace.read_paths)


def session_hits(traces: dict[str, Trace], session_id: str, upto: str) -> frozenset[str]:
    """Paths named in search output in query ``upto`` and in every earlier traced query of the same session."""
    return frozenset(
        hit for trace in _session_traces(traces, session_id, upto) for search in trace.searches for hit in search.hits
    )


# --------------------------------------------------------------------------------------------
# Validation (plan §3.2)
# --------------------------------------------------------------------------------------------


def validate_vault(vault: Path, file: Optional[Path] = None) -> list[str]:
    """Check every line and the rules across events; returns problems as ``line N: …`` strings.

    Args:
        vault: The vault root.
        file: Check this file instead of ``<vault>/queries.jsonl`` (the pre-commit hook passes the staged blob).
    """
    problems: list[str] = []
    events: list[tuple[int, AnyEvent]] = []
    for number, text in iter_lines(vault, file):
        try:
            events.append((number, parse_line(text)))
        except json.JSONDecodeError as error:
            problems.append(f"line {number}: not JSON ({error.msg})")
        except ValidationError as error:
            details = "; ".join(f"{'.'.join(map(str, e['loc'])) or '<line>'}: {e['msg']}" for e in error.errors())
            problems.append(f"line {number}: {details}")
        except ValueError as error:
            problems.append(f"line {number}: {error}")
    seen_start: set[str] = set()
    seen_end: set[str] = set()
    seen_any: set[str] = set()
    started_at: dict[str, dt.datetime] = {}
    for number, event in events:
        query = event.query_id
        match event:
            case StartEvent() if query in seen_start or query in seen_any:
                problems.append(f"line {number}: query {query}: start is not the first event of the query")
                seen_start.add(query)
            case StartEvent():
                seen_start.add(query)
            case _ if query not in seen_start:
                problems.append(f"line {number}: query {query}: {event.event} before any start")
        if isinstance(event, EndEvent) and query in seen_end:
            problems.append(f"line {number}: query {query}: second end")
        elif query in seen_end:
            problems.append(f"line {number}: query {query}: {event.event} after the end")
        if isinstance(event, EndEvent):
            seen_end.add(query)
        if isinstance(event, StartEvent):
            started_at.setdefault(query, event.at)
        elif query in started_at and event.at < started_at[query]:
            # Hooks of parallel tool calls write concurrently, so events of one query may be slightly out of
            # order among themselves; none may predate the query's start.
            problems.append(f"line {number}: query {query}: at {event.at.isoformat()} is earlier than the query's start")
        seen_any.add(query)
    traces = assemble([event for _, event in events])
    for number, event in events:
        if not isinstance(event, EndEvent) or traces[event.query_id].start is None:
            continue
        read = session_reads(traces, traces[event.query_id].session_id, event.query_id)
        expected = tuple(path for path in event.cited if path not in read)
        if event.status == "completed" and tuple(event.cited_unread) != expected:
            problems.append(f"line {number}: query {event.query_id}: cited_unread {list(event.cited_unread)} != cited − read {list(expected)}")
    return problems
