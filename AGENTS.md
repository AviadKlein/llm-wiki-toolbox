# AGENTS.md — llm-wiki-toolbox

The `llm-wiki` tool for LLM-maintained wiki vaults. One module per concern. The scripts that used to
live in a wiki repo are subcommands, and the agent skills ship as package data (`skills install`).
Collaboration (merge drivers, `sync`, `wiki-sync`, per-mailbox Gmail ledgers, `ci github`) is in.

Skill text lives in `src/llm_wiki_toolbox/skills/bundled/<name>/`. Edit it there — never in a
vault's installed copy — and make every command it mentions an `llm-wiki …` command
(`tests/test_skills.py` rejects script paths).

## Layout

```
src/llm_wiki_toolbox/
  cli.py                 `llm-wiki` entry point; groups are imported lazily (only the one invoked)
  cliutil.py             exit codes (0 ok, 1 findings, 2 usage, 3 environment, 4 needs a human), JSON output
  style.py               terminal colors (tty / NO_COLOR / FORCE_COLOR), colored argparse help and errors
  fsops.py               non-destructive, cross-platform file ops: atomic writes, trash, safe names, POSIX paths
  userdirs.py            per-user config/state folders (Windows/XDG) and a cross-platform file lock
  vault.py               Vault: find a vault root, import its kinds.py, validate the kind registry;
                         resolve_root (--vault, $LLM_WIKI_VAULT, walk up) for commands that need no kinds.py
  prep/images.py         `prep images`: resolve every image-reference form, move/copy into raw/images, relink
  prep/convert.py        `prep convert`: docling conversion, hash-named images, decoration filter, inline links
  prep/caption.py        figure captions via the Anthropic API ([caption] extra)
  assets.py              `assets status`
  images.py              `images status`
  gmail/                 Gmail add-on: models, parse (pure text), ledger (vault I/O), commands, cli
  index.py               `index build|migrate`: index.md generated from summary + KindInfo.index_fields/index_sort
  log.py                 `log append`: attributed, append-only entries (file lock; --stdin JSON)
  config.py              per-user config.toml (vault registry, defaults); tomlkit keeps user comments
  vaults.py              `vaults list|add|remove|show`; vault.expand_vault_arg resolves names for --vault
  scaffold/              starter vault files (templates/, package data) for `init`
  skills/                bundled/<name>/SKILL.md (+ references/), installer.py (lock, stamp, status), cli.py
  vaultconf.py           <vault>/.llm-wiki/vault.toml model, version pins (pin_for, satisfies)
  gitfiles.py            managed blocks in .gitignore / .gitattributes from vault.toml [files]
  hooks.py               `hooks install|status|uninstall` for claude / cursor settings and the git pre-commit
  check.py               `check [--staged]` (pages, index, queries.jsonl, skills)
  lifecycle.py           `init` (+ --adopt), `setup`, `doctor`, `upgrade` (MIGRATIONS for future vault changes)
  merge.py               git merge drivers (page: frontmatter field rules + merge-file body; index: per-path entries)
  sync.py                `sync`: refuse dirty, pull --rebase, stop on conflicts, rebuild index, check, push
  ci.py                  `ci github`: workflow running `llm-wiki check` with a deploy key for the private toolbox
  stats.py               `stats`: page counts per kind, page→page link graph (mean/median/max in & out, orphans, broken)
  frontmatter/
    types.py             Ref(kind…), NameOrRef(kind…), SourceEntry (raw | page | link | note), PageId, PartialDate
    base.py              BaseFrontmatter (universal fields), KindInfo, Parent, Synthesis (stock kind)
    document.py          split / render (deterministic YAML) / atomic write
    ops.py               check / set / patch / format
    spec.py              text for `fm kinds`, `fm spec`, `fm tree`
    cli.py               the `fm` subcommands
  trace/
    models.py            event models (one JSON line each in <vault>/queries.jsonl, versioned by `v`), Trace
    adapters.py          Claude Code / Cursor hook payload → HookInput
    recorder.py          what each hook event does: open on /wiki-query, record reads/searches, close on stop
    store.py             per-session marker files, locked appends, assembling traces, `validate` rules
    bash_paths.py        shell command → reads and searches (§3.1 of WIKI_QUERY_LOG_PLAN.md)
    citations.py         vault paths cited in an answer
    locate.py            load-free vault lookup, git state, a page's frontmatter id
    cli.py               the `trace` subcommands (hook, show, list, schema, validate)
tests/                   unittest classes run with pytest; fixture vault in tests/helpers.py
```

## The vault contract

A vault is a folder holding `SCHEMA.md` (procedures, human-owned) and `kinds.py` (page kinds,
human-owned). `kinds.py` must define:

- `VAULT: str` — the vault name, written into every page's `vault` field.
- `GUIDE: str` — cross-kind selection rules (printed by `fm kinds`).
- `KINDS: tuple[type[BaseFrontmatter], ...]` — each with `kind: Literal["<name>"]` and
  `info: ClassVar[KindInfo]` (folder, purpose, use_when/not_when, filename rule, body sections,
  index heading/line, lint notes, optional `parent=Parent(kind, field, listed_in)`).

The loader rejects duplicate kinds/folders, refs to undeclared kinds, a `parent.field` that is not
a required `Ref(parent.kind)`, and parent cycles. `kinds.py` is executed as code: only load vaults
you own.

Tool-managed fields (`id`, `vault`, `kind`, `created`, `updated`) are filled by `set`/`patch`/`format`
and rejected in payloads. `id` is never changed once written: `set` keeps it, recovers it from git
`HEAD` when the frontmatter was dropped, and `check --against HEAD` flags any change.

## Development

```bash
uv run pytest          # or: make test
make install-global    # uv tool install --editable '.[all]' → llm-wiki on PATH
```

Design rules every module follows (see README): non-destructive (trash, never overwrite without
`--force`) and cross-platform (pathlib, POSIX paths in files, UTF-8 + `\n`, atomic writes, no
`fcntl`/shell assumptions). CI runs the tests on Linux for every push and on Windows for pull requests and release tags (macOS is tested locally).

Style: the owner's Python style skills (type hints, Pydantic, errors with offending values,
`unittest.TestCase` tests asserting exception messages).

`tests/` is a package (`tests/__init__.py`) so test modules can import `tests.helpers`.
