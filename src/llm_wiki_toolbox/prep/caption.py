"""Vision captions for figures extracted by ``prep convert`` (needs the ``[caption]`` extra).

The prompt combines the document title, the markdown around the figure (for slide decks the
section heading is the de-facto caption), an explicit ``Figure N`` label when one is found
nearby, and sentences elsewhere in the document that refer to that figure.
"""
from __future__ import annotations

import base64
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

CAPTION_MODEL_ENV = "LLM_WIKI_CAPTION_MODEL"
DEFAULT_CAPTION_MODEL = "claude-haiku-5-5"
CAPTION_MAX_TOKENS = 1024

PLACEHOLDER_RE = re.compile(r"<!-- image fig-(\d+) -->")
_DOC_CAPTION_RE = re.compile(r"(?i)^(?:figure|fig\.?)\s+(\d+[a-z]?)\s*[:\-–—.]", re.MULTILINE)
_CROSS_REF_RE = re.compile(r"(?i)\b(?:figure|fig\.?)\s+(\d+[a-z]?)\b")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_CONTEXT_WINDOW = 8  # lines before and after each placeholder (vision prompt)
_CAPTION_WINDOW = 3  # tighter window for explicit "Figure N:" detection


@dataclass
class FigureContext:
    """Text around one figure placeholder, used to build its caption prompt.

    Attributes:
        number: 1-based figure number (``fig-NNN`` in the placeholder).
        doc_num: Document-internal figure number from an explicit ``Figure N:`` line, or None.
        doc_label: That label as written (``"Figure 3"``), or None.
        context_lines: Non-empty lines within ±8 lines of the placeholder.
        cross_refs: Sentences elsewhere in the document that mention ``doc_label``.
    """

    number: int
    doc_num: Optional[int]
    doc_label: Optional[str]
    context_lines: list[str] = field(default_factory=list)
    cross_refs: list[str] = field(default_factory=list)


def caption_model(explicit: Optional[str] = None, configured: Optional[str] = None) -> str:
    """The model to caption with: ``--caption-model``, ``$LLM_WIKI_CAPTION_MODEL``, the vault's ``caption_model``, the default."""
    return explicit or os.environ.get(CAPTION_MODEL_ENV) or configured or DEFAULT_CAPTION_MODEL


def _sentences_mentioning(label_number: str, md: str) -> list[str]:
    pattern = re.compile(rf"(?i)\b(?:figure|fig\.?)\s+{re.escape(label_number)}\b")
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(md.replace("\n", " ")) if pattern.search(s)]


def extract_figure_context(md: str) -> list[FigureContext]:
    """Build a ``FigureContext`` for every ``<!-- image fig-NNN -->`` placeholder in ``md``."""
    lines = md.splitlines()
    total = len(lines)
    positions = [
        (index, int(match.group(1)))
        for index, line in enumerate(lines)
        if (match := PLACEHOLDER_RE.fullmatch(line.strip()))
    ]
    references: dict[str, list[str]] = {}
    for match in _CROSS_REF_RE.finditer(md):
        references.setdefault(match.group(1), _sentences_mentioning(match.group(1), md))

    contexts = []
    for index, number in positions:
        window = [
            line
            for line in lines[max(0, index - _CONTEXT_WINDOW) : min(total, index + _CONTEXT_WINDOW + 1)]
            if line.strip() and not PLACEHOLDER_RE.fullmatch(line.strip())
        ]
        doc_num: Optional[int] = None
        doc_label: Optional[str] = None
        for line in lines[max(0, index - _CAPTION_WINDOW) : min(total, index + _CAPTION_WINDOW + 1)]:
            if match := _DOC_CAPTION_RE.match(line.strip()):
                raw = match.group(1)
                doc_label = f"Figure {raw}"
                doc_num = int(raw) if raw.isdigit() else None
                break
        cross_refs = []
        if doc_label is not None:
            key = str(doc_num) if doc_num is not None else doc_label.split()[-1]
            cross_refs = [s for s in references.get(key, []) if PLACEHOLDER_RE.search(s) is None]
        contexts.append(FigureContext(number, doc_num, doc_label, window, cross_refs))
    return contexts


def build_prompt(context: FigureContext, doc_title: Optional[str]) -> str:
    """The text half of the caption request."""
    parts = []
    if doc_title:
        parts.append(f'Document: "{doc_title}"')
    if context.doc_label:
        parts.append(f"Document figure label: {context.doc_label}")
    block = "\n".join(context.context_lines) if context.context_lines else "(no surrounding text)"
    parts.append(f"Section context (text surrounding this figure):\n{block}")
    if context.cross_refs:
        parts.append("Cross-references to this figure elsewhere in the document:\n" + "\n".join(f"- {s}" for s in context.cross_refs[:5]))
    parts.append(
        "Describe what this figure shows in 2-3 sentences. Focus on the chart or diagram type, "
        "the variables/axes shown, and the key finding or pattern visible. Reply with the description only."
    )
    return "\n\n".join(parts)


def make_client() -> Any:
    """An Anthropic client (raises ``ImportError`` without the ``[caption]`` extra)."""
    import anthropic

    return anthropic.Anthropic()


def caption_image(png: Path, context: FigureContext, doc_title: Optional[str], client: Any, model: str) -> str:
    """Return a 2-3 sentence description of the PNG at ``png``.

    Raises:
        ValueError: when the response holds no text (e.g. ``stop_reason == "refusal"``).
    """
    data = base64.standard_b64encode(png.read_bytes()).decode("ascii")
    response = client.messages.create(
        model=model,
        max_tokens=CAPTION_MAX_TOKENS,
        output_config={"effort": "low"},
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
                    {"type": "text", "text": build_prompt(context, doc_title)},
                ],
            }
        ],
    )
    text = " ".join(block.text for block in response.content if block.type == "text").strip()
    if not text:
        raise ValueError(f"no caption text for {png.name}, stop_reason={response.stop_reason!r}")
    return " ".join(text.split())
