"""Conventions shared by every command: exit codes, JSON output, vault resolution errors."""
from __future__ import annotations

import json
import sys
from typing import Any

EXIT_OK = 0
EXIT_FINDINGS = 1  # check / validation findings
EXIT_USAGE = 2
EXIT_ENVIRONMENT = 3  # not a vault, extra not installed, git missing, version outside the pin
EXIT_NEEDS_HUMAN = 4  # refused to overwrite/move, dirty tree, conflicts


def emit(payload: Any) -> None:
    """Print exactly one JSON object on stdout."""
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def warn(message: str) -> None:
    """A diagnostic on stderr (stdout stays machine-readable); a leading ``ERROR:``/``WARNING:`` is colored on a terminal."""
    from llm_wiki_toolbox.style import prefixed

    print(prefixed(message, stream=sys.stderr), file=sys.stderr)


def missing_extra(extra: str, module: str) -> int:
    """Report a missing optional dependency and return ``EXIT_ENVIRONMENT``."""
    warn(
        f"{module} is not installed. Install the '{extra}' extra, e.g.\n"
        f"  uv tool install --force 'llm-wiki-toolbox[{extra}] @ <same source as before>'"
    )
    return EXIT_ENVIRONMENT
