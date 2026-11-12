"""``llm-wiki hooks install|status|uninstall claude|cursor|git``.

- **claude** — the four trace hooks in ``~/.claude/settings.json`` (UserPromptExpansion,
  UserPromptSubmit, PostToolUse on Read|Grep|Glob|Bash, Stop).
- **cursor** — the three trace hooks in ``~/.cursor/hooks.json`` (beforeSubmitPrompt,
  postToolUse, stop). Cursor's hook payloads are less documented; this adapter is provisional.
- **git** — a one-line ``pre-commit`` (``exec llm-wiki check --staged``) in the repo's hooks folder
  (``core.hooksPath`` if set, else ``.githooks``, which is then set as ``core.hooksPath``).

Only entries this tool owns are touched — recognised by their ``llm-wiki trace hook <harness>``
command, or the ``llm-wiki managed hook`` line in a git hook. Every other hook stays as it is. A
changed settings file is first copied to the trash in the per-user config folder.
"""
from __future__ import annotations

import argparse
import copy
import json
import stat
import subprocess
from pathlib import Path
from typing import Any, Literal, Optional

from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_FINDINGS, EXIT_OK, emit, warn
from llm_wiki_toolbox.fsops import read_text, trash, write_text_atomic
from llm_wiki_toolbox.skills.installer import user_home
from llm_wiki_toolbox.userdirs import config_dir
from llm_wiki_toolbox.vault import VaultError, resolve_root

Target = Literal["claude", "cursor", "git"]
TARGETS: tuple[Target, ...] = ("claude", "cursor", "git")
CLAUDE_EVENTS = (("UserPromptExpansion", None), ("UserPromptSubmit", None), ("PostToolUse", "Read|Grep|Glob|Bash"), ("Stop", None))
CURSOR_EVENTS = ("beforeSubmitPrompt", "postToolUse", "stop")
HOOK_TIMEOUT = 10
GIT_MARKER = "# llm-wiki managed hook"
GIT_HOOK = f"#!/bin/sh\n{GIT_MARKER}: checks staged vault files; see `llm-wiki check --help`.\nexec llm-wiki check --staged\n"
DEFAULT_HOOKS_DIR = ".githooks"


class HookError(RuntimeError):
    """A hook cannot be installed (no git repo, unreadable settings file)."""


# --------------------------------------------------------------------------------------------
# agent settings files
# --------------------------------------------------------------------------------------------


def settings_path(target: Target) -> Path:
    return user_home() / (".claude/settings.json" if target == "claude" else ".cursor/hooks.json")


def _ours(command: Any, harness: str) -> bool:
    return isinstance(command, str) and f"llm-wiki trace hook {harness}" in command


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(read_text(path) or "{}")
    except json.JSONDecodeError as error:
        raise HookError(f"{path} is not valid JSON ({error}); fix it by hand first") from error
    if not isinstance(data, dict):
        raise HookError(f"{path} must hold a JSON object")
    return data


def _without_ours_claude(data: dict[str, Any]) -> dict[str, Any]:
    data = copy.deepcopy(data)
    hooks = data.get("hooks", {})
    for event in list(hooks):
        groups = []
        for group in hooks[event] if isinstance(hooks[event], list) else []:
            kept = [hook for hook in group.get("hooks", []) if not _ours(hook.get("command"), "claude")]
            if kept:
                groups.append({**group, "hooks": kept})
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    return data


def _with_ours_claude(data: dict[str, Any]) -> dict[str, Any]:
    data = _without_ours_claude(data)
    hooks = data.setdefault("hooks", {})
    for event, matcher in CLAUDE_EVENTS:
        group: dict[str, Any] = {"hooks": [{"type": "command", "command": f"llm-wiki trace hook claude {event}", "timeout": HOOK_TIMEOUT}]}
        if matcher:
            group = {"matcher": matcher, **group}
        hooks.setdefault(event, []).append(group)
    return data


