"""``llm-wiki prep images``: collect the images a note references into ``raw/images/`` and relink them.

Obsidian saves a pasted image to its "default location for new attachments" — the vault root
unless ``attachmentFolderPath`` is set — and writes ``![[Pasted image ….png]]``. Notes written
elsewhere use other forms. Every form is resolved:

| Reference | Resolved against |
|---|---|
| ``![[name.png]]``, ``![[name.png|300]]`` | Obsidian rules: a path → vault root, then the note's folder; a bare name → the note's folder, then the vault root, then a unique match anywhere in the vault |
| ``![alt](rel/x.png)``, ``![alt](<a b.png>)``, ``%20`` | the note's folder, then the vault root |
| ``![alt](/x.png)`` | the vault root, then the file system |
| ``![alt](C:\\x.png)``, ``C:/x.png``, ``file:///C:/x.png``, ``file:///Users/x.png`` | the file system |
| ``<img src="…">`` | as markdown links |

Remote (``http(s):``) and ``data:`` images are left alone.

Non-destructive: an image is *moved* into ``raw/images/`` only when it is inside the vault and no
other note references it; otherwise it is *copied*. A name clash with different content gets a
hash suffix instead of overwriting. Before the note is rewritten, its original is copied to the
vault trash. If any reference cannot be resolved (missing or ambiguous), nothing is changed.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Iterator, Literal, Optional
from urllib.parse import unquote, urlparse

from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_FINDINGS, EXIT_OK, EXIT_USAGE, emit, warn
from llm_wiki_toolbox.fsops import copy_no_clobber, move_no_clobber, posix_relative, read_text, safe_filename, trash, write_text_atomic
from llm_wiki_toolbox.vault import VaultError, resolve_root

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".tif", ".tiff", ".avif", ".heic"})
SKIPPED_DIRS = frozenset({".git", ".llm-wiki", ".obsidian", ".trash", "node_modules", "__pycache__", ".venv"})

WIKILINK_RE = re.compile(r"!\[\[(?P<target>[^\]|#]+)(?:#[^\]|]*)?(?:\|(?P<alias>[^\]]*))?\]\]")
MARKDOWN_RE = re.compile(r"!\[(?P<alt>[^\]]*)\]\(\s*(?P<target><[^>]+>|[^)\s]+)(?P<title>\s+\"[^\"]*\")?\s*\)")
HTML_RE = re.compile(r"(?P<before><img\b[^>]*?\bsrc=)(?P<quote>[\"'])(?P<target>[^\"']+)(?P=quote)", re.IGNORECASE)
_WINDOWS_ABSOLUTE = re.compile(r"^[A-Za-z]:[\\/]")

Form = Literal["wikilink", "markdown", "html"]
Action = Literal["moved", "copied", "reused", "in_place", "remote", "missing", "ambiguous", "not_image"]


@dataclass
class Reference:
    """One image reference found in the note."""

    form: Form
    text: str
    start: int
    end: int
    target: str
    alt: str = ""
    source: Optional[Path] = None
    action: Optional[Action] = None
    destination: Optional[Path] = None
    candidates: list[Path] = field(default_factory=list)
    new_text: Optional[str] = None


def iter_references(text: str) -> Iterator[Reference]:
    """Every image reference in ``text``, in document order."""
    found: list[Reference] = []
    for match in WIKILINK_RE.finditer(text):
        found.append(Reference("wikilink", match.group(0), match.start(), match.end(), match.group("target").strip()))
    for match in MARKDOWN_RE.finditer(text):
        target = match.group("target")
        target = target[1:-1] if target.startswith("<") else target
        found.append(Reference("markdown", match.group(0), match.start(), match.end(), target, alt=match.group("alt")))
    for match in HTML_RE.finditer(text):
        found.append(Reference("html", match.group(0), match.start(), match.end(), match.group("target")))
    return iter(sorted(found, key=lambda reference: reference.start))


def is_remote(target: str) -> bool:
    return bool(re.match(r"^(?:https?|data|mailto):", target, re.IGNORECASE))


def to_path(target: str) -> tuple[Path, bool]:
    """Turn a link target into a path; the flag says whether it is absolute on the file system.

    Handles ``%20`` escapes, ``file://`` URIs (including ``file:///C:/…``) and Windows drive paths.
    """
    if target.lower().startswith("file:"):
        parsed = urlparse(target)
        raw = unquote(parsed.path)
        if re.match(r"^/[A-Za-z]:/", raw):
            raw = raw[1:]
        return (Path(PureWindowsPath(raw)) if _WINDOWS_ABSOLUTE.match(raw) else Path(raw)), True
    raw = unquote(target)
    if _WINDOWS_ABSOLUTE.match(raw):
        return Path(PureWindowsPath(raw)), True
    return Path(raw), False


class VaultFiles:
    """Lazy index of the vault's files by name (for bare wikilinks) and its notes (for reference counts)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._by_name: Optional[dict[str, list[Path]]] = None
        self._notes: Optional[list[Path]] = None

    def _walk(self) -> Iterator[Path]:
        for folder, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
            for name in files:
                yield Path(folder) / name

    def named(self, name: str) -> list[Path]:
        if self._by_name is None:
            self._by_name = {}
            for path in self._walk():
                self._by_name.setdefault(path.name.lower(), []).append(path)
        return sorted(self._by_name.get(name.lower(), []))

    def notes(self) -> list[Path]:
        if self._notes is None:
            self._notes = sorted(path for path in self._walk() if path.suffix.lower() == ".md")
        return self._notes

    def referenced_elsewhere(self, image: Path, note: Path) -> bool:
        """Whether a note other than ``note`` mentions the image's name (plain or %-escaped)."""
        names = {image.name, image.name.replace(" ", "%20")}
        for other in self.notes():
            if other.resolve() == note.resolve():
                continue
            text = read_text(other)
            if any(name in text for name in names):
                return True
        return False


