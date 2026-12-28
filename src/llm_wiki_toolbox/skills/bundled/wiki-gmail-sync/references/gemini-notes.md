# Email type `gemini_notes` — Google Meet "Notes by Gemini"

Registry row in `SKILL.md`. Capture mode: **file source** — `llm-wiki gmail` writes one ingest-ready asset to
`raw/assets/automated/` (plus the Doc's screenshots to `raw/images/`). Commands below are
`llm-wiki gmail <subcommand> …`.

## Query

- `high_water_epoch` set → `from:gemini-notes@google.com after:<high_water_epoch> -label:wiki-ingested -label:wiki-ignored`
- empty ledger (first run) → `from:gemini-notes@google.com newer_than:14d -label:wiki-ingested -label:wiki-ignored`
- lookback argument from the human (e.g. `10d`) → `from:gemini-notes@google.com newer_than:<lookback> -label:wiki-ingested -label:wiki-ignored`

The ledger is keyed by Gmail message id. **One Gmail thread can hold several meetings** (same title, different
sessions), so the message — not the thread — is the unit.

## Statuses specific to this type

| status | meaning | asset? |
|---|---|---|
| `gemini_error` | Gemini reported a problem / produced neither notes nor transcript | no |
| `no_doc` | no matching notes Doc found in Drive | no |
| `manual_duplicate` | the same Doc was already exported by hand into `raw/assets/` | no |

Asset frontmatter carries `gmail_message_id`, `gmail_thread_id`, `drive_file_id`, `transcript_complete`,
`has_images` / `image_references` / `images_captured`, and `gemini_warnings`. Assets written before image detection
existed lack `has_images` — treat it as unknown. `known-ids --rebuild` restores lost ledger entries from this
frontmatter (`grep -r "drive_file_id" raw/assets/automated` finds them).

## Capture (inside Step 1, per new message)

1. `get_thread(threadId, PLAIN_TEXT)` once per thread, save the result as JSON to scratch (see SKILL.md "Inline
   results"), then `inspect-email --email-json <scratch> --message-id <id>` → title, `generated_at`, `email_utc`,
   `email_epoch`, `gemini_problem`, `has_quick_notes`.
   - `gemini_problem` set **and** `has_quick_notes` false → `record --status gemini_error
     --reason "<gemini_problem>" --thread-id … --email-epoch-ms …` and move on (Gemini failed; don't look for a Doc).
2. Find the Doc: `search_files` with
   `title contains '<title>' and title contains 'Notes by Gemini' and createdTime > '<email_utc − 12h>' and createdTime < '<email_utc>'`
   (escape `'` as `\'`; if the title has characters Drive search dislikes, use its longest plain fragment). Use
   `excludeContentSnippets: true`.
   - Drop candidates whose id is in `file_ids` (record nothing new — the ledger already has it).
   - Drop Drive shortcuts to the same Doc; use the Doc itself.
   - Several candidates → pick the one with the latest `createdTime` before the email.
   - None → `record --status no_doc --reason "no Doc matched '<title>' near <email_utc>"`.
3. `read_file_content(fileId)`. The result normally overflows and the harness saves it to a JSON file with
   `{fileContent, title, viewUrl}` — pass that path as `--doc-json`. If it came back inline (short meeting), save
   that exact JSON to scratch and pass the scratch path.
4. `write --email-json <scratch> --message-id <id> --doc-json <path>`. Exit codes: 0 written, 3 duplicate (already
   known / manual export — it is recorded), 4 Gemini failure (recorded, no asset).
5. **Screenshots.** Gemini embeds on-screen screenshots (shared slides, tables, charts) in the Doc as data-URI
   images; `read_file_content` silently drops them, so `has_images` from step 4 is NOT reliable. For every asset
   written in step 4 call `download_file_content(fileId, exportMimeType="text/html")`:
   - it overflows to a saved file → `attach-images --message-id <id> --html <path>`. The file is either a raw `.html`
     page or a JSON wrapper (`{id, mimeType, content}`); pass it **as is** — the command detects the shape, so never
     convert or wrap it. Raw HTML has no Doc id to verify (`id_check: "skipped …"` in the result), so make sure the
     path is the one saved for this message's Doc. The command saves
     `raw/images/<asset stem>-fig-NNN.<ext>` and links each image right after the paragraph it follows in the Doc
     (unmatched ones go to a trailing "Screenshots" section);
   - it comes back inline → the export is too small to hold a screenshot; run
     `attach-images --message-id <id> --no-images`. **Never copy inline base64 by hand.**

Manifest row: status, file, meeting title, meeting datetime, transcript characters, `transcript_complete`,
`has_images`, warnings. No meeting content.

## Ask

Option label `[Meet] <short meeting title> <date>`; description: transcript size, `transcript_complete`, "has
images" when `has_images` is true, warnings. Declined meetings keep their asset (available for manual ingest later).

## Extract (one subagent per selected meeting, read-only)

The subagent reads the **entire** asset (all tabs; for long files read in chunks until the end, confirming the
`Transcription ended after` line was reached), **opens every linked screenshot** (`![fig-NNN](<../../images/…>)` —
read the image file; they are often the slides/tables actually presented), and returns a structured digest. Mark
every item that comes from a screenshot with its `fig-NNN`:

1. **Decisions** — aligned vs. needs further discussion; who decided.
2. **Action items** — owner, task, due date if stated.
3. **Numbers, dates, definitions** stated in the meeting (with transcript timestamps).
4. **Disagreements and open questions.**
5. **People** — each speaker/mentioned person mapped to an existing `pages/person/*.md` (grep `index.md` People
   section); list unmatched names separately.
6. **Likely mis-transcriptions** of names and terms, flagged with the evidence — never silently corrected. Check
   names against existing person pages; the vault's `SCHEMA.md` may list known patterns.
7. **Summary vs. transcript conflicts** — any claim in Quick/Full notes that the transcript does not support or
   contradicts. The transcript wins; list the conflict with timestamps. No transcript tab → say so; screenshots win
   over the summary.
8. **Affected wiki pages** — existing projects/concepts/people/decisions the meeting updates.
9. **Sensitive content** — personal/HR matters or asides; flag them for the human rather than recording them.

## Ingest (main session, one meeting at a time)

Follow the `wiki-ingest` skill on `raw/assets/automated/<file>` as a **file source**, using the
digest for its Step 2 (key takeaways, then pause for the human). Specifics:
- wiki-prep Path A runs as usual (it is a `.md`) and is a no-op: screenshots are already in `raw/images/` with
  standard CommonMark links, placed next to the paragraph they illustrate.
- **Read the screenshots** (the Read tool shows images) — they carry numbers the notes only paraphrase. Cite them
  on the source page by path.
- `images_captured` missing from the frontmatter → screenshots were never attempted; run Capture step 5 for that
  message before ingesting.
- `source` page: `source_type: transcript`, `author: "Gemini (auto-generated meeting notes)"`,
  `sources: ["raw/assets/automated/<file>"]` (+ the screenshot paths), slug `<title-kebab>-YYYY-MM-DD`, plus a
  `## Provenance` section listing `gmail_message_id`, `drive_file_id`, and both URLs from the asset frontmatter.
- If the vault has a meeting kind (`llm-wiki fm kinds`), also create its page for this meeting (the transcript is
  already in `automated/` — do not save another copy elsewhere in `raw/`).
- Record flagged mis-transcriptions and summary/transcript conflicts in the source page's notes section; use the
  corrected names on derived pages only when the evidence is clear.

## Anti-patterns

- Re-fetching a Doc whose message id or file id is already known (always filter before calling).
- Treating a thread as one meeting.
- Ingesting from the Quick notes alone, or trusting the summary over the transcript.
