---
name: wiki-design
description: Design or revise a wiki vault's page kinds — interviews the owner about what the wiki is for, drafts kinds.py (kinds, fields, hierarchy, index lines) and the vault-specific parts of SCHEMA.md, and checks the result with the llm-wiki CLI. Use after `llm-wiki init`, when the owner says "design the wiki", "add a page kind", "change kinds.py", or when wiki-ingest finds no kinds.py.
disable-model-invocation: true
---

# wiki-design

`kinds.py` and `SCHEMA.md` are **human-owned**. This skill drafts them *with* the owner: propose,
show, and write only what the owner approves.

## 1. Read what exists

- `SCHEMA.md` (purpose, non-goals, vault-specific section) and `kinds.py`.
- `llm-wiki fm kinds` — what loads today. Existing pages: `llm-wiki fm check --all`, `llm-wiki fm dirs`.
- A revision of a vault with pages: note which kinds have pages (`ls pages/`), so changes don't strand them.

## 2. Interview (short, one round at a time)

1. What is this wiki for, and what is it explicitly **not** for?
2. What do you put in (documents, meeting notes, emails, articles…)? Roughly how much per week?
3. What will you ask it later? (The questions decide the kinds.)
4. Which recurring *things* do those questions name — people, projects, decisions, recipes, papers…?
   For each: what must always be recorded (fields), what is it part of (a parent), how do you want
   to scan it in the index (`index_fields`), in what order (`index_sort`)?
5. Anything confidential, or rules for what may leave the wiki?

Keep the kind list small (3–8 to start); a kind earns its place when the owner will ask about it.

## 3. Draft `kinds.py`

Per kind, a `BaseFrontmatter` subclass:

```python
class Project(BaseFrontmatter):
    kind: Literal["project"]
    info: ClassVar[KindInfo] = KindInfo(
        folder="pages/project",
        purpose="An initiative with an owner and a status.",
        use_when="A named effort that spans weeks and several sources.",
        not_when="A one-off task (put it on the project page).",
        index_heading="Projects",
        index_fields=("status", "owner"),      # shown before the summary in index.md
        body_sections=("## Tasks",),
    )
    status: Literal["proposed", "active", "paused", "done"]
    owner: Optional[NameOrRef("person")] = None
```

- `Ref("kind")` points at a page of that kind; `NameOrRef("kind")` allows a plain name until a page
  exists; a child declares `parent=Parent(kind=…, field=…, listed_in="## …")`.
- Keep the stock `Source` kind (every vault needs it) and `Synthesis` (imported from the toolbox).
- `GUIDE` holds the cross-kind rules: hierarchy and how to choose between similar kinds.
- Imports allowed: `llm_wiki_toolbox.frontmatter`, `pydantic`, `typing`, `datetime`.

Show the draft; on approval write it, then:

```bash
llm-wiki fm kinds            # loads? hierarchy right?
llm-wiki fm spec <kind>      # per kind: fields, filename rule, index line
llm-wiki fm dirs --create    # folders for new kinds
llm-wiki fm check --all      # existing pages still valid? (revisions)
llm-wiki index build
```

A revision that renames or removes a kind with pages: list the affected pages and agree a migration
with the owner (move folder, `llm-wiki fm set` each page) before writing `kinds.py`.

## 4. `SCHEMA.md`

Fill §1 (purpose, non-goals) and the vault-specific section (confidentiality, extra ops, conventions)
from the interview. Show the diff; write on approval. Leave the generic sections as they are.

## 5. Record

```bash
llm-wiki log append --op schema --title "<what changed>" --item kinds="<added/changed kinds>"
```

Then suggest `wiki-commit` (`chore:` or `schema:`).