def resolve(reference: Reference, note: Path, root: Path, files: VaultFiles) -> None:
    """Fill ``reference.source`` (or set ``action`` to remote / missing / ambiguous / not_image)."""
    if is_remote(reference.target):
        reference.action = "remote"
        return
    path, absolute = to_path(reference.target)
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        reference.action = "not_image"
        return
    if absolute:
        candidates = [path]
    elif reference.target.startswith("/"):
        candidates = [root / reference.target.lstrip("/"), path]
    elif reference.form == "wikilink" and len(path.parts) > 1:
        candidates = [root / path, note.parent / path]
    elif reference.form == "wikilink":
        candidates = [note.parent / path, root / path]
    else:
        candidates = [note.parent / path, root / path]
    existing = [candidate for candidate in candidates if candidate.is_file()]
    if existing:
        reference.source = existing[0].resolve()
        return
    if reference.form == "wikilink" and len(path.parts) == 1:
        matches = files.named(path.name)
        if len(matches) == 1:
            reference.source = matches[0].resolve()
            return
        if len(matches) > 1:
            reference.action = "ambiguous"
            reference.candidates = matches
            return
    reference.action = "missing"
    reference.candidates = candidates


def _short_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:8]


def plan(reference: Reference, note: Path, root: Path, images_dir: Path, files: VaultFiles) -> None:
    """Choose the action and destination for a resolved reference, and its rewritten text."""
    source = reference.source
    assert source is not None
    if source.parent == images_dir.resolve():
        reference.action = "in_place"
        reference.destination = source
    else:
        name = safe_filename(source.name)
        destination = images_dir / name
        if destination.exists() and destination.read_bytes() == source.read_bytes():
            reference.action = "reused"
        else:
            if destination.exists():
                destination = images_dir / f"{Path(name).stem}-{_short_hash(source)}{Path(name).suffix}"
            inside = source.is_relative_to(root.resolve())
            reference.action = "moved" if inside and not files.referenced_elsewhere(source, note) else "copied"
            if destination.exists():  # same name + hash already collected
                reference.action = "reused"
        reference.destination = destination
    link = posix_relative(reference.destination, note.parent)
    if reference.form == "html":
        reference.new_text = HTML_RE.sub(lambda m: f"{m.group('before')}{m.group('quote')}{link}{m.group('quote')}", reference.text, count=1)
    else:
        alt = reference.alt or Path(reference.target).stem
        reference.new_text = f"![{alt}](<{link}>)"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("note", type=Path, help="the markdown file whose images to collect")
    parser.add_argument("--vault", type=Path, help="vault folder (default: $LLM_WIKI_VAULT, else walk up from the note)")
    parser.add_argument("--images-dir", type=Path, help="destination folder (default: <vault>/raw/images)")
    parser.add_argument("--dry-run", action="store_true", help="report the plan, change nothing")


