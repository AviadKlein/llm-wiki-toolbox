"""``llm-wiki vaults list|add|remove|show``: the vaults known on this machine.

Registered names work anywhere a command takes ``--vault`` (``--vault work``), and
``llm-wiki vaults show [NAME]`` prints a vault's path, which user-level skills such as
``wiki-query`` use to find the wiki from any project. Only the per-user config file changes;
vault files are never touched.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from llm_wiki_toolbox import config
from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_OK, EXIT_USAGE, emit, warn
from llm_wiki_toolbox.vault import KINDS_FILE, SCHEMA_FILE

_VAULT_NAME = re.compile(r"^VAULT\s*(?::\s*str\s*)?=\s*[\"']([^\"']+)[\"']", re.MULTILINE)


def declared_name(root: Path) -> str:
    """``VAULT`` from kinds.py (read as text, never executed), else the folder name, as a slug."""
    kinds = root / KINDS_FILE
    match = _VAULT_NAME.search(kinds.read_text(encoding="utf-8")) if kinds.is_file() else None
    raw = match.group(1) if match else root.name
    return re.sub(r"[^a-z0-9_-]+", "-", raw.casefold()).strip("-") or "vault"


def _list(args: argparse.Namespace) -> int:
    known, default = config.registered(), config.default_name()
    rows = [{"name": name, "path": str(path), "default": name == default, "exists": (path / SCHEMA_FILE).is_file()}
            for name, path in sorted(known.items())]
    if args.json:
        emit({"config": str(config.config_path()), "vaults": rows})
    elif not rows:
        print("no vaults registered; add one with `llm-wiki vaults add <path>`")
    else:
        for row in rows:
            flags = " (default)" * row["default"] + " (missing!)" * (not row["exists"])
            print(f"{row['name']:16} {row['path']}{flags}")
    return EXIT_OK


def _add(args: argparse.Namespace) -> int:
    root = args.path.expanduser().resolve()
    if not (root / SCHEMA_FILE).is_file():
        warn(f"ERROR: {root} is not a vault (no {SCHEMA_FILE})")
        return EXIT_ENVIRONMENT
    name = args.name or declared_name(root)
    config.add_vault(name, root, args.default)
    print(f"registered {name} → {root}" + (" (default)" if config.default_name() == name else ""))
    return EXIT_OK


def _remove(args: argparse.Namespace) -> int:
    config.remove_vault(args.name)
    print(f"forgot {args.name} (its files are untouched)")
    return EXIT_OK


def _show(args: argparse.Namespace) -> int:
    name = args.name or config.default_name()
    if name is None:
        warn("ERROR: no default vault; pass a name or run `llm-wiki vaults add <path> --default`")
        return EXIT_ENVIRONMENT
    path = config.lookup(name)
    if path is None:
        warn(f"ERROR: no vault named {name!r}; registered: {sorted(config.registered())}")
        return EXIT_ENVIRONMENT
    if args.json:
        emit({"name": name, "path": str(path), "default": name == config.default_name(), "exists": (path / SCHEMA_FILE).is_file()})
    else:
        print(path)
    return EXIT_OK


def _guard(handler):  # type: ignore[no-untyped-def]
    def run(args: argparse.Namespace) -> int:
        try:
            return handler(args)
        except config.ConfigError as error:
            warn(f"ERROR: {error}")
            return EXIT_USAGE
    return run


def register(groups: argparse._SubParsersAction) -> None:
    vaults = groups.add_parser("vaults", help="vaults known on this machine (per-user config)", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = vaults.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="registered vaults")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(handler=_guard(_list))
    add = commands.add_parser("add", help="register a vault folder")
    add.add_argument("path", type=Path)
    add.add_argument("--name", help="registry name (default: VAULT in kinds.py, else the folder name)")
    add.add_argument("--default", action="store_true", help="make it the default vault")
    add.set_defaults(handler=_guard(_add))
    remove = commands.add_parser("remove", help="forget a vault (files untouched)")
    remove.add_argument("name")
    remove.set_defaults(handler=_guard(_remove))
    show = commands.add_parser("show", help="print a vault's path (default vault when no name)")
    show.add_argument("name", nargs="?")
    show.add_argument("--json", action="store_true")
    show.set_defaults(handler=_guard(_show))
