"""Per-user folders and file locking that work on Windows, macOS and Linux.

| Folder | Windows | macOS / Linux | Override |
|---|---|---|---|
| config | ``%APPDATA%\\llm-wiki`` | ``$XDG_CONFIG_HOME/llm-wiki`` or ``~/.config/llm-wiki`` | ``$LLM_WIKI_CONFIG_DIR`` |
| state  | ``%LOCALAPPDATA%\\llm-wiki`` | ``$XDG_STATE_HOME/llm-wiki`` or ``~/.local/state/llm-wiki`` | ``$LLM_WIKI_STATE_DIR`` |
"""
from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path
from typing import IO, Iterator

APP = "llm-wiki"
CONFIG_ENV = "LLM_WIKI_CONFIG_DIR"
STATE_ENV = "LLM_WIKI_STATE_DIR"
IS_WINDOWS = sys.platform == "win32"


def _base(windows_var: str, xdg_var: str, posix_default: str) -> Path:
    if IS_WINDOWS:
        value = os.environ.get(windows_var)
        return Path(value) if value else Path.home() / "AppData" / ("Local" if windows_var == "LOCALAPPDATA" else "Roaming")
    value = os.environ.get(xdg_var)
    return Path(value) if value else Path.home() / posix_default


def config_dir() -> Path:
    """Per-user config folder (holds ``config.toml``: the vault registry and defaults)."""
    override = os.environ.get(CONFIG_ENV)
    return Path(override) if override else _base("APPDATA", "XDG_CONFIG_HOME", ".config") / APP


def state_dir() -> Path:
    """Per-user state folder (trace markers, hook error log)."""
    override = os.environ.get(STATE_ENV)
    return Path(override) if override else _base("LOCALAPPDATA", "XDG_STATE_HOME", ".local/state") / APP


@contextlib.contextmanager
def locked(handle: IO[str]) -> Iterator[None]:
    """Hold an exclusive lock on an open file for the duration of the block."""
    if IS_WINDOWS:
        import msvcrt

        handle.seek(0, os.SEEK_END)
        position = handle.tell()
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)  # blocks (retries for ~10 s)
        try:
            yield
        finally:
            handle.flush()
            handle.seek(position)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
