"""``llm-wiki prep convert``: binary document → wiki-ready markdown with docling (``[docling]`` extra).

Images (why this differs from the old ``parse-with-docling.py``): docling returns every picture
element, including slide masters, logos and bullets repeated on every slide. The old script
saved all of them under ``<stem>-fig-NNN.png``, so one deck could add a hundred copies of the
same logo. Now:

- each image is stored once, named by its content hash: ``raw/images/<sha12>.png``;
- decorations are skipped: smaller than ``--min-px`` on either side, or repeated at least
  ``--repeat-threshold`` times in the same document; the manifest lists them, so nothing is
  dropped silently;
- the converted markdown links every kept image next to its placeholder, so opening the file
  in Obsidian shows exactly what the model saw::

      ![fig-003](<../images/0a1b2c3d4e5f.png>)
      <!-- image fig-003 [Figure 3]: Bar chart of … -->

Post-processing of the exported markdown, in order: unescape ``/u1D4xx`` code points, drop
column-bleed lines (a lone ``,`` or ``;``), number placeholders (``fig-NNN``, formulas),
read title/date from the first lines, caption figures (``[caption]`` extra + an API key),
link kept images.

Never overwrites: an existing converted file is left alone (exit 4) unless ``--force``, which
moves it to the vault trash first. Images are only ever added.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import itertools
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_NEEDS_HUMAN, EXIT_OK, EXIT_USAGE, emit, missing_extra, warn
from llm_wiki_toolbox.fsops import posix_relative, safe_filename, trash, write_bytes_atomic, write_text_atomic
from llm_wiki_toolbox import vaultconf
from llm_wiki_toolbox.prep import caption
from llm_wiki_toolbox.vault import VaultError, resolve_root

SUPPORTED_EXTENSIONS = frozenset({".pdf", ".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp", ".html", ".xhtml", ".epub"})
DEFAULT_MIN_PX = 64
DEFAULT_REPEAT_THRESHOLD = 3
HASH_LENGTH = 12

FigureStatus = Literal["kept", "skipped", "missing"]


# --------------------------------------------------------------------------------------------
# Markdown post-processors (pure)
# --------------------------------------------------------------------------------------------


def fix_unicode_math_escapes(md: str) -> str:
    """Replace ``/u1D448``-style code points that docling leaves behind with the glyph itself."""
    return re.sub(r"/u([0-9A-Fa-f]{4,6})", lambda m: chr(int(m.group(1), 16)), md)


def strip_column_artifacts(md: str) -> str:
    """Remove lines holding only ``,`` or ``;`` (two-column PDF layouts bleed these)."""
    return re.sub(r"(?m)^\s*[,;]\s*$\n?", "", md)


def number_placeholders(md: str) -> str:
    """``<!-- image -->`` → ``<!-- image fig-001 -->`` …; ``<!-- formula-not-decoded -->`` → ``… 1 -->`` …"""
    images = itertools.count(1)
    formulas = itertools.count(1)
    md = re.sub(r"<!-- image -->", lambda _: f"<!-- image fig-{next(images):03d} -->", md)
    return re.sub(r"<!-- formula-not-decoded -->", lambda _: f"<!-- formula-not-decoded {next(formulas)} -->", md)


def extract_document_metadata(md: str) -> dict[str, Optional[str]]:
    """Title (first ``## `` heading) and date (natural-language or ISO) from the first 10 non-empty lines."""
    title: Optional[str] = None
    date: Optional[str] = None
    for line in itertools.islice((line for line in md.splitlines() if line.strip()), 10):
        if title is None and (match := re.match(r"^##\s+(.+)", line)):
            title = match.group(1).strip()
        if date is None and (match := re.search(r"(\b\w+ \d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}\b|\d{4}-\d{2}-\d{2})", line)):
            date = match.group(1)
    return {"title": title, "date": date}


def count_formula_placeholders(md: str) -> int:
    """Number of ``<!-- formula-not-decoded N -->`` placeholders (after ``number_placeholders``)."""
    return len(re.findall(r"<!-- formula-not-decoded \d+ -->", md))


def count_image_placeholders(md: str) -> int:
    """Number of ``<!-- image fig-NNN -->`` placeholders (after ``number_placeholders``)."""
    return len(caption.PLACEHOLDER_RE.findall(md))


# --------------------------------------------------------------------------------------------
# Figures: classify, store, link (pure apart from ``store_figures``)
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Figure:
    """One picture docling found, in document order.

    Attributes:
        number: 1-based position (``fig-NNN``).
        png: PNG bytes, or None when docling returned no image for it.
        width: Pixel width (0 when ``png`` is None).
        height: Pixel height (0 when ``png`` is None).
    """

    number: int
    png: Optional[bytes]
    width: int = 0
    height: int = 0

    @property
    def digest(self) -> Optional[str]:
        """First ``HASH_LENGTH`` hex chars of the sha256 of ``png``."""
        return hashlib.sha256(self.png).hexdigest()[:HASH_LENGTH] if self.png is not None else None


@dataclass(frozen=True)
class FigureResult:
    """What happened to one figure."""

    number: int
    status: FigureStatus
    digest: Optional[str]
    width: int
    height: int
    reason: Optional[str] = None

    @property
    def file_name(self) -> Optional[str]:
        return f"{self.digest}.png" if self.status == "kept" else None


def classify_figures(figures: Sequence[Figure], min_px: int, repeat_threshold: int) -> list[FigureResult]:
    """Decide which figures are content and which are decorations.

    A figure is skipped when either side is below ``min_px``, or when the same image occurs at
    least ``repeat_threshold`` times in the document (logos, slide backgrounds). ``min_px=0`` or
    ``repeat_threshold=0`` turns that rule off.
    """
    counts = Counter(figure.digest for figure in figures if figure.digest is not None)
    results = []
    for figure in figures:
        digest = figure.digest
        if digest is None:
            results.append(FigureResult(figure.number, "missing", None, 0, 0, "docling returned no image"))
        elif min_px and min(figure.width, figure.height) < min_px:
            results.append(FigureResult(figure.number, "skipped", digest, figure.width, figure.height,
                                        f"decoration: {figure.width}x{figure.height} px, below {min_px} px"))
        elif repeat_threshold and counts[digest] >= repeat_threshold:
            results.append(FigureResult(figure.number, "skipped", digest, figure.width, figure.height,
                                        f"decoration: repeated {counts[digest]}x in this document"))
        else:
            results.append(FigureResult(figure.number, "kept", digest, figure.width, figure.height))
    return results


def store_figures(figures: Sequence[Figure], results: Sequence[FigureResult], images_dir: Path, dry_run: bool) -> list[Path]:
    """Write each kept image once to ``images_dir/<sha12>.png``; return the paths (unique, in order).

    An existing file with that name already holds the same bytes (the name is the hash), so it is reused.
    """
    by_number = {figure.number: figure for figure in figures}
    paths: list[Path] = []
    for result in results:
        if result.file_name is None:
            continue
        path = images_dir / result.file_name
        if path in paths:
            continue
        if not path.exists() and not dry_run:
            write_bytes_atomic(path, by_number[result.number].png or b"")
        paths.append(path)
    return paths


def _comment_text(text: str) -> str:
    """Make ``text`` safe inside an HTML comment (no ``--``, single line)."""
    return " ".join(text.replace("--", "—").split())


def annotate_placeholders(md: str, results: Sequence[FigureResult], captions: dict[int, tuple[Optional[str], str]],
                          image_prefix: str) -> str:
    """Rewrite each ``<!-- image fig-NNN -->`` line: link kept images, mark skipped ones, add captions.

    Args:
        md: Markdown after ``number_placeholders``.
        results: One per figure, by number.
        captions: figure number → (doc label or None, caption).
        image_prefix: POSIX path from the converted file's folder to the images folder.
    """
    by_number = {result.number: result for result in results}

    def replace(match: re.Match[str]) -> str:
        number = int(match.group(1))
        tag = f"fig-{number:03d}"
        result = by_number.get(number)
        if result is None:
            return f"<!-- image {tag} (no matching picture from docling) -->"
        if result.status != "kept":
            return f"<!-- image {tag} {result.status}: {_comment_text(result.reason or '')} -->"
        label, text = captions.get(number, (None, ""))
        comment = f"<!-- image {tag}" + (f" [{label}]" if label else "") + (f": {_comment_text(text)}" if text else "") + " -->"
        return f"![{tag}](<{image_prefix}/{result.file_name}>)\n{comment}"

    return caption.PLACEHOLDER_RE.sub(replace, md)


def caption_figures(md: str, results: Sequence[FigureResult], images_dir: Path, doc_title: Optional[str],
                    model: str, client: Any) -> dict[int, tuple[Optional[str], str]]:
    """Caption every kept figure once per distinct image; failures are warned about and skipped."""
    contexts = {context.number: context for context in caption.extract_figure_context(md)}
    by_digest: dict[str, str] = {}
    captions: dict[int, tuple[Optional[str], str]] = {}
    for result in results:
        context = contexts.get(result.number)
        if result.status != "kept" or result.file_name is None or context is None:
            continue
        if result.digest not in by_digest:
            try:
                by_digest[result.digest or ""] = caption.caption_image(images_dir / result.file_name, context, doc_title, client, model)
            except Exception as error:  # noqa: BLE001 — one failed caption must not stop the conversion
                warn(f"WARNING: captioning fig-{result.number:03d} failed: {error}")
                continue
        captions[result.number] = (context.doc_label, by_digest[result.digest or ""])
    return captions


# --------------------------------------------------------------------------------------------
# docling
# --------------------------------------------------------------------------------------------


def _png(picture: Any, document: Any) -> tuple[Optional[bytes], int, int]:
    pil = None
    getter = getattr(picture, "get_image", None)
    if callable(getter):
        try:
            pil = getter(document)
        except Exception:  # noqa: BLE001 — fall back to the attribute below
            pil = None
    if pil is None:
        pil = getattr(getattr(picture, "image", None), "pil_image", None)
    if pil is None:
        return None, 0, 0
    buffer = io.BytesIO()
    pil.save(buffer, format="PNG")
    return buffer.getvalue(), int(pil.width), int(pil.height)


def run_docling(source: Path) -> tuple[str, list[Figure], int, int]:
    """Convert ``source``; return (markdown with placeholders, figures, page count, table count).

    Raises:
        ImportError: without the ``[docling]`` extra.
    """
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling_core.types.doc import ImageRefMode

    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=PdfPipelineOptions(generate_picture_images=True))}
    )
    document = converter.convert(str(source)).document
    figures = [Figure(number, *_png(picture, document)) for number, picture in enumerate(document.pictures or [], start=1)]
    md = document.export_to_markdown(image_mode=ImageRefMode.PLACEHOLDER)
    return md, figures, len(document.pages or {}), len(document.tables or [])


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path, help="source document (pdf, docx, pptx, xlsx, html, epub, …)")
    parser.add_argument("--vault", type=Path, help="vault folder (default: $LLM_WIKI_VAULT, else walk up from the input)")
    parser.add_argument("--output", type=Path, help="folder for the .md (default: <vault>/raw/converted)")
    parser.add_argument("--images-dir", type=Path, help="folder for images (default: <vault>/raw/images)")
    parser.add_argument("--min-px", type=int, help=f"skip images smaller than this on either side (default: vault.toml [images], else {DEFAULT_MIN_PX}; 0 = off)")
    parser.add_argument("--repeat-threshold", type=int,
                        help=f"skip images repeated this often in one document (default: vault.toml [images], else {DEFAULT_REPEAT_THRESHOLD}; 0 = off)")
    parser.add_argument("--caption", action=argparse.BooleanOptionalAction, default=True,
                        help="caption kept figures (needs the [caption] extra and an Anthropic API key)")
    parser.add_argument("--caption-model", help=f"model id (default ${caption.CAPTION_MODEL_ENV} or {caption.DEFAULT_CAPTION_MODEL})")
    parser.add_argument("--force", action="store_true", help="replace an existing converted file (the old one goes to the vault trash)")
    parser.add_argument("--dry-run", action="store_true", help="convert and report, but write nothing")


