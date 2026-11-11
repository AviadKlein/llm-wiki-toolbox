"""``llm-wiki images status``: what is in ``raw/images`` and what nothing uses.

An image is *referenced* when its file name (plain or ``%20``-escaped) appears in any markdown
file of the vault outside ``raw/images``. ``--trash`` moves unreferenced images to the vault
trash (``.llm-wiki/trash/<timestamp>/``), from where they can be restored; nothing is deleted.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from collections import defaultdict
from pathlib import Path

from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_OK, emit, warn
from llm_wiki_toolbox.fsops import posix_relative, read_text, trash
from llm_wiki_toolbox.prep.images import IMAGE_EXTENSIONS, SKIPPED_DIRS
from llm_wiki_toolbox.vault import VaultError, resolve_root


def _notes(root: Path) -> list[Path]:
    found = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
        found.extend(Path(folder) / name for name in files if name.lower().endswith(".md"))
    return sorted(found)


def survey(root: Path, images_dir: Path) -> dict[str, object]:
    """Counts, size, duplicate groups and unreferenced images (vault-relative POSIX paths)."""
    images = sorted(p for p in images_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS) if images_dir.is_dir() else []
    corpus = "\n".join(read_text(note) for note in _notes(root) if not note.resolve().is_relative_to(images_dir.resolve()))
    by_hash: dict[str, list[str]] = defaultdict(list)
    unreferenced = []
    for image in images:
        by_hash[hashlib.sha256(image.read_bytes()).hexdigest()].append(posix_relative(image, root))
        if image.name not in corpus and image.name.replace(" ", "%20") not in corpus:
            unreferenced.append(posix_relative(image, root))
    duplicates = sorted((paths for paths in by_hash.values() if len(paths) > 1), key=len, reverse=True)
    return {
        "images": len(images),
        "bytes": sum(image.stat().st_size for image in images),
        "duplicate_groups": len(duplicates),
        "redundant_copies": sum(len(group) - 1 for group in duplicates),
        "duplicates": duplicates,
        "unreferenced": unreferenced,
    }


def command(args: argparse.Namespace) -> int:
    try:
        root = resolve_root(args.vault)
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    images_dir = (args.images_dir or root / "raw" / "images").expanduser().resolve()
    report = survey(root, images_dir)
    if args.trash and not args.dry_run:
        stamp = None
        moved = []
        for relative in report["unreferenced"]:  # type: ignore[union-attr]
            target = trash(root, root / relative, stamp=stamp)
            stamp = stamp or target.relative_to(root / ".llm-wiki" / "trash").parts[0]
            moved.append(posix_relative(target, root))
        report["trashed"] = moved
    elif args.trash:
        report["would_trash"] = len(report["unreferenced"])  # type: ignore[arg-type]
    if args.json:
        emit(report)
    else:
        print(f"{report['images']} images, {report['bytes'] / 1e6:.1f} MB")
        print(f"{report['redundant_copies']} redundant copies in {report['duplicate_groups']} duplicate groups")
        print(f"{len(report['unreferenced'])} not referenced by any note")  # type: ignore[arg-type]
        if "trashed" in report:
            print(f"moved {len(report['trashed'])} to the trash")  # type: ignore[arg-type]
    return EXIT_OK


def register(groups: argparse._SubParsersAction) -> None:
    images = groups.add_parser("images", help="raw/images bookkeeping")
    commands = images.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="counts, duplicates and unreferenced images", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    status.add_argument("--vault", type=Path, help="vault folder (default: $LLM_WIKI_VAULT, else walk up from cwd)")
    status.add_argument("--images-dir", type=Path, help="default: <vault>/raw/images")
    status.add_argument("--trash", action="store_true", help="move unreferenced images to the vault trash")
    status.add_argument("--dry-run", action="store_true", help="with --trash: report only")
    status.add_argument("--json", action="store_true", help="one JSON object on stdout")
    status.set_defaults(handler=command)
