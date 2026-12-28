---
name: wiki-gmail-sync
description: Gmail → wiki-vault sync (add-on). Scans Gmail for wiki-bound emails — Google Meet "Notes by Gemini" and threads the human labelled `wiki-candidate` (Drive "shared with you" notifications and general emails) — records them in a ledger (Gemini notes are copied into raw/assets/automated/; tagged emails stay linked sources), asks the human which to ingest, and ingests each per its email-type reference. Use when the human says "sync gmail", "sync gemini notes", "check wiki candidates", or runs /wiki-gmail-sync, or whenever the procedure is invoked.
---

# wiki-gmail-sync

**Vault root:** the vault this skill is installed in (paths below are relative to it).
**Commands:** `llm-wiki gmail <subcommand> …` run from the vault root (or add `--vault <root or name>`);
`llm-wiki gmail --help` lists them.
**References:** one file per email type under `references/` — read the matching one before capturing, extracting
or ingesting an item of that type.

## Hard rules

- `llm-wiki gmail` is the **only** writer to `raw/assets/automated/` and to the screenshot files
  `raw/images/<asset stem>-fig-NNN.<ext>` it extracts. The LLM never
  writes, edits, renames, or deletes anything in `raw/` itself — not even scratch JSON. Scratch JSON
  goes in the session scratchpad (or `mktemp -d`), never in the vault.
- Never retype email or document content. It reaches disk only by handing the MCP result JSON to `llm-wiki gmail`.
- Tagged emails (`shared_with_you_email`, `general_email`) are **linked sources**: nothing about them is written to
  `raw/` — only a ledger entry.
- **Never ingest without the human's explicit per-item permission.** Capture (ledger entry, Gemini asset) is
  pre-approved; ingesting is not. Attachments and shared files are vetted one by one.
- Drive is read-only (`search_files`, `get_file_metadata`, `read_file_content`, `download_file_content`). Gmail is
  read-only (`search_threads`, `get_thread`, `list_labels`) with **one** sanctioned write: `update_message_labels`
  on a message that is already in the ledger, applying the label its status calls for (see "Gmail labels") —
  exactly `addLabelIds: [<that label's id>]` and `removeLabelIds: ["UNREAD", <the other wiki label's id>]`
  (mark read + label; the two wiki labels are exclusive). Never touch `wiki-candidate` or any other label; no
  archiving, trash, replies, or thread-level changes.
- **Ask, then ignore the rest.** Whenever the human is asked which items to ingest, every offered item they do not
  select is declined: `skipped` in the ledger and labelled `wiki-ignored`. Only a non-answer ("later", dismissed
  question) leaves them undecided.
- Do not block the session waiting on anything. If there is nothing new, end the run in one line.

## Email-type registry

| type | Gmail query | capture mode | reference |
|---|---|---|---|
| `gemini_notes` | `from:gemini-notes@google.com after:<high_water_epoch> -label:wiki-ingested -label:wiki-ignored` | file source — asset in `raw/assets/automated/` | `references/gemini-notes.md` |
| `shared_with_you_email` | `label:wiki-candidate -label:wiki-ingested -label:wiki-ignored` (no date filter) | linked **Drive** source — one ledger entry per shared file | `references/shared-with-you.md` |
| `general_email` | same query as above | linked **Gmail** source — one ledger entry per thread | `references/general-emails.md` |

- **Classification** of `wiki-candidate` hits: a Google Drive sharing notification (sender
  `drive-shares-dm-noreply@google.com` / `drive-shares-noreply@google.com`, or a "… shared with you" subject) whose
  body links to a Drive file → `shared_with_you_email`; everything else → `general_email`. A Gemini notes email that
  also carries `wiki-candidate` stays `gemini_notes` (message-id dedupe).
- The `label:` operator matches the label's **display name**, not its id (`-label:Label_…` matches nothing).
- **Adding a type** = one registry row + one reference file (+ toolbox support only if it writes assets).

## Ledger and ids

`raw/assets/automated/_ledger.json`. Keys: the **Gmail message id** (officially immutable) for `gemini_notes` and
`general_email`; `<message id>:<drive file id>` for `shared_with_you_email` (one share email can carry several
files). Every entry has an `email_type` (older entries without one are `gemini_notes`). Common
statuses (type-specific ones are in the references):

| status | meaning | Gmail label |
|---|---|---|
| `fetched` | captured, awaiting the human's decision | `wiki-ingested` |
| `skipped` | human declined ingest — never offered again | `wiki-ignored` |
| `ingested` | ingested into the wiki | `wiki-ingested` |
| `unsupported` | nothing ingestible (e.g. a share of only videos / folders) | `wiki-ignored` |
| `no_access` | Drive refused the shared file | `wiki-ingested` |

`known-ids` returns `high_water_epoch` (from `gemini_notes` entries only — a label can land on any old email),
`message_ids`, `file_ids`, `wiki_candidate_thread_ids`, `pending_labels`, and `gemini_errors` (keys of
`gemini_error` entries — re-capturable with `write --recapture`, see `references/gemini-notes.md`). `known-ids --rebuild` restores Gemini
entries from asset frontmatter; tagged-email entries are recoverable from their Gmail labels and from the source
pages' `## Provenance`.

### Gmail labels `wiki-ingested` / `wiki-ignored`

Every message with a ledger entry is **marked read and given exactly one** of the two wiki labels:

| label | when |
|---|---|
| `wiki-ignored` | every entry of the message is `skipped` or `unsupported` |
| `wiki-ingested` | any other case — "the automation knows this email" |

`wiki-candidate` is the human's tag and **stays on** the email. Look the label ids up once per run with
`list_labels` (by name; ids differ per account). If a label is missing, report it and skip labelling — never
create labels.

