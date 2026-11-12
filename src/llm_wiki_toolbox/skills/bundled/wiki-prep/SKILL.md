---
name: wiki-prep
description: Pre-ingest preparation for wiki vaults. For a .md source, collects pasted images (Obsidian ![[…]], relative, absolute, Windows paths) into raw/images/ and relinks them. For PDF, DOCX, PPTX, XLSX, HTML, EPUB and similar, converts the file to markdown with docling. Run before wiki-ingest reads the source. All of it is done by `llm-wiki prep` — never by hand.
---

# wiki-prep

Run before `wiki-ingest` reads a source. Two commands; never imitate them by hand.

| Source | Command |
|---|---|
| `.md` | `llm-wiki prep images <file.md>` |
| `.pdf .docx .pptx .xlsx .html .xhtml .epub .odt .ods .odp` | `llm-wiki prep convert <file>` |
| anything else | nothing — read it as-is |

Linked Drive binaries are converted in a scratch folder (see wiki-ingest
`references/linked-sources.md`); Gmail bodies need no prep.

Both commands are **non-destructive**: nothing is deleted; replaced or moved-away originals go to
`<vault>/.llm-wiki/trash/<timestamp>/`.

## `llm-wiki prep images <file.md> [--dry-run]`

Finds every image the note references and puts it in `raw/images/`, rewriting the reference to a
CommonMark link `![alt](<../images/name.png>)`. It understands `![[name.png]]` and `![[name.png|300]]`
(Obsidian's pasted images, which land at the vault root unless Obsidian's attachment folder is set),
relative and `%20`-encoded paths, vault-rooted `/x.png`, absolute paths including `C:\…` and
`file:///…`, and `<img src>`. Remote images are left alone.

- An image inside the vault that no other note uses is **moved**; otherwise it is **copied**.
- A name clash with different content gets a hash suffix; nothing is overwritten.
- The note's original text is saved to the trash before it is rewritten.

| Exit | Meaning | Do |
|---|---|---|
| 0 | done, or nothing to do | continue |
| 1 | a reference is missing or ambiguous — **nothing was changed** | show the `references` with `missing`/`ambiguous` (and `candidates`) to the human; stop |
| 2 | usage error (not an existing `.md`) | fix the path |
| 3 | not inside a vault | pass `--vault` |

Report in one line: how many images were moved/copied/reused, or "nothing to do".

## `llm-wiki prep convert <file> [--output DIR] [--images-dir DIR] [--no-caption] [--force] [--dry-run]`

Converts with docling into `raw/converted/<name>.md` (default) and prints a JSON manifest.

What the converted file looks like:
- tables kept; unicode math repaired; column-bleed lines removed;
- each **kept** figure is linked where it appeared, followed by its placeholder comment:
  ```markdown
  ![fig-003](<../images/0a1b2c3d4e5f.png>)
  <!-- image fig-003 [Figure 3]: Bar chart of … -->
  ```
  The caption is present when captioning ran (`[caption]` extra installed and an Anthropic API key
  available); otherwise the comment is bare;
- **skipped** figures (decorations: smaller than 64 px, or repeated ≥ 3 times in the document, e.g. a
  logo on every slide) leave `<!-- image fig-007 skipped: decoration: … -->`;
- formulas docling could not decode: `<!-- formula-not-decoded N -->`.

Images are stored once per content (`raw/images/<sha12>.png`), so a re-conversion or a second deck
with the same chart adds nothing.

Manifest (stdout), paths vault-relative:

```json
{"status": "converted", "output": "raw/converted/<name>.md",
 "pages": 12, "tables": 4, "figures": 30, "skipped": 26, "formulas": 1,
 "metadata": {"title": "…", "date": "…"},
 "images": ["raw/images/<sha12>.png", …],
 "figures_detail": [{"fig": "fig-001", "status": "kept|skipped|missing", "image": "…", "width": 800, "height": 450, "reason": "…"}],
 "figure_captions": [{"fig": "fig-003", "doc_label": "Figure 3", "caption": "…", "image": "…"}],
 "caption_model": "…", "warnings": ["…"]}
```

| Exit | Meaning | Do |
|---|---|---|
| 0 | converted | keep the manifest; wiki-ingest reads `output` |
| 1 | docling failed | report stderr; stop |
| 2 | usage error (missing file, unsupported extension) | fix and retry |
| 3 | environment: docling not installed (`[docling]` extra), or not inside a vault | show the install hint; stop |
| 4 | already converted (`status: exists`) | read the existing `output`; re-convert with `--force` only if the human asks (the old file goes to the trash) |

Report in one line, e.g.
`converted report.pdf → raw/converted/report.md (12 pages, 4 tables, 4 of 30 figures kept, title "…")`.

The source pages you write still cite the **original** file (`raw/assets/report.pdf`), plus any
figure you relied on (`raw/images/<sha12>.png`).
