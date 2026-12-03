"""Tests for terminal colors: when they are on, and what they wrap."""
from __future__ import annotations

import io
import os
import unittest
from unittest import mock

from llm_wiki_toolbox import style


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


CLEAN = {k: v for k, v in os.environ.items() if k not in ("NO_COLOR", "FORCE_COLOR", "CLICOLOR_FORCE", "TERM")}


class TestEnabled(unittest.TestCase):
    def test_terminal_on_pipe_off(self) -> None:
        with mock.patch.dict(os.environ, CLEAN, clear=True), mock.patch.object(style.sys, "platform", "darwin"):
            self.assertTrue(style.enabled(_Tty()))
            self.assertFalse(style.enabled(io.StringIO()))

    def test_no_color_wins_over_force(self) -> None:
        with mock.patch.dict(os.environ, {**CLEAN, "NO_COLOR": "", "FORCE_COLOR": "1"}, clear=True):
            self.assertFalse(style.enabled(_Tty()))

    def test_force_color_through_a_pipe(self) -> None:
        with mock.patch.dict(os.environ, {**CLEAN, "FORCE_COLOR": "1"}, clear=True):
            self.assertTrue(style.enabled(io.StringIO()))

    def test_dumb_terminal_off(self) -> None:
        with mock.patch.dict(os.environ, {**CLEAN, "TERM": "dumb"}, clear=True):
            self.assertFalse(style.enabled(_Tty()))


class TestPaint(unittest.TestCase):
    def test_codes_and_strip(self) -> None:
        with mock.patch.dict(os.environ, {**CLEAN, "FORCE_COLOR": "1"}, clear=True):
            painted = style.paint("hi", "red", "bold")
            self.assertEqual(painted, "\033[31;1mhi\033[0m")
            self.assertEqual(style.strip(painted), "hi")
            self.assertEqual(style.mark("✓"), "\033[32;1m✓\033[0m")
            self.assertEqual(style.prefixed("ERROR: boom"), "\033[31;1mERROR:\033[0m boom")
            self.assertEqual(style.prefixed("plain"), "plain")

    def test_plain_when_off(self) -> None:
        with mock.patch.dict(os.environ, {**CLEAN, "NO_COLOR": "1"}, clear=True):
            self.assertEqual(style.paint("hi", "red"), "hi")

    def test_unknown_style_is_rejected(self) -> None:
        with self.assertRaises(ValueError) as caught:
            style.paint("hi", "chartreuse")
        self.assertEqual(
            str(caught.exception),
            "unknown style(s) ['chartreuse']; known: ['blue', 'bold', 'cyan', 'dim', 'green', 'magenta', 'red', 'yellow']",
        )

    def test_subparsers_inherit_colored_formatter(self) -> None:
        parser = style.ArgumentParser(prog="x")
        sub = parser.add_subparsers().add_parser("y", formatter_class=style.argparse.RawDescriptionHelpFormatter)
        self.assertIsInstance(sub, style.ArgumentParser)
        self.assertIs(sub.formatter_class, style.RawDescriptionHelpFormatter)
