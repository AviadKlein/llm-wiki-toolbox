# llm-wiki-toolbox

One installable tool, `llm-wiki`, for markdown wikis that an LLM agent maintains (Claude Code,
Cursor, …). A vault is a folder with `SCHEMA.md` (procedures) and `kinds.py` (page kinds).

## Install

```bash
# base: frontmatter, traces, prep images, assets, images, gmail
uv tool install 'llm-wiki-toolbox @ git+ssh://git@github-personal/<account>/llm-wiki-toolbox.git@v0.2.1'
# with document conversion (docling) and figure captioning (anthropic)
uv tool install 'llm-wiki-toolbox[all] @ git+ssh://git@github-personal/<account>/llm-wiki-toolbox.git@v0.2.1'
```

Extras: `[docling]` for `prep convert`, `[caption]` for figure captions, `[all]` for both.

## Commands

| Command | What it does |
|---|---|
| `llm-wiki fm kinds / spec / tree / schema / set / patch / check / format` | typed page frontmatter (the only writer of frontmatter) |
| `llm-wiki trace hook / list / show / schema / validate` | `/wiki-query` trace log (`queries.jsonl`), fed by agent hooks |
| `llm-wiki prep images NOTE.md` | collect a note's images (Obsidian pastes, relative, absolute, Windows paths) into `raw/images/` and relink them |
| `llm-wiki prep convert FILE` | pdf/docx/pptx/… → markdown; images stored once by content hash, decorations skipped, links inline |
| `llm-wiki assets status` | uncommitted `raw/assets` files: ingested vs pending |
| `llm-wiki images status [--trash]` | image count, duplicates, unreferenced images (optionally to the trash) |
| `llm-wiki gmail …` | Gmail add-on: ledger + Gemini-notes assets, fed by the Gmail/Drive MCP connectors |

Every command has `--help`. Commands that take `--vault` otherwise use `$LLM_WIKI_VAULT`, then walk
up from the file or the current folder.

## Design rules

- **Non-destructive.** Nothing is deleted. Files that must go are moved to
  `<vault>/.llm-wiki/trash/<timestamp>/`; edited notes have their original saved there first;
  existing output is never overwritten without `--force`.
- **Windows, macOS, Linux.** `pathlib` only; paths written into files are vault-relative POSIX;
  UTF-8 with `\n` line endings; atomic writes; Windows-safe file names; per-user folders under
  `%APPDATA%` / `%LOCALAPPDATA%` on Windows, XDG folders elsewhere.

See `AGENTS.md` for the vault contract and development notes.
