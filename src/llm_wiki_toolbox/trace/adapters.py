"""Harness payload → a normalised ``HookInput`` (one adapter per harness).

Claude Code field names follow the Claude Code hooks reference. The Cursor adapter is provisional:
its field names come from payloads an older hook saved and must be checked against fresh captures
(set ``LLM_WIKI_TRACE_CAPTURE=<dir>`` to save raw payloads) before it is relied on.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict

COMMAND = "wiki-query"
Harness = Literal["claude-code", "cursor"]


class HookInput(BaseModel):
    """What the recorder needs from any harness event.

    Attributes:
        harness: Which harness fired the hook.
        kind: ``prompt`` (a prompt was submitted), ``tool`` (a tool finished), ``stop`` (the turn ended).
        session_id: Harness session (Claude ``session_id`` / Cursor ``conversation_id``).
        turn_id: The prompt being processed (Claude ``prompt_id`` / Cursor ``generation_id``).
        transcript_path: Where the harness keeps the conversation.
        cwd: Working directory of the session.
        query: The question when the prompt is a ``/wiki-query`` (prefix stripped), else ``None``.
        tool: The normalised tool name (``Read``, ``Grep``, ``Glob``, ``Bash``) or another name.
        tool_input: The tool's arguments.
        tool_text: Text output of the tool (Bash stdout, Grep content); parsed in memory only.
        tool_files: File names the tool returned (Grep / Glob ``filenames``).
        agent_id: Set when a subagent made the call.
        last_message: The final assistant message (stop only).
        stop_hook_active: Claude Code is already continuing because of a stop hook.
    """

    model_config = ConfigDict(frozen=True)
    harness: Harness
    kind: Literal["prompt", "tool", "stop", "other"]
    session_id: str
    turn_id: Optional[str] = None
    transcript_path: Optional[str] = None
    cwd: Path
    query: Optional[str] = None
    tool: Optional[str] = None
    tool_input: dict[str, Any] = {}
    tool_text: str = ""
    tool_files: tuple[str, ...] = ()
    agent_id: Optional[str] = None
    last_message: Optional[str] = None
    stop_hook_active: bool = False


def query_from_prompt(prompt: str) -> Optional[str]:
    """The question when ``prompt`` invokes ``/wiki-query``, else ``None``."""
    text = prompt.strip()
    prefix = f"/{COMMAND}"
    if text == prefix:
        return ""
    return text[len(prefix):].strip() if text.startswith(prefix) and text[len(prefix)].isspace() else None


def from_claude(event: str, payload: Mapping[str, Any]) -> HookInput:
    """Adapt a Claude Code hook payload (``event`` is the hook event name)."""
    common = dict(
        harness="claude-code",
        session_id=str(payload["session_id"]),
        turn_id=payload.get("prompt_id"),
        transcript_path=payload.get("transcript_path"),
        cwd=Path(payload.get("cwd") or os.getcwd()),
        agent_id=payload.get("agent_id"),
    )
    match event:
        case "UserPromptExpansion":
            name = str(payload.get("command_name") or "").lstrip("/").split(":")[-1]
            query = str(payload.get("command_args") or "").strip() if name == COMMAND else None
            return HookInput(kind="prompt", query=query, **common)
        case "UserPromptSubmit":
            return HookInput(kind="prompt", query=query_from_prompt(str(payload.get("prompt") or "")), **common)
        case "PostToolUse":
            text, files = _tool_output(payload.get("tool_response"))
            return HookInput(
                kind="tool", tool=payload.get("tool_name"), tool_input=dict(payload.get("tool_input") or {}),
                tool_text=text, tool_files=files, **common,
            )
        case "Stop":
            return HookInput(
                kind="stop", last_message=payload.get("last_assistant_message"),
                stop_hook_active=bool(payload.get("stop_hook_active")), **common,
            )
        case _:
            return HookInput(kind="other", **common)


CURSOR_TOOLS = {"read_file": "Read", "Read": "Read", "run_terminal_cmd": "Bash", "Shell": "Bash", "Bash": "Bash",
                "grep_search": "Grep", "Grep": "Grep", "file_search": "Glob", "Glob": "Glob"}


def from_cursor(event: str, payload: Mapping[str, Any]) -> HookInput:
    """Adapt a Cursor hook payload (provisional; see the module docstring)."""
    roots = payload.get("workspace_roots") or []
    common = dict(
        harness="cursor",
        session_id=str(payload["conversation_id"]),
        turn_id=payload.get("generation_id"),
        transcript_path=payload.get("transcript_path"),
        cwd=Path(payload.get("cwd") or (roots[0] if roots else os.getcwd())),
    )
    match event:
        case "beforeSubmitPrompt":
            return HookInput(kind="prompt", query=query_from_prompt(str(payload.get("prompt") or "")), **common)
        case "postToolUse":
            tool_input = dict(payload.get("tool_input") or {})
            if "target_file" in tool_input and "file_path" not in tool_input:
                tool_input["file_path"] = tool_input["target_file"]
            text, files = _tool_output(payload.get("tool_output"))
            name = str(payload.get("tool_name") or "")
            return HookInput(kind="tool", tool=CURSOR_TOOLS.get(name, name), tool_input=tool_input,
                             tool_text=text, tool_files=files, **common)
        case "stop":
            path = common["transcript_path"]
            return HookInput(kind="stop", last_message=_last_assistant_text(Path(path)) if path else None, **common)
        case _:
            return HookInput(kind="other", **common)


def _tool_output(response: Any) -> tuple[str, tuple[str, ...]]:
    """Text and file names out of a tool response of unknown shape (dict, JSON string or text)."""
    if isinstance(response, str):
        try:
            response = json.loads(response)
        except json.JSONDecodeError:
            return response, ()
    if not isinstance(response, dict):
        return "", ()
    text = next((response[key] for key in ("stdout", "content", "output") if isinstance(response.get(key), str)), "")
    files = response.get("filenames")
    return text, tuple(str(f) for f in files) if isinstance(files, list) else ()


def _last_assistant_text(transcript: Path) -> Optional[str]:
    """The last assistant message in a JSONL transcript (``role``/``content`` or ``message`` wrappers)."""
    if not transcript.is_file():
        return None
    last: Optional[str] = None
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = entry.get("message", entry) if isinstance(entry, dict) else None
        if isinstance(message, dict) and message.get("role") == "assistant":
            content = message.get("content")
            if isinstance(content, str):
                last = content
            elif isinstance(content, list):
                last = "\n".join(part.get("text", "") for part in content if isinstance(part, dict)) or last
    return last
