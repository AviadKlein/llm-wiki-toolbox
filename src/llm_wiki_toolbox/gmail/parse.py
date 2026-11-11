"""Pure text helpers: Gemini problem detection, Doc tab splitting, asset rendering, HTML screenshots."""
from __future__ import annotations

import base64
import html
import json
import re
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from llm_wiki_toolbox.fsops import safe_filename
from llm_wiki_toolbox.gmail.models import (
    ANCHOR_LENGTHS,
    EMBEDDED_IMAGE_PATTERN,
    FORBIDDEN_FILENAME_CHARACTERS,
    GEMINI_PROBLEM_PATTERNS,
    GEMINI_SUBJECT_PATTERN,
    IMAGE_MARKER_PATTERN,
    TAB_HEADINGS,
    TAB_KEYS,
    TRANSCRIPT_END_MARKER,
    EmailMessage,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def detect_gemini_problem(text: str) -> Optional[str]:
    """Return the sentence in which Gemini reports a problem with its notes, if any.

    Args:
        text: email body or Doc content.

    Returns:
        Optional[str]: the offending sentence (whitespace-normalised), or None.
    """
    flattened = " ".join(text.split())
    sentences = re.split(r"(?<=[.!?])\s+", flattened)
    hits = [
        sentence
        for sentence in sentences
        if GEMINI_SUBJECT_PATTERN.search(sentence)
        and any(re.search(pattern, sentence, re.IGNORECASE) for pattern in GEMINI_PROBLEM_PATTERNS)
    ]
    return hits[0] if hits else None


def count_image_references(content: str) -> int:
    """Count image markup / image links in Doc content (Obsidian, markdown, HTML, Google-hosted)."""
    return len(IMAGE_MARKER_PATTERN.findall(content))


def image_warning(count: int) -> str:
    return (
        f"Doc contains {count} image reference(s); images are not captured in this asset "
        "(read_file_content is text-only) — view them in the Doc via drive_url"
    )


def sanitize_filename(title: str) -> str:
    """Turn a Drive Doc title into the export-style filename used in raw/assets.

    ``"A: b - 2026/10/06 15:59 IDT - Notes by Gemini"`` →
    ``"A_ b - 2026_10_06 15_59 IDT - Notes by Gemini.md"``.
    """
    cleaned = FORBIDDEN_FILENAME_CHARACTERS.sub("_", title).strip()
    if not cleaned:
        raise ValueError(f"cannot build a filename from an empty title, got {title=}")
    return safe_filename(f"{cleaned}.md")


def normalize_tab_name(heading: str) -> str:
    """Strip markdown emphasis, emoji and mojibake from a tab heading; lowercase it."""
    return " ".join(re.sub(r"[^A-Za-z ]", " ", heading).split()).lower()


def split_tabs(content: str) -> Dict[str, str]:
    """Split ``read_file_content`` markdown into its Doc tabs.

    Tabs arrive as top-level ``# `` headings (``# **✍️ Quick notes**``,
    ``# 📖 Transcript*``…). Known tabs are mapped to ``quick_notes`` /
    ``full_notes`` / ``transcript``; unknown tabs are kept under their cleaned
    name so nothing is dropped.

    Returns:
        Dict[str, str]: tab key → tab body (verbatim, stripped of outer blank lines).
    """
    tabs: Dict[str, List[str]] = {}
    current: Optional[str] = None
    for line in content.splitlines():
        match line.startswith("# "), current:
            case True, _:
                name = normalize_tab_name(line[2:])
                current = TAB_KEYS.get(name, name.replace(" ", "_") or "untitled")
                tabs.setdefault(current, [])
            case False, None:
                if line.strip():
                    tabs.setdefault("preamble", []).append(line)
            case False, _:
                tabs[current].append(line)
    return {key: "\n".join(lines).strip() for key, lines in tabs.items()}


def parse_doc_datetime(title: str) -> Optional[str]:
    """Extract ``YYYY-MM-DD HH:MM TZ`` from a Gemini Doc title, if present."""
    match = re.search(r"(\d{4})/(\d{2})/(\d{2}) (\d{2}):(\d{2}) ([A-Z]{2,5})", title)
    return f"{match[1]}-{match[2]}-{match[3]} {match[4]}:{match[5]} {match[6]}" if match else None


def yaml_scalar(value: object) -> str:
    """Render a frontmatter scalar; JSON strings are valid YAML and escape safely."""
    return json.dumps(value, ensure_ascii=False)


def render_asset(email: EmailMessage, doc: Dict[str, str], file_id: str, tabs: Dict[str, str], warnings: List[str]) -> str:
    """Build the asset markdown: provenance frontmatter + one section per tab."""
    sections = {key: body for key, body in tabs.items() if key != "preamble"}
    if "quick_notes" not in sections and email.quick_notes:
        sections = {"quick_notes": email.quick_notes, **sections}
        warnings.append("Quick notes tab missing in Doc; copied from the Gemini email body")
    ordered = [key for key in TAB_HEADINGS if key in sections] + [k for k in sections if k not in TAB_HEADINGS]
    transcript = sections.get("transcript", "")
    image_count = count_image_references(doc["fileContent"])
    frontmatter = {
        "source": "gemini-notes",
        "meeting_title": email.meeting_title,
        "meeting_datetime": parse_doc_datetime(doc["title"]) or email.generated_at,
        "doc_title": doc["title"],
        "gmail_message_id": email.message_id,
        "gmail_thread_id": email.thread_id,
        "email_epoch": email.epoch,
        "drive_file_id": file_id,
        "drive_url": doc.get("viewUrl", ""),
        "gmail_url": f"https://mail.google.com/mail/u/0/#all/{email.message_id}",
        "fetched": utc_now(),
        "tabs": ordered,
        "transcript_complete": TRANSCRIPT_END_MARKER in transcript,
        "image_references": image_count,
        "has_images": image_count > 0,
        "gemini_warnings": warnings,
    }
    header = "\n".join(f"{key}: {yaml_scalar(value)}" for key, value in frontmatter.items())
    body = "\n\n".join(f"# {TAB_HEADINGS.get(key, key.replace('_', ' ').title())}\n\n{sections[key]}" for key in ordered)
    return f"---\n{header}\n---\n\n{body}\n"


def html_to_text(fragment: str) -> str:
    """Strip tags and entities from an HTML fragment; collapse whitespace."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def normalize_for_anchor(text: str) -> str:
    """Normalise markdown or plain text to lowercase alphanumerics so HTML-derived anchors match.

    Markdown link targets are dropped first (``[00:12:01](?tab=…)`` → ``00:12:01``); then all
    punctuation and whitespace go, since HTML span boundaries and markdown emphasis differ.
    """
    without_link_targets = re.sub(r"\]\([^)]*\)", "]", text)
    return re.sub(r"[^0-9a-z]", "", without_link_targets.lower())


def extract_embedded_images(page: str) -> List[Tuple[str, bytes, str]]:
    """Return ``(extension, bytes, preceding_text)`` for every data-URI image in an exported Doc.

    The preceding text (tags stripped) is what the image follows in the Doc, used to place the
    image next to the same paragraph in the markdown asset.
    """
    images: List[Tuple[str, bytes, str]] = []
    previous_end = 0
    for match in EMBEDDED_IMAGE_PATTERN.finditer(page):
        extension = {"jpeg": "jpg", "svg+xml": "svg"}.get(match.group(1).lower(), match.group(1).lower())
        preceding = html_to_text(page[max(previous_end, match.start() - 4000) : match.start()])
        images.append((extension, base64.b64decode(match.group(2)), preceding))
        previous_end = match.end()
    return images


def place_image_links(body_lines: List[str], links: List[Tuple[str, str]]) -> Tuple[List[str], int]:
    """Insert each ``(link, preceding_text)`` after the first line (searching forward) that ends its anchor.

    Returns the new lines and how many links could not be placed (those go to a trailing section).
    """
    normalized = [normalize_for_anchor(line) for line in body_lines]
    insert_after: Dict[int, List[str]] = {}
    unplaced: List[str] = []
    cursor = 0
    for link, preceding in links:
        anchor_text = normalize_for_anchor(preceding)
        candidates = [anchor_text[-length:] for length in ANCHOR_LENGTHS if len(anchor_text) >= length]
        position = next(
            (
                index
                for candidate in candidates
                for index in range(cursor, len(normalized))
                if candidate and candidate in normalized[index]
            ),
            None,
        )
        match position:
            case None:
                unplaced.append(link)
            case _:
                insert_after.setdefault(position, []).append(link)
                cursor = position
    lines: List[str] = []
    for index, line in enumerate(body_lines):
        lines.append(line)
        lines.extend(f"\n{link}\n" for link in insert_after.get(index, []))
    if unplaced:
        lines.extend(["", "# Screenshots (position not matched)", ""] + [f"{link}\n" for link in unplaced])
    return lines, len(unplaced)


def set_frontmatter_fields(text: str, updates: Dict[str, object]) -> str:
    """Replace or append flat frontmatter keys (values rendered as JSON scalars)."""
    _, header, body = text.split("---\n", 2)
    fields = [line for line in header.splitlines() if line.partition(":")[0] not in updates]
    fields.extend(f"{key}: {yaml_scalar(value)}" for key, value in updates.items())
    return "---\n" + "\n".join(fields) + "\n---\n" + body
