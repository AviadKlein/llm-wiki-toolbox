# {{vault_name}}

TODO: what this wiki is for, in a paragraph (for humans; agents read `SCHEMA.md`).

It is an LLM-maintained wiki: sources go into `raw/`, an agent (Claude Code, Cursor, …) turns
them into linked pages with the `wiki-*` skills, and the `llm-wiki` CLI keeps frontmatter,
`index.md` and `log.md` consistent.

## Getting started on a new machine

```bash
uv tool install 'llm-wiki-toolbox[all] @ <toolbox source>'   # once per machine
git clone <this repo> && cd <this repo>
llm-wiki setup                                               # once per clone
```

## Layout

```text
SCHEMA.md         rules for the agent (human-owned)
kinds.py          page kinds and their fields (human-owned; see `llm-wiki fm kinds`)
index.md          generated catalog (`llm-wiki index build`)
log.md            append-only operation log (`llm-wiki log append`)
raw/              sources (human-owned): assets/, converted/, images/
pages/<kind>/     wiki pages, one folder per kind
syntheses/        filed answers and analyses
.llm-wiki/        toolbox settings (vault.toml) and trash (ignored by git)
```
