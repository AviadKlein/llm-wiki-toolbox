"""Terminal colors for human-readable output (JSON output is never colored).

Color is on when the stream is a terminal, and follows the usual conventions:
``NO_COLOR`` (any value) turns it off, ``FORCE_COLOR`` / ``CLICOLOR_FORCE`` turn it on even
through a pipe, ``TERM=dumb`` turns it off. On Windows, ANSI processing is enabled on the
console once (Windows 10+); if that fails, output stays plain.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from functools import lru_cache
from typing import NoReturn, Optional, TextIO

RESET = "\033[0m"
CODES: dict[str, str] = {
    "bold": "1",
    "dim": "2",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
}
MARK_STYLES: dict[str, tuple[str, ...]] = {"✓": ("green", "bold"), "!": ("yellow", "bold"), "✗": ("red", "bold")}
PREFIX_STYLES: dict[str, tuple[str, ...]] = {
    "ERROR:": ("red", "bold"),
    "error:": ("red", "bold"),
    "WARNING:": ("yellow", "bold"),
    "warning:": ("yellow", "bold"),
    "ok:": ("green", "bold"),
}
_ANSI = re.compile(r"\033\[[0-9;]*m")


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "") not in ("", "0")


@lru_cache(maxsize=1)
def _windows_vt() -> bool:
    """Enable ANSI escape processing on the Windows console; ``True`` when it is on."""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        enabled = False
        for handle_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                enabled = bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004)) or enabled
        return enabled
    except (AttributeError, OSError):
        return False


def enabled(stream: Optional[TextIO] = None) -> bool:
    """Whether to color text written to ``stream`` (default: stdout)."""
    if "NO_COLOR" in os.environ:
        return False
    if _env_flag("FORCE_COLOR") or _env_flag("CLICOLOR_FORCE"):
        return True
    if os.environ.get("TERM") == "dumb":
        return False
    stream = sys.stdout if stream is None else stream
    isatty = getattr(stream, "isatty", None)
    if not (callable(isatty) and isatty()):
        return False
    return _windows_vt() if sys.platform == "win32" else True


def paint(text: str, *styles: str, stream: Optional[TextIO] = None) -> str:
    """``text`` wrapped in the ANSI codes for ``styles`` (names from ``CODES``), when color is on."""
    if unknown := [style for style in styles if style not in CODES]:
        raise ValueError(f"unknown style(s) {unknown}; known: {sorted(CODES)}")
    if not styles or not enabled(stream):
        return text
    return f"\033[{';'.join(CODES[style] for style in styles)}m{text}{RESET}"


def strip(text: str) -> str:
    """``text`` without ANSI color codes."""
    return _ANSI.sub("", text)


def bold(text: str, stream: Optional[TextIO] = None) -> str:
    return paint(text, "bold", stream=stream)


def dim(text: str, stream: Optional[TextIO] = None) -> str:
    return paint(text, "dim", stream=stream)


def ok(text: str, stream: Optional[TextIO] = None) -> str:
    return paint(text, "green", stream=stream)


def bad(text: str, stream: Optional[TextIO] = None) -> str:
    return paint(text, "red", stream=stream)


def caution(text: str, stream: Optional[TextIO] = None) -> str:
    return paint(text, "yellow", stream=stream)


def accent(text: str, stream: Optional[TextIO] = None) -> str:
    return paint(text, "cyan", stream=stream)


def heading(text: str, stream: Optional[TextIO] = None) -> str:
    return paint(text, "bold", "cyan", stream=stream)


def mark(symbol: str, stream: Optional[TextIO] = None) -> str:
    """A status mark (✓ ok, ! hint, ✗ problem) in its color; other symbols pass through."""
    return paint(symbol, *MARK_STYLES.get(symbol, ()), stream=stream)


def prefixed(message: str, stream: Optional[TextIO] = None) -> str:
    """Color a leading ``ERROR:`` / ``WARNING:`` / ``ok:`` (any case shown in ``PREFIX_STYLES``)."""
    for prefix, styles in PREFIX_STYLES.items():
        if message.startswith(prefix):
            return paint(prefix, *styles, stream=stream) + message[len(prefix):]
    return message


class HelpFormatter(argparse.HelpFormatter):
    """``--help`` with colored section headings (usage lines stay plain so wrapping is right)."""

    def start_section(self, heading_text: Optional[str]) -> None:
        super().start_section(heading(heading_text) if heading_text else heading_text)


class RawDescriptionHelpFormatter(HelpFormatter, argparse.RawDescriptionHelpFormatter):
    """Colored headings; the description is printed as written."""


_COLORED: dict[type, type] = {
    argparse.HelpFormatter: HelpFormatter,
    argparse.RawDescriptionHelpFormatter: RawDescriptionHelpFormatter,
}


class ArgumentParser(argparse.ArgumentParser):
    """``argparse.ArgumentParser`` with colored help and errors; sub-parsers inherit the class.

    The stock formatters a command asks for are swapped for their colored twins.
    """

    def __init__(self, *args: object, **kwargs: object) -> None:
        requested = kwargs.get("formatter_class", argparse.HelpFormatter)
        kwargs["formatter_class"] = _COLORED.get(requested, requested)  # type: ignore[call-overload]
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: {paint('error:', 'red', 'bold', stream=sys.stderr)} {message}\n")
