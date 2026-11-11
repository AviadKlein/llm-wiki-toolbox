"""Tests for the docling-free parts of ``prep convert``: post-processing, decoration filter, linking."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.prep import caption, convert
from llm_wiki_toolbox.prep.convert import Figure, annotate_placeholders, classify_figures, number_placeholders, store_figures


def figure(number: int, data: bytes, size: int = 200) -> Figure:
    return Figure(number, data, size, size)


class TestPostProcessors(unittest.TestCase):
    def test_number_placeholders(self) -> None:
        md = "<!-- image -->\ntext\n<!-- image -->\n<!-- formula-not-decoded -->"
        self.assertEqual(number_placeholders(md), "<!-- image fig-001 -->\ntext\n<!-- image fig-002 -->\n<!-- formula-not-decoded 1 -->")

    def test_unicode_and_column_artifacts(self) -> None:
        self.assertEqual(convert.fix_unicode_math_escapes("x /u1D448 y"), "x 𝑈 y")
        self.assertEqual(convert.strip_column_artifacts("a\n,\n ; \nb\n"), "a\nb\n")

    def test_metadata(self) -> None:
        md = "## Title Here\n\nSep 3rd, 2026 kickoff\n"
        self.assertEqual(convert.extract_document_metadata(md), {"title": "Title Here", "date": "Sep 3rd, 2026"})


class TestFigures(unittest.TestCase):
    def test_small_and_repeated_images_are_skipped(self) -> None:
        figures = [figure(1, b"logo"), figure(2, b"chart"), figure(3, b"logo"), figure(4, b"logo"),
                   Figure(5, b"icon", 20, 300), Figure(6, None)]
        results = classify_figures(figures, min_px=64, repeat_threshold=3)
        self.assertEqual([r.status for r in results], ["skipped", "kept", "skipped", "skipped", "skipped", "missing"])
        self.assertEqual(results[0].reason, "decoration: repeated 3x in this document")
        self.assertEqual(results[4].reason, "decoration: 20x300 px, below 64 px")

    def test_rules_can_be_turned_off(self) -> None:
        figures = [figure(1, b"logo"), figure(2, b"logo"), figure(3, b"logo"), Figure(4, b"tiny", 5, 5)]
        self.assertEqual({r.status for r in classify_figures(figures, 0, 0)}, {"kept"})

    def test_store_writes_each_image_once_by_hash(self) -> None:
        with TemporaryDirectory() as temp:
            images = Path(temp)
            figures = [figure(1, b"a"), figure(2, b"a"), figure(3, b"b")]
            results = classify_figures(figures, 0, 0)
            paths = store_figures(figures, results, images, dry_run=False)
            self.assertEqual(len(paths), 2)
            self.assertEqual(sorted(p.name for p in images.iterdir()), sorted(p.name for p in paths))
            self.assertRegex(paths[0].name, r"^[0-9a-f]{12}\.png$")

    def test_annotate_links_kept_marks_skipped_and_adds_captions(self) -> None:
        figures = [figure(1, b"chart"), Figure(2, b"tiny", 10, 10)]
        results = classify_figures(figures, 64, 3)
        md = "<!-- image fig-001 -->\n<!-- image fig-002 -->\n<!-- image fig-003 -->"
        out = annotate_placeholders(md, results, {1: ("Figure 1", "Bars -- rising.")}, "../images")
        lines = out.splitlines()
        self.assertEqual(lines[0], f"![fig-001](<../images/{results[0].digest}.png>)")
        self.assertEqual(lines[1], "<!-- image fig-001 [Figure 1]: Bars \u2014 rising. -->")
        self.assertEqual(lines[2], "<!-- image fig-002 skipped: decoration: 10x10 px, below 64 px -->")
        self.assertEqual(lines[3], "<!-- image fig-003 (no matching picture from docling) -->")


class TestCaption(unittest.TestCase):
    def test_context_finds_label_and_cross_refs(self) -> None:
        md = "## Results\nFigure 2: Revenue by month.\n<!-- image fig-001 -->\nMore text here.\n\nLater on. As Figure 2 shows, revenue grew."
        (context,) = caption.extract_figure_context(md)
        self.assertEqual((context.number, context.doc_num, context.doc_label), (1, 2, "Figure 2"))
        self.assertIn("As Figure 2 shows, revenue grew.", context.cross_refs)

    def test_model_resolution(self) -> None:
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(caption.caption_model(), "claude-haiku-5-5")
        with mock.patch.dict("os.environ", {caption.CAPTION_MODEL_ENV: "m-env"}):
            self.assertEqual(caption.caption_model(), "m-env")
            self.assertEqual(caption.caption_model("m-flag"), "m-flag")

    def test_caption_reads_text_blocks_only(self) -> None:
        class Block:
            def __init__(self, kind: str, text: str = "") -> None:
                self.type, self.text = kind, text

        client = mock.Mock()
        client.messages.create.return_value = mock.Mock(content=[Block("thinking"), Block("text", " A  bar chart. ")], stop_reason="end_turn")
        with TemporaryDirectory() as temp:
            png = Path(temp) / "x.png"
            png.write_bytes(b"\x89PNG")
            text = caption.caption_image(png, caption.FigureContext(1, None, None), "Doc", client, "claude-haiku-5-5")
        self.assertEqual(text, "A bar chart.")
        kwargs = client.messages.create.call_args.kwargs
        self.assertEqual((kwargs["model"], kwargs["output_config"]), ("claude-haiku-5-5", {"effort": "low"}))
        self.assertNotIn("temperature", kwargs)


class TestConvertCommand(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / "SCHEMA.md").write_text("# s\n", encoding="utf-8")
        (self.root / "raw" / "assets").mkdir(parents=True)
        self.source = self.root / "raw" / "assets" / "Deck.pptx"
        self.source.write_bytes(b"fake")
        md = "## Deck\n<!-- image -->\ntext\n<!-- image -->\n<!-- image -->\n<!-- image -->"
        figures = [figure(1, b"logo"), figure(2, b"chart"), figure(3, b"logo"), figure(4, b"logo")]
        self.patch = mock.patch.object(convert, "run_docling", return_value=(md, figures, 4, 0))
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.temp.cleanup()

    def run_cli(self, *extra: str) -> tuple[int, dict]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = main(["prep", "convert", str(self.source), "--no-caption", *extra])
        return code, json.loads(out.getvalue())

    def test_repeated_logo_is_stored_never_and_chart_once(self) -> None:
        code, manifest = self.run_cli()
        self.assertEqual(code, 0)
        self.assertEqual(manifest["output"], "raw/converted/Deck.md")
        self.assertEqual(len(manifest["images"]), 1)
        self.assertEqual(manifest["skipped"], 3)
        stored = list((self.root / "raw" / "images").iterdir())
        self.assertEqual(len(stored), 1)
        converted = (self.root / "raw" / "converted" / "Deck.md").read_text(encoding="utf-8")
        self.assertIn(f"![fig-002](<../images/{stored[0].name}>)", converted)

    def test_existing_output_is_kept_unless_forced(self) -> None:
        self.run_cli()
        out = self.root / "raw" / "converted" / "Deck.md"
        out.write_text("edited by hand", encoding="utf-8")
        code, manifest = self.run_cli()
        self.assertEqual((code, manifest["status"]), (4, "exists"))
        self.assertEqual(out.read_text(encoding="utf-8"), "edited by hand")
        code, manifest = self.run_cli("--force")
        self.assertEqual(code, 0)
        self.assertEqual((self.root / manifest["trashed"][0]).read_text(encoding="utf-8"), "edited by hand")

    def test_dry_run_writes_nothing(self) -> None:
        code, manifest = self.run_cli("--dry-run")
        self.assertEqual((code, manifest["status"]), (0, "dry_run"))
        self.assertFalse((self.root / "raw" / "converted").exists())
        self.assertFalse((self.root / "raw" / "images").exists())

    def test_missing_docling_is_an_environment_error(self) -> None:
        with mock.patch.object(convert, "run_docling", side_effect=ImportError("docling")):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main(["prep", "convert", str(self.source)])
        self.assertEqual(code, 3)
        self.assertIn("llm-wiki-toolbox[docling]", err.getvalue())
