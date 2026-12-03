"""``llm-wiki`` entry point.

Command groups are registered lazily: ``llm-wiki trace hook`` runs on every agent tool call,
so only the group being invoked is imported. ``--help`` and unknown commands import them all.
"""
from __future__ import annotations

import argparse
import importlib
import sys
from typing import Optional, Sequence

from llm_wiki_toolbox import __version__
from llm_wiki_toolbox.style import ArgumentParser

# group name → module exposing ``register(groups)``
GROUPS: dict[str, str] = {
    "fm": "llm_wiki_toolbox.frontmatter.cli",
    "trace": "llm_wiki_toolbox.trace.cli",
    "prep": "llm_wiki_toolbox.prep.cli",
    "assets": "llm_wiki_toolbox.assets",
    "images": "llm_wiki_toolbox.images",
    "index": "llm_wiki_toolbox.index",
    "log": "llm_wiki_toolbox.log",
    "vaults": "llm_wiki_toolbox.vaults",
    "skills": "llm_wiki_toolbox.skills.cli",
    "hooks": "llm_wiki_toolbox.hooks",
    "check": "llm_wiki_toolbox.check",
    "gmail": "llm_wiki_toolbox.gmail.cli",
    "init": "llm_wiki_toolbox.lifecycle",
    "setup": "llm_wiki_toolbox.lifecycle",
    "doctor": "llm_wiki_toolbox.lifecycle",
    "upgrade": "llm_wiki_toolbox.lifecycle",
    "merge-driver": "llm_wiki_toolbox.merge",
    "sync": "llm_wiki_toolbox.sync",
    "ci": "llm_wiki_toolbox.ci",
    "stats": "llm_wiki_toolbox.stats",
}


def build_parser(only: Optional[str] = None) -> argparse.ArgumentParser:
    """Build the top-level parser; with ``only``, register just that group."""
    parser = ArgumentParser(prog="llm-wiki", description="Tooling for LLM-maintained wiki vaults.")
    parser.add_argument("--version", action="version", version=f"llm-wiki-toolbox {__version__}")
    groups = parser.add_subparsers(dest="group", required=True)
    modules = [GROUPS[only]] if only is not None else list(dict.fromkeys(GROUPS.values()))
    for module in modules:
        importlib.import_module(module).register(groups)
    return parser


def _utf8_streams() -> None:
    """Write UTF-8 to stdout/stderr even where the console default is a legacy code page (Windows cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the CLI; returns the process exit code."""
    _utf8_streams()
    argv = list(sys.argv[1:] if argv is None else argv)
    only = argv[0] if argv and argv[0] in GROUPS else None
    args = build_parser(only).parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
