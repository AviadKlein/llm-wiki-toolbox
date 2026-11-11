# AGENTS.md — llm-wiki-toolbox

The `llm-wiki` tool for LLM-maintained wiki vaults. One module per concern. Phase 1 of the
toolbox plan: the scripts that used to live in a wiki repo (`wiki-prep`, `wiki-gmail-sync`,
`which_ingested`) are now subcommands. Skills, `init`/`setup`, hooks installers and `sync` follow.

## Layout

```
src/llm_wiki_toolbox/
  cli.py                 `llm-wiki` entry point; groups are imported lazily (only the one invoked)
  cliutil.py             exit codes (0 ok, 1 findings, 2 usage, 3 environment, 4 needs a human), JSON output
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
