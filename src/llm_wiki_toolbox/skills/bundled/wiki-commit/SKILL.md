---
name: wiki-commit
description: Stage and commit the work done in a wiki vault since the last commit — ingested assets, the pages they produced, syntheses, index.md, log.md — with a structured message built from log.md, pausing for the human's go-ahead before git add, git commit and git push. Never commits an asset that has not been ingested yet and never writes generic messages like "update wiki". Use for every commit in a wiki vault.
---

# wiki-commit

Use this for every commit in a vault. Build the changeset and message from git and `log.md`, never
from memory. Three **gates**: get the human's explicit go-ahead before `git add`, before
`git commit`, and before `git push`.

`<v>/` below is the vault folder relative to the git root — empty when the vault *is* the repo
(`git rev-parse --show-prefix` from the vault root prints it).

## The changeset

Everything produced since the last commit:

1. **Ingested assets** — `<v>/raw/assets/**` files a page cites (see below).
2. **Pages** — `<v>/pages/**` created or changed.
3. **Syntheses** — `<v>/syntheses/**` created or changed.
4. **Generated / ledger files** when changed — `<v>/index.md`, `<v>/log.md`, `<v>/model-errata.md`,
   `<v>/queries.jsonl`, `<v>/raw/converted/**`, `<v>/raw/images/**`, `<v>/raw/assets/automated/_ledger*.json`.
5. **Toolbox files** when changed — `<v>/.llm-wiki/vault.toml`, `<v>/.llm-wiki/skills.lock`, the
   installed skills under `.claude/skills/` and `.cursor/skills/` (commit these as a separate
   `chore:` commit).

### Ingested vs pending assets

```bash
llm-wiki assets status --json      # {"ingested": [...], "pending": [...]}  (raw/assets-relative)
```

- **ingested** → include.
- **pending** (no page cites it yet) → **never stage it**. Leave it in the working tree and tell the
  human it was skipped. If one is already staged, unstage it and warn.

Which `raw/` file types belong in git at all is the vault's choice (`.gitignore`, Git LFS); do not
force-add ignored files.

## Procedure

```
Commit progress:
- [ ] 1. Read git state and the new log.md entries
- [ ] 2. Check the vault
- [ ] 3. Build the changeset
- [ ] 4. GATE → git add (explicit paths)
- [ ] 5. Compose the message
- [ ] 6. GATE → git commit
- [ ] 7. GATE → publish: `llm-wiki sync` (shared vault) or `git push`
```

1. **State**: `git status --porcelain`; `git diff HEAD -- <v>/log.md` (the `## [` entries added
   since the last commit name the operations and list `source:` / `touched:` pages);
   `git log -1 --format=%H`.
2. **Check**: `llm-wiki fm check --all` (zero errors) and `llm-wiki index build --check` (exit 0).
   If the index is stale, run `llm-wiki index build` and include `index.md`. Do not commit a vault
   that fails these; report and stop.
3. **Changeset**: classify every changed path per the list above. Anything else (code, notes outside
   the vault, editor files) → exclude unless the human asks. Show two lists: **To stage** and
   **Skipped (pending ingestion)**.
4. **GATE — add**: stage only the explicit paths (quote paths with spaces). Never `git add -A` /
   `git add .`. Re-run `git status` and confirm no pending asset slipped in.
5. **Message**: see below. Titles come from the log entries — never invented.
6. **GATE — commit**: show the message and the staged files; on approval commit with the message in
   a here-doc or a message file. If a pre-commit hook fails, fix the cause and make a **new**
   commit; never `--no-verify`.
7. **GATE — publish**: on approval, in a vault with a remote run `llm-wiki sync` — it pulls with
   rebase (others' work merges in), rebuilds the index, checks, then pushes; follow the `wiki-sync`
   skill if it reports conflicts. Without a remote, `git push` where applicable. Never force-push.
   Declined → the commit stays local.

## Message format

Subject: `<op>: <title>` — `<op>` is the log op (`ingest`, `query`, `meeting`, `decision`, `lint`,
`errata`, `errata-remediate`, `sync`, `chore`, …); `<title>` the log entry's subject. Several
entries → comma-separated titles up to ~72 characters, else `ingest: N sources` or `N operations`.

Body — every file, grouped (omit empty groups):

```
Assets:    raw/assets/<file>
New pages: pages/source/foo.md, pages/project/bar.md
Syntheses: syntheses/<slug>.md
Updated:   pages/person/qux.md, index.md, log.md
```

Example:

```
ingest: Quarterly planning notes

Assets:    raw/assets/2026-07-01 Quarterly planning.md
New pages: pages/source/quarterly-planning-2026-07-01.md, pages/decision/freeze-scope-for-q3.md
Updated:   pages/project/data-platform.md, pages/person/jane-doe.md, index.md, log.md
```

Structural edits with no log entry: `chore: <what changed>`.

## Rules

- Pause at all three gates (add, commit, publish).
- Never stage a pending asset; explicit paths only.
- No vague subjects (`update wiki`, `misc`).
- Never force-push, never `--no-verify`.
