"""What each hook event does to the trace: open on a /wiki-query prompt, record reads, close on stop."""
from __future__ import annotations

import datetime as dt
import re
import traceback
from pathlib import Path
from typing import Callable, Optional

from pydantic import ValidationError

from llm_wiki_toolbox.fsops import write_text_atomic
from llm_wiki_toolbox.trace.adapters import HookInput
from llm_wiki_toolbox.trace.bash_paths import parse_command
from llm_wiki_toolbox.trace.citations import cited_paths
from llm_wiki_toolbox.trace.locate import file_dirty, git_head, page_id_of, vault_dirty, vault_root_of
from llm_wiki_toolbox.trace.models import EndEvent, ReadEvent, SearchEvent, SessionRef, StartEvent, new_ulid
from llm_wiki_toolbox.trace.store import (
    Marker,
    VaultStart,
    append_event,
    assemble,
    drop_marker,
    load_events,
    load_marker,
    save_marker,
    session_hits,
    session_reads,
    state_dir,
)

SYNTHESES = "syntheses"
MAX_LISTED = 5  # longer gap lists are summarised in the warning


def now() -> dt.datetime:
    """Local, timezone-aware now."""
    return dt.datetime.now().astimezone()


def log_error(context: str) -> None:
    """Append the current exception with ``context`` to the hook error log."""
    path = state_dir() / "trace-errors.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(f"--- {now().isoformat()} {context}\n{traceback.format_exc()}\n")


def handle(hook: HookInput) -> Optional[str]:
    """Apply one hook event; returns feedback for the model (Claude Code stop only), else ``None``."""
    match hook.kind:
        case "prompt":
            on_prompt(hook)
        case "tool":
            on_tool(hook)
        case "stop":
            return on_stop(hook)
    return None


# --------------------------------------------------------------------------------------------


def on_prompt(hook: HookInput) -> None:
    """Close a stale open query as interrupted; open a new one when the prompt is a /wiki-query."""
    marker = load_marker(hook.session_id)
    if marker is not None and hook.turn_id is not None and marker.session.turn_id == hook.turn_id:
        return  # the same prompt seen by a second prompt hook (UserPromptExpansion + UserPromptSubmit)
    if marker is not None:
        close(marker, status="interrupted", answer=None)
    if hook.query is None:
        return
    save_marker(Marker(
        query_id=new_ulid(),
        prompt=hook.query,
        session=SessionRef(harness=hook.harness, session_id=hook.session_id, turn_id=hook.turn_id,
                           transcript_path=hook.transcript_path),
        cwd=str(hook.cwd),
        started_at=now(),
    ))


def on_tool(hook: HookInput) -> None:
    """Record reads and searches of vault files while a query is open."""
    marker = load_marker(hook.session_id)
    if marker is None:
        return
    match hook.tool:
        case "Read":
            _record_read(marker, hook)
        case "Grep" | "Glob":
            _record_search_tool(marker, hook)
        case "Bash":
            _record_bash(marker, hook)


def on_stop(hook: HookInput) -> Optional[str]:
    """Close the open query; on Claude Code, warn the model once about citations it never read."""
    marker = load_marker(hook.session_id)
    if marker is None:
        return None
    if hook.last_message is None:
        close(marker, status="error", answer=None)
        return None
    if hook.harness == "claude-code" and not hook.stop_hook_active and not marker.warned:
        sourceless = sorted({path for vault in marker.vaults for path in _sourceless(marker, Path(vault), hook.last_message)})
        if sourceless:
            cited_before = {vault: cited_paths(hook.last_message, Path(vault)) for vault in marker.vaults}
            save_marker(marker.model_copy(update={"warned": True, "cited_before": cited_before}))
            return warning(sourceless)
    close(marker, status="completed", answer=hook.last_message)
    return None


def close(marker: Marker, status: str, answer: Optional[str]) -> None:
    """Write the end event to every vault the query touched and delete the marker."""
    for vault_key, started in marker.vaults.items():
        vault = Path(vault_key)
        cited = _cited(marker, vault, answer)
        unread = _gaps(marker, vault, answer)
        new = sorted(set(_syntheses(vault)) - set(started.syntheses))
        synthesis = new[0] if new else None
        _emit(vault, lambda: EndEvent(query_id=marker.query_id, at=now(), cited=cited, cited_unread=unread,
                                      synthesis=synthesis, status=status, warned=marker.warned))
        if synthesis is not None:
            _tag_log(vault, synthesis, marker.query_id)
    drop_marker(marker.session.session_id)


# --------------------------------------------------------------------------------------------


def warning(sourceless: list[str]) -> str:
    """Feedback for citations with no source; short, and never asks for whole files to be re-read."""
    count = len(sourceless)
    head = f"wiki-query trace: {count} citation{'s' if count > 1 else ''} never read and never seen in search output"
    if count <= MAX_LISTED:
        return (f"{head}: {', '.join(sourceless)}. Verify the claims resting on them with a targeted grep or a partial "
                "Read (offset/limit), not whole files, or mark those citations as unverified.")
    return (f"{head} (e.g. {', '.join(sourceless[:3])}). Don't read them: mark every citation you neither read "
            "nor saw in search output as unverified.")


def _cited(marker: Marker, vault: Path, answer: Optional[str]) -> tuple[str, ...]:
    """Paths cited in this query: the warned answer's (if any) followed by ``answer``'s, without repeats."""
    current = cited_paths(answer, vault) if answer is not None else ()
    return tuple(dict.fromkeys((*marker.cited_before.get(str(vault), ()), *current)))