def _without_ours_cursor(data: dict[str, Any]) -> dict[str, Any]:
    data = copy.deepcopy(data)
    hooks = data.get("hooks", {})
    for event in list(hooks):
        kept = [entry for entry in hooks[event] if not _ours(entry.get("command"), "cursor")]
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    return data


def _with_ours_cursor(data: dict[str, Any]) -> dict[str, Any]:
    data = _without_ours_cursor(data)
    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    for event in CURSOR_EVENTS:
        hooks.setdefault(event, []).append({"command": f"llm-wiki trace hook cursor {event}"})
    return data


def agent_status(target: Target) -> dict[str, Any]:
    """Which of the trace hook events are installed for ``target``."""
    data = _load_json(settings_path(target))
    if target == "claude":
        wanted = _with_ours_claude(data)
        missing = [event for event, _ in CLAUDE_EVENTS
                   if wanted["hooks"][event][-1] not in data.get("hooks", {}).get(event, [])]
        events = [event for event, _ in CLAUDE_EVENTS]
    else:
        missing = [event for event in CURSOR_EVENTS
                   if {"command": f"llm-wiki trace hook cursor {event}"} not in data.get("hooks", {}).get(event, [])]
        events = list(CURSOR_EVENTS)
    state = "installed" if not missing else "missing" if len(missing) == len(events) else "partial"
    return {"target": target, "path": str(settings_path(target)), "status": state, "missing_events": missing}


def change_agent(target: Target, install: bool, dry_run: bool = False) -> dict[str, Any]:
    """Install (or remove) the trace hooks for ``target``; idempotent."""
    path = settings_path(target)
    data = _load_json(path)
    if install:
        new = _with_ours_claude(data) if target == "claude" else _with_ours_cursor(data)
    else:
        new = _without_ours_claude(data) if target == "claude" else _without_ours_cursor(data)
    if new == data:
        return {"target": target, "path": str(path), "action": "unchanged"}
    result: dict[str, Any] = {"target": target, "path": str(path), "action": "installed" if install else "removed"}
    if not dry_run:
        if path.is_file():
            result["backup"] = str(trash(config_dir(), path, copy=True))
        write_text_atomic(path, json.dumps(new, indent=2, ensure_ascii=False) + "\n")
    return result


# --------------------------------------------------------------------------------------------
# git
# --------------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=20)
    except FileNotFoundError as error:
        raise HookError("git is not installed") from error


def repo_top(root: Path) -> Path:
    out = _git(root, "rev-parse", "--show-toplevel")
    if out.returncode != 0:
        raise HookError(f"{root} is not inside a git repository")
    return Path(out.stdout.strip())


def _hooks_path(top: Path) -> Optional[str]:
    out = _git(top, "config", "--local", "--get", "core.hooksPath")
    return out.stdout.strip() or None if out.returncode == 0 else None


def _native_hooks(top: Path) -> list[str]:
    folder = Path(_git(top, "rev-parse", "--git-path", "hooks").stdout.strip() or ".git/hooks")
    folder = folder if folder.is_absolute() else top / folder
    return sorted(p.name for p in folder.iterdir() if p.is_file() and not p.name.endswith(".sample")) if folder.is_dir() else []


def git_status(root: Path) -> dict[str, Any]:
    top = repo_top(root)
    hooks_dir = _hooks_path(top)
    hook = top / (hooks_dir or DEFAULT_HOOKS_DIR) / "pre-commit"
    text = read_text(hook) if hook.is_file() else ""
    state = ("installed" if GIT_MARKER in text and hooks_dir else "not-enabled" if GIT_MARKER in text
             else "foreign" if text else "missing")
    return {"target": "git", "path": str(hook), "status": state, "core.hooksPath": hooks_dir}


