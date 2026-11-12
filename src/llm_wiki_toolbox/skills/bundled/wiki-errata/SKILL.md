---
name: wiki-errata
description: Records LLM mistakes in a vault-root model-errata.md ledger and appends errata entries to log.md. Use only when the human explicitly invokes wiki-errata, says "record errata", "log this mistake", or asks to infer a mistake from git diff. Propagation analysis across pages/ and syntheses/ runs only with explicit human approval.
disable-model-invocation: true
---

# wiki-errata

Records factual or interpretive mistakes introduced by `wiki-ingest`, query, or other LLM wiki operations. The human spots errors; the agent records them — it does **not** fix pages during recording.

**Do not invoke implicitly.** Only run when the human explicitly asks (e.g. "wiki-errata", "record errata", "log this mistake", "infer the mistake from git diff").

## Preconditions

1. Identify the **vault root** — the folder holding `SCHEMA.md` and `kinds.py`. Paths below are vault-relative.
2. **Read the vault's `SCHEMA.md` in full**, especially any errata rules and the log format.
3. Read `model-errata.md`. If it is missing, create it with the single line `# Model errata` (it is the
   one vault file this skill creates).

## Hard rules

- **Record atomically:** every record updates **both** `model-errata.md` and `log.md` (via `llm-wiki log append`) in the same step. Recording without a log entry is invalid.
- **Never auto-analyze or auto-fix.** Propagation (Phase B) runs only after explicit human approval.
- **Never write to `raw/`** or modify `SCHEMA.md` without explicit human approval.
- **Never edit `pages/` or `syntheses/`** during Phase A (record), except to read for context.
- **Do not run `llm-wiki index build`** for a record-only errata operation (no page changed).
- Never hand-edit `log.md`; append with `llm-wiki log append`.

---

## Phase A — Record (default; always stops here)

```
Errata progress:
- [ ] 1. Read vault SCHEMA.md + model-errata.md
- [ ] 2. Gather discovery input (human text and/or git diff)
- [ ] 3. Draft entry; confirm with human
- [ ] 4. Append to model-errata.md AND `llm-wiki log append --op errata …`
- [ ] 5. Ask: "Run propagation analysis?" — STOP unless yes
```

### Discovery inputs (priority order)

1. **Human-supplied** — wrong claim, correct claim, optional affected paths / raw sources.
2. **`git diff` inference** — approved read-only commands only:
   - `git diff`, `git diff --staged`, `git diff HEAD -- <paths>`
   - `git status --porcelain`
   - `git log -1 --format=…`, `git show` (when human points to a commit)
   - **Not** `git add`, `commit`, `checkout`, `restore`, `reset` during record phase.
3. **Combined** — human edit + verbal explanation.

From diff, infer `erroneous` (removed/changed text) and `correct` (added text). If ambiguous, ask before writing.

### Link to originating op

Grep `log.md` for `ingest |` / `query |` / `meeting |` subjects matching the source or affected page. Copy into `origin_ref`. If multiple candidates, ask the human.

### ID allocation

Scan existing `id: err-` lines in `model-errata.md`. Format: `err-YYYY-MM-DD-NNN` where `NNN` increments per calendar day (001, 002, …).

### model-errata.md entry format

Each entry = one H2 + one fenced YAML block + optional `### Notes` prose.

**H2:** `## [YYYY-MM-DD] <id> | <short-slug>`

**YAML fields:**

```yaml
id: err-YYYY-MM-DD-NNN
recorded: YYYY-MM-DD
status: open                     # open | remediated | wont_fix
origin_op: ingest                # ingest | query | meeting | decision | lint | unknown
origin_ref:                      # optional — ties to log.md
  date: YYYY-MM-DD
  subject: "<log subject line>"
  log_excerpt: "ingest | Quarterly planning notes"
sources: []                      # raw/ paths and/or pages/source/*.md
affected: []                     # where mistake was first noticed (may be empty)
erroneous: "<what the wiki wrongly states or implies>"
correct: "<what should be stated instead>"
discovery:
  method: human_supplied         # human_supplied | git_diff | combined
  git_basis: null
  evidence: "<quote, diff hunk summary, or human wording>"
search_hints:
  terms: []
  link_slugs: []
propagation:
  scanned: null
  suspects: []
  remediated: []
```

Fill `search_hints.terms` and `search_hints.link_slugs` from `erroneous`, `correct`, and `affected` paths.

### log.md entry (mandatory on every record)

In the same step:

```bash
llm-wiki log append --op errata --title "<short subject>" \
  --item errata="model-errata.md (id: err-YYYY-MM-DD-NNN)" --item affected="<comma-separated paths or unknown>"
```

`<short subject>` summarizes the mistake in plain language (not the errata ID). Use the same wording as the errata H2 slug where practical.

---

## Phase B — Propagate (only after explicit human approval)

Human must say something like "analyze propagation for err-2026-06-17-001" or approve when asked at end of Phase A.

```
Propagation progress:
- [ ] 1. Load open entry/entries
- [ ] 2. Run analysis strategy (below)
- [ ] 3. Present suspect report — no page edits yet
- [ ] 4. Human approves which fixes to apply
- [ ] 5. Apply approved edits; bump page updated; update entry propagation + status
- [ ] 6. Append errata-remediate note to log.md if any pages fixed
```

### Analysis strategy

1. **Seed set** — `affected` paths + `sources` from entry + `origin_ref` log entry's `touched:` / `synthesis:` lines (read from `log.md`).
2. **Term search** — ripgrep `pages/` and `syntheses/` for each `search_hints.terms` and distinctive phrases from `erroneous`.
3. **Source-chain** — pages whose frontmatter `sources:` overlaps the errata `sources:` list.
4. **Link neighborhood** — pages listing `search_hints.link_slugs` in `links:` or body.
5. **Rank suspects** — `high` if term match + shared source; `medium` if term match only; `low` if tangential mention.
6. **Output** — list: path, excerpt, confidence, suggested_fix. Write to `propagation.suspects` in the entry YAML with `scanned: <today>`.
7. **Apply** — only paths the human approves; additive correction respecting prior human edits. Edit the
   body with your editor tool and record the change with `llm-wiki fm patch <page>` (bumps `updated`;
   refresh `summary` if it carried the error) — never hand-edit the `---` block. Then `llm-wiki fm check`
   on the fixed pages and `llm-wiki index build`.

After remediation: set `status: remediated` (or `wont_fix` if human skips all), fill `propagation.remediated`, then:

```bash
llm-wiki log append --op errata-remediate --title "<id>" \
  --item errata=err-YYYY-MM-DD-NNN --item fixed="pages/…, syntheses/…"
```

---

## Worked example (record only)

Human says: "wiki-errata — I fixed data-platform.md; the migration date was wrong."

1. Run `git diff -- pages/project/data-platform.md`; infer erroneous/correct.
2. Grep `log.md` for the originating ingest.
3. Draft entry `err-2026-06-17-001`, confirm with human.
4. Append entry to `model-errata.md`.
5. `llm-wiki log append --op errata --title "data-platform migration date wrong" --item errata="model-errata.md (id: err-2026-06-17-001)" --item affected=pages/project/data-platform.md`
6. Ask: "Run propagation analysis?" — stop.

## Anti-patterns

- Invoking wiki-errata without explicit human request.
- Fixing pages during Phase A instead of recording.
- Appending to `model-errata.md` without a matching `log.md` entry.
- Running propagation search without explicit approval.
- Hand-editing `index.md` or `log.md`.

## When to defer to the local SCHEMA

The local `SCHEMA.md` wins on vault-specific errata rules, log ops and lint flags. If silent, follow this skill.
