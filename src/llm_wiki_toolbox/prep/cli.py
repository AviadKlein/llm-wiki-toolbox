"""The ``prep`` command group: get a source ready for ingest."""
from __future__ import annotations

import argparse


def register(groups: argparse._SubParsersAction) -> None:
    """Add ``prep images`` and ``prep convert``; modules are imported only when a command runs."""
    prep = groups.add_parser("prep", help="get a source ready for ingest: collect pasted images, convert documents")
    commands = prep.add_subparsers(dest="command", required=True)

    from llm_wiki_toolbox.prep import convert, images  # cheap: docling/anthropic are imported lazily inside

    collect = commands.add_parser("images", help="move/copy a note's images into raw/images and relink them",
                                  description=images.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    images.add_arguments(collect)
    collect.set_defaults(handler=images.command)

    conversion = commands.add_parser("convert", help="convert pdf/docx/pptx/… to markdown with docling ([docling] extra)",
                                     description=convert.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    convert.add_arguments(conversion)
    conversion.set_defaults(handler=convert.command)