def change_git(root: Path, install: bool, force: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Write (or remove) the managed pre-commit hook and point ``core.hooksPath`` at its folder."""
    top = repo_top(root)
    hooks_dir = _hooks_path(top)
    hook = top / (hooks_dir or DEFAULT_HOOKS_DIR) / "pre-commit"
    text = read_text(hook) if hook.is_file() else ""
    result: dict[str, Any] = {"target": "git", "path": str(hook)}
    if not install:
        if GIT_MARKER not in text:
            return {**result, "action": "unchanged"}
        if not dry_run:
            trash(top, hook)
        return {**result, "action": "removed"}
    if text and GIT_MARKER not in text and not force:
        return {**result, "action": "skipped_foreign",
                "note": "a pre-commit hook not written by llm-wiki is there; --force replaces it (the old one goes to the trash)"}
    native = _native_hooks(top) if hooks_dir is None else []
    if native and not force:
        return {**result, "action": "skipped_native_hooks",
                "note": f"setting core.hooksPath would disable the hooks in .git/hooks ({', '.join(native)}); --force does it anyway"}
    changed = text != GIT_HOOK or hooks_dir is None
    if not changed:
        return {**result, "action": "unchanged"}
    if not dry_run:
        if text and GIT_MARKER not in text:
            trash(top, hook, copy=True)
        write_text_atomic(hook, GIT_HOOK)
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        if hooks_dir is None:
            _git(top, "config", "--local", "core.hooksPath", DEFAULT_HOOKS_DIR)
    return {**result, "action": "installed", "core.hooksPath": hooks_dir or DEFAULT_HOOKS_DIR}


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def _vault_root(args: argparse.Namespace) -> Path:
    try:
        return resolve_root(args.vault)
    except VaultError:
        return Path.cwd()


def _run(args: argparse.Namespace, install: bool) -> int:
    results = []
    try:
        for target in args.targets or TARGETS:
            if target == "git":
                results.append(change_git(_vault_root(args), install, getattr(args, "force", False), args.dry_run))
            else:
                results.append(change_agent(target, install, args.dry_run))
    except HookError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    if args.json:
        emit({"dry_run": args.dry_run, "results": results})
    else:
        for row in results:
            print(f"{row['target']:7} {row['action']:22} {row['path']}" + (f"\n        {row['note']}" if row.get("note") else ""))
    return EXIT_FINDINGS if any(row["action"].startswith("skipped") for row in results) else EXIT_OK


def _status(args: argparse.Namespace) -> int:
    rows = []
    for target in args.targets or TARGETS:
        try:
            rows.append(git_status(_vault_root(args)) if target == "git" else agent_status(target))
        except HookError as error:
            rows.append({"target": target, "status": "unavailable", "note": str(error)})
    if args.json:
        emit({"hooks": rows})
    else:
        for row in rows:
            print(f"{row['target']:7} {row['status']:12} {row.get('path') or row.get('note', '')}")
    return EXIT_OK if all(row["status"] == "installed" for row in rows) else EXIT_FINDINGS


def register(groups: argparse._SubParsersAction) -> None:
    hooks = groups.add_parser("hooks", help="agent trace hooks and the git pre-commit hook", description=__doc__,
                              formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = hooks.add_subparsers(dest="command", required=True)
    for name, help_text in (("install", "install hooks (default: claude, cursor and git)"),
                            ("status", "installed / partial / missing per target"),
                            ("uninstall", "remove only the hooks llm-wiki installed")):
        parser = commands.add_parser(name, help=help_text)
        parser.add_argument("targets", nargs="*", choices=TARGETS, metavar="TARGET", help="claude, cursor, git")
        parser.add_argument("--vault", type=Path, help="for git: a vault inside the repo (default: cwd)")
        parser.add_argument("--json", action="store_true")
        if name != "status":
            parser.add_argument("--dry-run", action="store_true")
        if name == "install":
            parser.add_argument("--force", action="store_true", help="git: replace a foreign pre-commit / override .git/hooks")
        parser.set_defaults(handler={"install": lambda a: _run(a, True), "uninstall": lambda a: _run(a, False), "status": _status}[name])