The ledger records the applied label in `gmail_label`. `pending_labels` — `{"wiki-ingested": [ids…],
"wiki-ignored": [ids…]}` — lists every message whose label is missing or no longer matches its entries. Apply those
at the start of every run and after every status change, then run
`mark-labeled --label <label> --message-id <id> [<id> …]` (it refuses a label that contradicts the ledger). Old ledgers that
carried `gmail_labeled: true` are read as `wiki-ingested`.

### Inline results

Big MCP results overflow to a JSON file the harness saves — pass that path to `llm-wiki gmail`. When a result comes back
inline, extract it from the agent's own transcript `.jsonl` with a small script into scratch; never retype it.

## Before the first run on a machine

Ledgers are kept per mailbox (`raw/assets/automated/_ledger.<mailbox id>.json`) so several people can
sync their own Gmail into one shared vault without conflicts. The mailbox id is random; the mapping
to your address stays in your per-user config, never in the vault.

```bash
llm-wiki gmail mailbox list                      # mailboxes known on this machine (+ ids found in the vault)
llm-wiki gmail mailbox add <your address>        # first time: creates an id
llm-wiki gmail mailbox link <id> <your address>  # another machine, same mailbox: reuse the id
```

Every `llm-wiki gmail …` command records new entries in the current mailbox's ledger; duplicate
checks read **all** ledgers in the vault, so an email two collaborators both received is captured once.

## Procedure

```
wiki-gmail-sync progress:
- [ ] 1. Scan & capture (background subagent) → manifest
- [ ] 2. Ask the human which items to ingest (+ per-type vetting)
- [ ] 3. Extract (subagent per item) → digest
- [ ] 4. Ingest via wiki-ingest, mark ingested
```

### Step 0 — Pull (shared vaults)

If the repository has a remote: `llm-wiki sync --pull-only` (conflicts → the `wiki-sync` skill), so the
ledgers include what collaborators already captured.

### Step 1 — Scan & capture (launch as a background `general-purpose` subagent)

Give the subagent this whole file plus the three references. Optional argument from the human: a lookback like
`10d` (overrides the Gemini high-water mark).

1. `known-ids`; `list_labels` → the `wiki-ingested` / `wiki-ignored` ids. Apply every `pending_labels` entry first
   and `mark-labeled` them.
2. Run every registry query (`pageSize: 50`, page through). The label filter is a convenience; the id checks below
   stay authoritative (a thread matches if *any* of its messages lacks the label). The Gmail connector sometimes
   hangs for 15+ min: one retry at most per run, then end the run ("Gmail unreachable").
3. Classify `wiki-candidate` hits; **drop every message id already in `message_ids`**, `general_email` threads in
   `wiki_candidate_thread_ids`, and shared files whose id is in `file_ids` — before any further call. Nothing left →
   return `{"new": []}`.
4. For each remaining item, follow its reference's **Capture** section.
5. Label every message that got a ledger entry (`update_message_labels`: add the `wiki-ingested` id, remove
   `UNREAD` and the `wiki-ignored` id — or the reverse for `unsupported`), then `mark-labeled`. A labelling failure
   is not fatal — it is retried next run via `pending_labels`.
6. Return one manifest across types — a `type` column plus the per-type columns from the references. No content.

### Step 2 — Ask (main session)

If the manifest has no `fetched` rows, report a one-line summary and stop.

Otherwise `AskUserQuestion`, `multiSelect: true`, one item per option (never bundle two), up to 4 items per question
and 4 questions per call (more → ask again; decline only what was actually offered). Say in the question that
unselected items will be ignored. Option label prefixed by type — `[Meet]`, `[Shared]`, `[Email]` — as the
references specify. Then:
- selected → the reference's follow-up vetting (attachments / shared files one by one), then Step 3;
- not selected → `set-status --message-id <key> --status skipped`, relabel the message `wiki-ignored`
  (`update_message_labels`: add the `wiki-ignored` id, remove `UNREAD` and the `wiki-ingested` id) when
  `pending_labels` says so, and `mark-labeled --label wiki-ignored --message-id <ids…>`;
- no answer / "later" → leave them `fetched`; the next run offers them again.

### Step 3 — Extract (one subagent per selected item, may run in parallel)

Read-only subagents following the reference's **Extract** section; each returns a structured digest. No content
is written anywhere by the subagent. A Gemini meeting whose asset links a `Notes by Gemini (Hebrew)` Doc is always
extracted and ingested from the Hebrew Doc as well (`references/gemini-notes.md`, "Hebrew companion doc"). A
meeting whose notes were taken only in Hebrew has its asset written from the Hebrew Doc (`notes_language: he`):
trust its Hebrew transcript, write the pages in English, and never record private conversation captured after the
meeting ended (`references/gemini-notes.md`, "Hebrew-only meeting").

### Step 4 — Ingest (main session, one item at a time)

Follow the `wiki-ingest` skill with the reference's **Ingest** specifics, using the digest for
wiki-ingest's Step 2 (key takeaways, then pause for the human). After each ingest completes:
`set-status --message-id <key> --status ingested` (the message's label stays `wiki-ingested`).

## Anti-patterns

- Re-fetching an item whose message id, thread or file id is already known (always filter before calling).
- Copying a tagged email or a shared file into `raw/` "so it has a local source".
- Fetching the content behind links in an email — list them for the human instead.
- Removing `wiki-candidate`, or applying any label other than the two wiki labels.
- Writing scratch JSON, notes, or fixes into `raw/`.
- Polling/sleeping while waiting for emails to arrive — the next run will pick them up.