def _caption_client(enabled: bool) -> Any:
    if not enabled:
        return None
    try:
        return caption.make_client()
    except ImportError:
        warn("WARNING: the [caption] extra is not installed — figure captioning skipped")
    except Exception as error:  # noqa: BLE001 — e.g. no credentials
        warn(f"WARNING: figure captioning skipped: {error}")
    return None


def command(args: argparse.Namespace) -> int:
    source: Path = args.input.expanduser().resolve()
    if not source.is_file():
        warn(f"ERROR: input file not found: {source}")
        return EXIT_USAGE
    if source.suffix.lower() not in SUPPORTED_EXTENSIONS:
        warn(f"ERROR: unsupported extension {source.suffix!r}; supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
        return EXIT_USAGE
    try:
        root = resolve_root(args.vault, source)
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    try:
        settings = vaultconf.load(root)
    except vaultconf.VaultConfigError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    images_policy = settings.images if settings else vaultconf.ImagesPolicy()
    min_px = args.min_px if args.min_px is not None else images_policy.min_px
    repeat_threshold = args.repeat_threshold if args.repeat_threshold is not None else images_policy.repeat_threshold
    output_dir = (args.output or root / "raw" / "converted").expanduser().resolve()
    images_dir = (args.images_dir or root / "raw" / "images").expanduser().resolve()
    output = output_dir / safe_filename(f"{source.stem}.md")
    if output.exists() and not args.force:
        emit({"status": "exists", "output": posix_relative(output, root),
              "hint": "already converted; pass --force to replace it (the old file goes to the vault trash)"})
        return EXIT_NEEDS_HUMAN

    try:
        md, figures, pages, tables = run_docling(source)
    except ImportError:
        return missing_extra("docling", "docling")
    except Exception as error:  # noqa: BLE001 — docling raises many types
        warn(f"ERROR: docling conversion failed: {error}")
        return 1

    md = number_placeholders(strip_column_artifacts(fix_unicode_math_escapes(md)))
    metadata = extract_document_metadata(md)
    warnings: list[str] = []
    if (placeholders := count_image_placeholders(md)) != len(figures):
        warnings.append(f"{placeholders} image placeholders but {len(figures)} pictures; links follow document order")
    results = classify_figures(figures, min_px, repeat_threshold)
    stored = store_figures(figures, results, images_dir, args.dry_run)

    captions: dict[int, tuple[Optional[str], str]] = {}
    client = _caption_client(args.caption and not args.dry_run and bool(stored))
    model = caption.caption_model(args.caption_model, settings.caption_model if settings else None)
    if client is not None:
        captions = caption_figures(md, results, images_dir, metadata["title"], model, client)

    md = annotate_placeholders(md, results, captions, posix_relative(images_dir, output_dir))
    trashed = None
    if not args.dry_run:
        if output.exists():
            trashed = posix_relative(trash(root, output), root)
        write_text_atomic(output, md)

    def image_of(result: FigureResult) -> Optional[str]:
        return posix_relative(images_dir / result.file_name, root) if result.file_name else None

    manifest: dict[str, Any] = {
        "status": "dry_run" if args.dry_run else "converted",
        "output": posix_relative(output, root),
        "pages": pages,
        "tables": tables,
        "figures": len(figures),
        "formulas": count_formula_placeholders(md),
        "metadata": metadata,
        "images": [posix_relative(path, root) for path in stored],
        "figures_detail": [
            {"fig": f"fig-{r.number:03d}", "status": r.status, "image": image_of(r), "width": r.width, "height": r.height,
             **({"reason": r.reason} if r.reason else {})}
            for r in results
        ],
        "skipped": sum(r.status == "skipped" for r in results),
    }
    if captions:
        manifest["caption_model"] = model
        manifest["figure_captions"] = [
            {"fig": f"fig-{number:03d}", "doc_label": label, "caption": text, "image": image_of(next(r for r in results if r.number == number))}
            for number, (label, text) in sorted(captions.items())
        ]
    if trashed:
        manifest["trashed"] = [trashed]
    if warnings:
        manifest["warnings"] = warnings
    emit(manifest)
    return EXIT_OK
