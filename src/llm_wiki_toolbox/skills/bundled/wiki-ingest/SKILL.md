---
name: wiki-ingest
description: Ingest a new source into an LLM-maintained wiki vault. Use when the human says "ingest this", "process this source", "add this to the wiki", or drops a file into the vault's raw/ folder. Also ingests Gmail emails/threads and Google Drive documents as "linked sources" — cited by a titled, re-fetchable link rather than copied into raw/. Vault-agnostic: each vault's SCHEMA.md and kinds.py (via the llm-wiki CLI) define its rules and page kinds.
---

# wiki-ingest

The universal **ingest** procedure. The vault's own `SCHEMA.md` and `kinds.py` (read through the
`llm-wiki` CLI) always win over this skill where they disagree.

## Preconditions

1. Find the **vault root**: the folder holding `SCHEMA.md` and `kinds.py`. Run commands from inside
   it, or pass `--vault <root or registered name>`. All paths below are vault-relative.
2. **Read `SCHEMA.md` in full** — especially its naming, linking and vault-specific sections
   (confidentiality, extra ops).
3. **Learn the page kinds from the CLI only:** `llm-wiki fm kinds`. Before writing a page of a kind:
   `llm-wiki fm spec <kind>` (fields, filename rule, body sections, index line). No `kinds.py` yet →
   stop and suggest the `wiki-design` skill.
4. **Shared vault?** If the repository has a remote, run `llm-wiki sync --pull-only` first, so you
   build on everyone's latest pages (conflicts → the `wiki-sync` skill).
5. Determine the **source mode**:
   - **File source** (default): a file the human placed under `raw/`. Confirm it exists. If the
     human pasted text, ask them to drop it into `raw/` first — never write to `raw/` yourself.
   - **Linked source**: a Gmail email/thread or a Google Drive file ingested *in place* — nothing is
     copied into `raw/`. Read `references/linked-sources.md` before continuing. Needs the Gmail /
     Google Drive connectors in the session.

## Hard rules

- Never write to `raw/`. The only sanctioned writers are `llm-wiki prep …` (images and converted
  documents) and `llm-wiki gmail …` (Gemini meeting notes in `raw/assets/automated/`).
- Never edit `SCHEMA.md` or `kinds.py` without the human's explicit approval.
- Every page cites its sources in `sources:` (a `raw/` path, a page path, or a titled link
  `[title](url)` for a linked source).
- Never write or edit a page's `---` frontmatter block by hand. Write the **body** with your editor
  tool, then `llm-wiki fm set <page>` (new page / full replace; JSON of content fields on stdin) or
  `llm-wiki fm patch <page>` (`{"set": {...}, "add": {field: [...]}, "remove": {field: [...]}}`).
  `id`, `vault`, `kind`, `created`, `updated` are tool-managed; never put them in a payload. A
  refused write changes nothing — fix the payload and retry.
- Every created or updated page gets a one-line `summary` (prose only; the kind's `index_fields`
  are shown in the index automatically).
- Never edit `index.md` or `log.md` by hand: `llm-wiki index build` and `llm-wiki log append`.
- A human correcting a factual/model error (not steering the ingest) → the `wiki-errata` skill.

## Procedure

```
Ingest progress:
- [ ] 0. Prep the source (llm-wiki prep)
- [ ] 1. Read the source
- [ ] 2. Discuss key takeaways with the human — and wait
- [ ] 3. Create or update the source page
- [ ] 4. Create or update related pages
- [ ] 5. Check, rebuild the index, append the log
- [ ] 6. Report to the human
```

### Step 0: Prep (run the `wiki-prep` skill)

- `.md` file → `llm-wiki prep images <file.md>` (collects pasted images into `raw/images/`).
- `.pdf .docx .pptx .xlsx .html .xhtml .epub .odt .ods .odp` → `llm-wiki prep convert <file>`;
  keep its JSON manifest (stdout).
- anything else → skip to Step 1.
- Linked Drive binary → see `references/linked-sources.md` (converted in a scratch folder).

Exit codes and what to do are in the `wiki-prep` skill. Stop on any non-zero exit and report.

### Step 1: Read the source

