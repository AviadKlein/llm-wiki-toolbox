"""``llm-wiki trace …``: the hook entry point plus ``show``, ``list``, ``schema`` and ``validate``.

Exit codes (except ``hook``, which always exits 0): 0 ok · 1 validation problems · 2 bad usage.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

from llm_wiki_toolbox import style
from llm_wiki_toolbox.trace import recorder
from llm_wiki_toolbox.trace.adapters import from_claude, from_cursor
from llm_wiki_toolbox.vault import expand_vault_arg
from llm_wiki_toolbox.trace.locate import TRACE_FILE, vault_root_of
from llm_wiki_toolbox.trace.models import Trace, trace_json_schema
from llm_wiki_toolbox.trace.store import assemble, load_events, validate_vault

CAPTURE_ENV = "LLM_WIKI_TRACE_CAPTURE"


def register(groups: argparse._SubParsersAction) -> None:
    """Add the ``trace`` command group to the top-level parser."""
    trace = groups.add_parser("trace", help="wiki-query traces: hook entry point, show, list, schema, validate")
    commands = trace.add_subparsers(dest="command", required=True)

    hook = commands.add_parser("hook", help="hook entry point (reads the payload on stdin; always exits 0)")
    hook.add_argument("harness", choices=("claude", "cursor"))
    hook.add_argument("event", help="hook event name, e.g. PostToolUse / postToolUse")
    hook.set_defaults(handler=_hook)

    def add(name: str, handler: Any, help_text: str) -> argparse.ArgumentParser:
        parser = commands.add_parser(name, help=help_text, description=help_text)
        parser.add_argument("--vault", type=Path, help="vault folder (default: found by walking up from cwd)")
        parser.set_defaults(handler=lambda args: _with_vault(args, handler))
        return parser

    show = add("show", _show, "Put one query's trace back together from its events.")
    show.add_argument("query_id")
    show.add_argument("--json", action="store_true", help="machine-readable output")
    listing = add("list", _list, "List traced queries, newest last.")
    listing.add_argument("--limit", type=int, default=20)
    validate = add("validate", _validate, f"Check every line of {TRACE_FILE} and the rules across events.")
    validate.add_argument("--file", type=Path, help=f"check this file instead of <vault>/{TRACE_FILE} (e.g. the staged blob)")
    schema = commands.add_parser("schema", help="Export the JSON Schema of one trace line.")
    schema.set_defaults(handler=lambda args: _print(json.dumps(trace_json_schema(), indent=2)))


def _print(text: str) -> int:
    print(text)
    return 0


# --------------------------------------------------------------------------------------------


def _hook(args: argparse.Namespace) -> int:
    """Never breaks the session: errors go to the error log, exit code is always 0."""
    feedback: Optional[str] = None
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        _capture(args.harness, args.event, raw)
        hook = from_claude(args.event, payload) if args.harness == "claude" else from_cursor(args.event, payload)
        feedback = recorder.handle(hook)
    except Exception:  # noqa: BLE001 — the hook must never fail the harness session
        recorder.log_error(f"trace hook {args.harness} {args.event}")
    if args.harness == "cursor":
        print("{}")
    elif feedback is not None:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": args.event, "additionalContext": feedback}}))
    return 0


def _capture(harness: str, event: str, raw: str) -> None:
    """Save the raw payload when ``$LLM_WIKI_TRACE_CAPTURE`` names a folder (for building fixtures)."""
    folder = os.environ.get(CAPTURE_ENV)
    if not folder:
        return
    target = Path(folder).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{harness}-{event}-{dt.datetime.now().strftime('%Y%m%dT%H%M%S%f')}.json").write_text(raw, encoding="utf-8")


def _with_vault(args: argparse.Namespace, handler: Any) -> int:
    root = vault_root_of(expand_vault_arg(args.vault) if args.vault is not None else Path.cwd())
    if root is None:
        print(style.prefixed(f"error: no vault (a folder with kinds.py and SCHEMA.md) at or above {args.vault or Path.cwd()}; pass --vault", sys.stderr),
              file=sys.stderr)
        return 2
    return handler(args, root)


def _validate(args: argparse.Namespace, vault: Path) -> int:
    problems = validate_vault(vault, args.file)
    for problem in problems:
        print(f"{vault.name}/{TRACE_FILE}: {problem}", file=sys.stderr)
    if not problems:
        print(style.prefixed(f"ok: {vault.name}/{TRACE_FILE}"))
    return 1 if problems else 0


def _list(args: argparse.Namespace, vault: Path) -> int:
    traces = list(assemble(load_events(vault)).values())[-args.limit:]
    for trace in traces:
        when = trace.start.at.strftime("%Y-%m-%d %H:%M") if trace.start else "?"
        status = trace.end.status if trace.end else "open"
        prompt = trace.start.prompt.replace("\n", " ")[:80] if trace.start else ""
        print(f"{trace.query_id}  {when}  {status:<11}  reads={len(trace.read_paths):<3} {prompt}")
    return 0


def _show(args: argparse.Namespace, vault: Path) -> int:
    trace = assemble(load_events(vault)).get(args.query_id)
    if trace is None:
        print(style.prefixed(f"error: no query {args.query_id!r} in {vault / TRACE_FILE}", sys.stderr), file=sys.stderr)
        return 2
    if args.json:
        return _print(trace.model_dump_json(indent=2))
    return _print(_render(trace))


def _render(trace: Trace) -> str:
    lines = [f"query {trace.query_id}"]
    if trace.start is not None:
        session = trace.start.session
        transcript = session.transcript_path
        state = "missing" if not transcript else ("ok" if Path(transcript).is_file() else "expired")
        dirty = " (dirty)" if trace.start.git_dirty else ""
        lines += [
            f"  asked    {trace.start.at.isoformat(timespec='seconds')}  {trace.start.prompt}",
            f"  vault    {trace.start.git_head}{dirty}",
            f"  session  {session.harness} {session.session_id}  transcript: {state}",
        ]
    for read in trace.reads:
        flags = ", ".join(f for f, on in (("partial", read.partial), ("dirty", read.dirty), (f"agent {read.agent_id}", bool(read.agent_id))) if on)
        lines.append(f"  read     {read.path}" + (f"  [{flags}]" if flags else "") + ("  via Bash" if read.tool == "Bash" else ""))
    for search in trace.searches:
        lines.append(f"  search   {search.tool} {search.pattern!r}" + (f" in {search.scope}" if search.scope else "") + f"  hits={len(search.hits)}")
    if trace.end is None:
        lines.append("  end      (open)")
    else:
        lines.append(f"  end      {trace.end.status}" + ("  (warned)" if trace.end.warned else ""))
        lines += [f"  cited    {path}" + ("  ← not read" if path in trace.end.cited_unread else "") for path in trace.end.cited]
        if trace.end.synthesis:
            lines.append(f"  filed    {trace.end.synthesis}")
    return "\n".join(lines)