def _describe(reference: Reference, root: Path) -> dict[str, object]:
    def show(path: Optional[Path]) -> Optional[str]:
        if path is None:
            return None
        return posix_relative(path, root) if path.resolve().is_relative_to(root) else path.as_posix()

    entry: dict[str, object] = {"reference": reference.text, "form": reference.form, "action": reference.action}
    if reference.source is not None:
        entry["source"] = show(reference.source)
    if reference.destination is not None:
        entry["destination"] = show(reference.destination)
    if reference.candidates:
        entry["candidates"] = [show(path) for path in reference.candidates]
    if reference.new_text and reference.new_text != reference.text:
        entry["rewritten_to"] = reference.new_text
    return entry


def command(args: argparse.Namespace) -> int:
    note: Path = args.note.expanduser().resolve()
    if not note.is_file() or note.suffix.lower() != ".md":
        warn(f"ERROR: expected an existing .md file, got {note}")
        return EXIT_USAGE
    try:
        root = resolve_root(args.vault, note)
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    images_dir = (args.images_dir or root / "raw" / "images").expanduser().resolve()
    text = read_text(note)
    files = VaultFiles(root)
    references = list(iter_references(text))
    for reference in references:
        resolve(reference, note, root, files)
    blocked = [r for r in references if r.action in ("missing", "ambiguous")]
    if not blocked:
        for reference in references:
            if reference.source is not None:
                plan(reference, note, root, images_dir, files)

    report: dict[str, object] = {
        "note": posix_relative(note, root),
        "references": [_describe(reference, root) for reference in references],
        "dry_run": bool(args.dry_run),
    }
    if blocked:
        report["status"] = "unresolved"
        report["hint"] = "nothing was changed; fix or remove the missing/ambiguous references and run again"
        emit(report)
        return EXIT_FINDINGS

    changes = [r for r in references if r.new_text is not None and r.new_text != r.text]
    if not changes:
        report["status"] = "nothing_to_do"
        emit(report)
        return EXIT_OK
    if args.dry_run:
        report["status"] = "planned"
        emit(report)
        return EXIT_OK

    trashed = trash(root, note, copy=True)
    done: set[Path] = set()
    for reference in changes:
        source, destination = reference.source, reference.destination
        assert source is not None and destination is not None
        if source in done or reference.action in ("in_place", "reused"):
            continue
        if reference.action == "moved":
            move_no_clobber(source, destination)
        elif reference.action == "copied":
            copy_no_clobber(source, destination)
        done.add(source)
    pieces, cursor = [], 0
    for reference in changes:
        pieces.extend([text[cursor:reference.start], reference.new_text or reference.text])
        cursor = reference.end
    pieces.append(text[cursor:])
    write_text_atomic(note, "".join(pieces))
    report["status"] = "rewritten"
    report["original_saved_to"] = posix_relative(trashed, root)
    emit(report)
    return EXIT_OK
