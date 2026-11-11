"""File-system operations that follow the toolbox's two design rules.

Non-destructive: nothing is deleted. A file that must go away is moved to
``<vault>/.llm-wiki/trash/<timestamp>/<vault-relative path>`` and can be restored from there.

Cross-platform (Windows, macOS, Linux): paths are handled with ``pathlib`` only; every path
written into a file is vault-relative POSIX (``as_posix``); text is UTF-8 with ``\\n`` line
endings; writes go through a temp file + ``os.replace`` (retried, since Windows refuses to
replace a file another process holds open); generated names avoid characters and names that
Windows forbids.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import tempfile
import time
from pathlib import Path, PurePosixPath
from typing import Callable, Optional, Sequence

TOOL_DIR = ".llm-wiki"
TRASH_DIR = f"{TOOL_DIR}/trash"
MAX_NAME_LENGTH = 120
_REPLACE_ATTEMPTS = 5
_REPLACE_DELAY_SECONDS = 0.2
_FORBIDDEN_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)


class FsError(OSError):
    """A file operation was refused because it would lose or overwrite content."""


def posix_relative(path: Path, start: Path) -> str:
    """``path`` relative to the folder ``start``, as a POSIX string (``../`` allowed).

    Both paths are resolved first. Raises ``FsError`` when they are on different Windows drives,
    where no relative path exists.
    """
    try:
        return PurePosixPath(Path(os.path.relpath(path.resolve(), start.resolve())).as_posix()).as_posix()
    except ValueError as error:  # different drives on Windows
        raise FsError(f"no relative path from {start} to {path}: {error}") from error


def safe_filename(name: str, max_length: int = MAX_NAME_LENGTH) -> str:
    """Turn ``name`` into a file name that is valid on Windows, macOS and Linux.

    Forbidden characters become ``_``; trailing dots and spaces are dropped; reserved device
    names (``CON``, ``NUL``…) get a ``_`` suffix; the stem is cut so the name fits ``max_length``.

    Raises:
        ValueError: when nothing usable is left (e.g. an empty or all-punctuation name).
    """
    cleaned = _FORBIDDEN_CHARACTERS.sub("_", name).strip().rstrip(". ")
    if not cleaned.strip("_"):
        raise ValueError(f"cannot build a file name from {name!r}")
    stem, dot, suffix = cleaned.rpartition(".") if "." in cleaned else (cleaned, "", "")
    if stem.upper() in _RESERVED_NAMES or cleaned.upper() in _RESERVED_NAMES:
        stem = f"{stem or cleaned}_"
        cleaned = f"{stem}{dot}{suffix}" if dot else stem
    if len(cleaned) > max_length:
        tail = f"{dot}{suffix}" if dot and len(suffix) <= 10 else ""
        cleaned = cleaned[: max_length - len(tail)].rstrip(". ") + tail
    return cleaned


def _replace(source: Path, target: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_DELAY_SECONDS)


def write_text_atomic(path: Path, text: str) -> None:
    """Write UTF-8 ``text`` with ``\\n`` line endings via a temp file in the same folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    _replace(Path(temp), path)


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write ``data`` via a temp file in the same folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(handle, "wb") as stream:
        stream.write(data)
    _replace(Path(temp), path)


def read_text(path: Path) -> str:
    """Read a UTF-8 text file (never the platform default encoding)."""
    return path.read_text(encoding="utf-8")


def trash_root(vault_root: Path) -> Path:
    """The vault's trash folder (created with a ``.gitignore`` so it never reaches git)."""
    root = vault_root / TRASH_DIR
    if not root.is_dir():
        root.mkdir(parents=True, exist_ok=True)
        (root / ".gitignore").write_text("*\n", encoding="utf-8", newline="\n")
    return root


def _stamp() -> str:
    return dt.datetime.now().strftime("%Y%m%dT%H%M%S")


def trash(vault_root: Path, path: Path, *, stamp: Optional[str] = None, copy: bool = False) -> Path:
    """Move (or with ``copy=True``, copy) ``path`` into the vault trash; return where it went.

    The trash keeps the vault-relative layout, under one folder per run (``stamp``). Files
    outside the vault keep only their name. Never overwrites something already in the trash.
    """
    stamp = stamp or _stamp()
    resolved = path.resolve()
    root = vault_root.resolve()
    relative = resolved.relative_to(root) if resolved.is_relative_to(root) else Path(resolved.name)
    target = trash_root(root) / stamp / relative
    counter = 1
    while target.exists():
        target = target.with_name(f"{relative.stem}.{counter}{relative.suffix}")
        counter += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    if copy:
        shutil.copy2(resolved, target)
    else:
        try:
            _replace(resolved, target)
        except OSError:  # across devices: copy then remove the original
            shutil.copy2(resolved, target)
            resolved.unlink()
    return target


def move_no_clobber(source: Path, target: Path) -> None:
    """Move ``source`` to ``target``; refuse if ``target`` exists (raises ``FsError``)."""
    if target.exists():
        raise FsError(f"refusing to overwrite {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _replace(source, target)
    except OSError:
        shutil.copy2(source, target)
        source.unlink()


def copy_no_clobber(source: Path, target: Path) -> None:
    """Copy ``source`` to ``target``; refuse if ``target`` exists (raises ``FsError``)."""
    if target.exists():
        raise FsError(f"refusing to overwrite {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