- Converted document → read `manifest.output` (the converted `.md`), not the binary. Kept figures are
  linked inline as `![fig-NNN](<../images/<hash>.png>)` followed by `<!-- image fig-NNN …: caption -->`;
  open the images that matter (charts, tables, slides) — they often carry the numbers. Figures listed
  as `skipped` (decorations: logos, icons) need no attention.
- File source → read the file in `raw/`, in full at least once, however long.
- Linked source → `references/linked-sources.md`.

### Step 2: Key takeaways — pause

Give the human 3–10 bullet takeaways and **wait**. They may steer emphasis or veto pages. Never skip
this step.

### Step 3: The `source` page

One `source` page per source: `pages/source/<slug>.md` (folder and filename rule from
`llm-wiki fm spec source`). Body: what it is, who it's by, key claims, a "Notes" section with your
observations. Then `llm-wiki fm set` with `title`, `summary`, `aliases`, `tags`,
`sources: ["raw/<path>"]` (plus figure paths you relied on), `links: []`, and the kind's own fields.
Re-ingest of a known source → update the existing page (`fm patch`), never a duplicate.

### Step 4: Related pages

Walk the source for mentions of **every** kind the vault declares (`llm-wiki fm kinds` — never from
memory). Use the kind guide's *use when / not when* and respect the hierarchy it prints (a child
names its parent in frontmatter; the parent lists the child in the named body section).

- Existing page → integrate the new information into the body (additive; respect human edits), then
  `llm-wiki fm patch <page>` with `{"add": {"sources": [...], "links": [...]}}` and a refreshed
  `summary` if it changed.
- New page warranted (a named, recurring thing — not a passing mention) → write the body, then
  `llm-wiki fm set` per `fm spec <kind>`.
- Unsure → ask the human.

Keep `links:` as a structured mirror of the body's wiki links, as vault-relative paths
(`pages/concept/foo.md`).

### Step 5: Check, index, log

```bash
llm-wiki fm check <every touched page>        # zero errors
llm-wiki index build
llm-wiki log append --op ingest --title "<source title>" \
  --item source=pages/source/<slug>.md --item touched="<page>, <page>, …"
```

Long or quote-heavy values: `llm-wiki log append --stdin` with
`{"op": "ingest", "title": "…", "items": [["source", "…"], ["touched", "…"]]}`.

### Step 6: Report

Tell the human: the source page, the pages created/updated, what their steering in Step 2 changed,
and open questions worth a follow-up source. For a file source, `llm-wiki assets status` should now
list it as *ingested*. Suggest `wiki-commit` (which ends with `llm-wiki sync` in a shared vault).

## Worked example

The human drops `raw/assets/some-article.md` and says "ingest this".

1. `llm-wiki prep images raw/assets/some-article.md` → `nothing_to_do`.
2. Read it; post 5 takeaways; the human says "skip the history part".
3. Write `pages/source/some-article.md`'s body, then
   `llm-wiki fm set pages/source/some-article.md` with `{"title": "Some Article", "summary": "Argues X
   by comparing Y and Z.", "source_type": "article", "sources": ["raw/assets/some-article.md"], …}`.
4. `pages/concept/that-tool.md` exists → body updated, `fm patch` with
   `{"add": {"sources": ["pages/source/some-article.md"], "links": ["pages/source/some-article.md"]}}`.
   The new idea gets `pages/concept/the-new-idea.md` via `fm set`.
5. `llm-wiki fm check` on the three pages; `llm-wiki index build`;
   `llm-wiki log append --op ingest --title "Some Article" --item source=pages/source/some-article.md
   --item touched="pages/concept/that-tool.md, pages/concept/the-new-idea.md"`.
6. Report.

## Anti-patterns

- Skipping Step 2. Ingest without steering becomes noisy autosummarisation.
- A page for every passing mention.
- Absolute paths or `[[wikilinks]]` in `links:`.
- Hand-editing frontmatter, `index.md` or `log.md`.
- Choosing a kind from memory or folder names instead of `llm-wiki fm kinds`.
- Writing to `raw/`, or copying an email / Drive file into `raw/` "to have a local copy".
- Editing `SCHEMA.md` mid-ingest; propose the change instead.
