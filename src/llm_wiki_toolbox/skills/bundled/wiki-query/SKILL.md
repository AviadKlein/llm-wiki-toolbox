---
name: wiki-query
description: Answer a question from an LLM-maintained wiki vault, from any project — finds the vault through the llm-wiki registry, reads the index and the relevant pages, and answers with citations. Files the answer into syntheses/ only when the human asks. Use when the user asks the wiki a question, or requests analysis, comparison or exploration of topics the wiki tracks.
disable-model-invocation: true
---

# wiki-query

Good answers can compound in the wiki like sources do: when the human asks for an answer to be
kept, it is filed into `syntheses/`. By default, answer in chat and file nothing.

## 0. Find the vault

```bash
llm-wiki vaults show            # the default vault's path
llm-wiki vaults show <name>     # a specific one;  llm-wiki vaults list  shows all
```

Inside a vault folder, that vault is the one. No vault registered → ask the human for the path and
suggest `llm-wiki vaults add <path> --default`. Below, `<vault>` is that path; run CLI commands with
`--vault <vault>` (or from inside it). Read `<vault>/SCHEMA.md` once per session — it may restrict
what can leave the vault.

## 1. Orient — read the index

Read `<vault>/index.md`: one section per kind, one line per page with its summary. Pick candidate
pages. Kinds and what they hold: `llm-wiki fm kinds --vault <vault>` — never infer them from memory.

## 2. Read candidates

Read the pages; follow `links:` to related pages when relevant. Read `raw/` files only when a source
page's summary is not enough.

## 3. Answer

| Question | Form |
|---|---|
| Explanation / summary | prose |
| Trade-off / comparison | a markdown table |
| Quantitative trend | a chart (code) |

Cite every substantive claim with the vault-relative path of the page it comes from (`pages/…`,
`syntheses/…`, `raw/…`). Query traces (when the toolbox's hooks are installed) derive citations
from these paths.

## 4. File the synthesis — only when asked

1. Write the **body** (no `---` block) to `<vault>/syntheses/<kebab-slug>.md`.
2. Frontmatter via the CLI (`llm-wiki fm spec synthesis --vault <vault>` lists the fields):
   ```bash
   llm-wiki fm set <vault>/syntheses/<kebab-slug>.md <<'JSON'
   {"title": "<descriptive title>", "summary": "<one sentence: what this answers>", "tags": [],
    "sources": ["<every raw/ or pages/ path read to produce the answer>"],
    "links": ["<every wiki page referenced in the body>"]}
   JSON
   ```
3. `llm-wiki fm check <vault>/syntheses/<kebab-slug>.md` — zero errors.
4. `llm-wiki index build --vault <vault>`
5. `llm-wiki log append --vault <vault> --op query --title "<one-line question>" --item synthesis=syntheses/<kebab-slug>.md`

## Hard rules

- Never write to `raw/`, `SCHEMA.md` or `kinds.py`.
- Never hand-edit frontmatter, `index.md` or `log.md`.
- Cite sources in every page written.
- Follow the vault's confidentiality rules (in its `SCHEMA.md`) for anything that leaves the vault.