def _gaps(marker: Marker, vault: Path, answer: Optional[str]) -> tuple[str, ...]:
    """Cited minus read in this session: what the trace records as ``cited_unread``."""
    traces = assemble(load_events(vault))
    read = session_reads(traces, marker.session.session_id, marker.query_id)
    return tuple(path for path in _cited(marker, vault, answer) if path not in read)


def _sourceless(marker: Marker, vault: Path, answer: str) -> tuple[str, ...]:
    """Cited, never read and never named in search output in this session: what the warning is about."""
    traces = assemble(load_events(vault))
    hits = session_hits(traces, marker.session.session_id, marker.query_id)
    return tuple(path for path in _gaps(marker, vault, answer) if path not in hits)


def _emit(vault: Path, build: Callable[[], StartEvent | ReadEvent | SearchEvent | EndEvent]) -> None:
    """Build and append one event; a validation failure drops the event and is logged."""
    try:
        event = build()
    except ValidationError:
        log_error(f"invalid event dropped for {vault}")
        return
    append_event(vault, event)


def _started(marker: Marker, vault: Path) -> Marker:
    """Write the query's start event to ``vault`` on its first event there."""
    if str(vault) in marker.vaults:
        return marker
    _emit(vault, lambda: StartEvent(query_id=marker.query_id, at=marker.started_at, prompt=marker.prompt,
                                    session=marker.session, git_head=git_head(vault), git_dirty=vault_dirty(vault),
                                    cwd=marker.cwd))
    updated = marker.model_copy(update={"vaults": {**marker.vaults, str(vault): VaultStart(syntheses=_syntheses(vault))}})
    save_marker(updated)
    return updated


def _syntheses(vault: Path) -> tuple[str, ...]:
    folder = vault / SYNTHESES
    return tuple(sorted(p.relative_to(vault).as_posix() for p in folder.glob("*.md"))) if folder.is_dir() else ()


def _read_event(marker: Marker, path: Path, tool: str, partial: bool, hook: HookInput,
                command: Optional[str] = None) -> Marker:
    vault = vault_root_of(path)
    if vault is None or not path.is_file():
        return marker
    marker = _started(marker, vault)
    relative = path.resolve().relative_to(vault).as_posix()
    _emit(vault, lambda: ReadEvent(query_id=marker.query_id, at=now(), path=relative, page_id=page_id_of(path),
                                   dirty=file_dirty(vault, relative), tool=tool, partial=partial, command=command,
                                   agent_id=hook.agent_id))
    return marker


def _record_read(marker: Marker, hook: HookInput) -> None:
    raw = hook.tool_input.get("file_path")
    if not isinstance(raw, str):
        return
    path = Path(raw) if Path(raw).is_absolute() else hook.cwd / raw
    partial = hook.tool_input.get("offset") is not None or hook.tool_input.get("limit") is not None
    _read_event(marker, path, "Read", partial, hook)


def _relative_hits(vault: Path, paths: list[Path]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(
        p.resolve().relative_to(vault).as_posix() for p in paths if p.is_file() and vault_root_of(p) == vault
    ))


def _record_search_tool(marker: Marker, hook: HookInput) -> None:
    raw_scope = hook.tool_input.get("path")
    scope = Path(raw_scope) if isinstance(raw_scope, str) and Path(raw_scope).is_absolute() else hook.cwd / (raw_scope or "")
    vault = vault_root_of(scope) if scope.exists() else None
    if vault is None:
        return
    marker = _started(marker, vault)
    lines = [line.split(":", 1)[0] for line in hook.tool_text.splitlines()]
    candidates = [Path(f) if Path(f).is_absolute() else hook.cwd / f for f in (*hook.tool_files, *lines) if f]
    hits = _relative_hits(vault, candidates)
    scope_relative = scope.resolve().relative_to(vault).as_posix()
    _emit(vault, lambda: SearchEvent(query_id=marker.query_id, at=now(), tool=hook.tool,
                                     pattern=str(hook.tool_input.get("pattern", "")),
                                     scope=None if scope_relative == "." else scope_relative, hits=hits,
                                     agent_id=hook.agent_id))


def _record_bash(marker: Marker, hook: HookInput) -> None:
    command = hook.tool_input.get("command")
    if not isinstance(command, str):
        return
    parsed = parse_command(command, hook.cwd, hook.tool_text)
    for read in parsed.reads:
        marker = _read_event(marker, read.path, "Bash", read.partial, hook, command=command)
    by_vault: dict[Path, tuple[str, list[Path]]] = {}  # one search event per vault per command
    for search in parsed.searches:
        vault = vault_root_of(search.scope) if search.scope is not None else None
        if vault is None:
            continue
        scope_relative, hits = by_vault.setdefault(vault, (search.scope.resolve().relative_to(vault).as_posix(), []))
        hits.extend(search.hits)
    for vault, (scope_relative, hits) in by_vault.items():
        marker = _started(marker, vault)
        _emit(vault, lambda: SearchEvent(query_id=marker.query_id, at=now(), tool="Bash", pattern=command,
                                         scope=None if scope_relative == "." else scope_relative,
                                         hits=_relative_hits(vault, hits), agent_id=hook.agent_id))


def _tag_log(vault: Path, synthesis: str, query_id: str) -> None:
    """Add ``- query: <id>`` under the ``log.md`` entry that filed ``synthesis``, if it isn't there yet."""
    log = vault / "log.md"
    if not log.is_file():
        return
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    anchor = next((i for i in range(len(lines) - 1, -1, -1)
                   if re.fullmatch(rf"- synthesis: {re.escape(synthesis)}\s*", lines[i])), None)
    if anchor is None:
        return
    entry_end = next((i for i in range(anchor + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    if any(line.startswith("- query:") for line in lines[anchor:entry_end]):
        return
    lines.insert(anchor + 1, f"- query: {query_id}\n")
    write_text_atomic(log, "".join(lines))
