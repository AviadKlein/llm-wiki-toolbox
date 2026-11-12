# llm-wiki-toolbox

One installable tool, `llm-wiki`, for markdown wikis that an LLM agent maintains (Claude Code,
Cursor, …). A vault is a folder with `SCHEMA.md` (procedures) and `kinds.py` (page kinds).

## Install

```bash
# base: frontmatter, traces, prep images, assets, images, gmail
uv tool install 'llm-wiki-toolbox @ git+ssh://git@github-personal/<account>/llm-wiki-toolbox.git@v0.3.0'
# with document conversion (docling) and figure captioning (anthropic)
uv tool install 'llm-wiki-toolbox[all] @ git+ssh://git@github-personal/<account>/llm-wiki-toolbox.git@v0.3.0'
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
| `llm-wiki index build [--check]` / `index migrate` | generate `index.md` from page frontmatter (`summary` + each kind's `index_fields`); one-time migration from a hand-written index |
| `llm-wiki log append --op … --title … --item k=v` | append an attributed entry (`by:` git user) to `log.md` |
| `llm-wiki fm dirs [--create]` | page folders vs `kinds.py`: missing, unowned, case clashes |
| `llm-wiki vaults list / add / remove / show` | vaults on this machine; names work as `--vault NAME` |
| `llm-wiki skills list / install / status / update / uninstall` | the bundled agent skills, installed into `.claude/skills/` and `.cursor/skills/` |

## Bundled skills

| Skill | Scope | What for |
|---|---|---|
| `wiki-ingest` | vault | turn a source into a source page + related pages |
| `wiki-prep` | vault | `prep images` / `prep convert` before an ingest |
| `wiki-commit` | vault | gated, structured commits of ingested work |
| `wiki-errata` | vault | record model mistakes; propagate fixes on approval |
| `wiki-design` | vault | interview the owner and shape `kinds.py` / `SCHEMA.md` |
| `wiki-query` | user | answer questions from any project (finds the vault via `vaults show`) |
| `wiki-gmail-sync` | vault, add-on `gmail` | Gmail/Drive → wiki capture (`skills install --with gmail`) |

```bash
cd <vault> && llm-wiki skills install            # vault skills, both agents
llm-wiki skills install wiki-query               # user-level, into your home
llm-wiki skills status                           # current / outdated / modified / missing
llm-wiki skills update                           # after upgrading the toolbox
```

Installed copies are stamped with `llm_wiki_version` and tracked in a lock file; a copy you edited
is never overwritten without `--force` (the old file goes to the trash).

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
