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
| `gemini_error` | Gemini reported a problem / produced neither notes nor transcript | no (re-capturable: `write --recapture`) |
| `no_doc` | no matching notes Doc found in Drive | no |
| `manual_duplicate` | the same Doc was already exported by hand into `raw/assets/` | no |

Asset frontmatter carries `gmail_message_id`, `gmail_thread_id`, `drive_file_id`, `notes_language` (`en` | `he`,
the language of the Doc's tab headings), `transcript_complete` (`true` / `false`, or `null` = unknown: a Hebrew
transcript without a recognised end line), `has_images` / `image_references` / `images_captured`, and
`gemini_warnings`. Assets written before Hebrew support lack `notes_language` — they are English. Assets written before image detection
existed lack `has_images` — treat it as unknown. `known-ids --rebuild` restores lost ledger entries from this
frontmatter (`grep -r "drive_file_id" raw/assets/automated` finds them).

## Capture (inside Step 1, per new message)

1. `get_thread(threadId, PLAIN_TEXT)` once per thread, save the result as JSON to scratch (see SKILL.md "Inline
   results"), then `inspect-email --email-json <scratch> --message-id <id>` → title, `generated_at`, `email_utc`,
   `email_epoch`, `gemini_problem`, `has_quick_notes`, `notes_language` (`he` when the email says "notes were taken
   in Hebrew", else null) and `untitled_meeting` (the email reads "Notes from meeting <date>": no calendar title).
   - `gemini_problem` set **and** `has_quick_notes` false → `record --status gemini_error
     --reason "<gemini_problem>" --thread-id … --email-epoch-ms …` and move on (Gemini failed; don't look for a Doc).
2. Find the Doc: `search_files` with
   `title contains '<title>' and title contains 'Notes by Gemini' and createdTime > '<email_utc − 12h>' and createdTime < '<email_utc>'`
   (escape `'` as `\'`; if the title has characters Drive search dislikes, use its longest plain fragment). Use
   `excludeContentSnippets: true`.
   - `notes_language` is `he` → drop `title contains 'Notes by Gemini'` and use `title contains 'Gemini'` (the
     Hebrew Doc's title suffix may be in Hebrew). Still nothing → retry with only the `createdTime` window and
     `mimeType = 'application/vnd.google-apps.document'`, and pick a Doc whose title carries the meeting time.
   - `untitled_meeting` true → the title is not searchable; use `title contains 'Gemini'` plus the `createdTime`
     window only.
   - Drop candidates whose id is in `file_ids` (record nothing new — the ledger already has it).
   - Drop Drive shortcuts to the same Doc; use the Doc itself.
   - Several candidates → pick the one with the latest `createdTime` before the email.
   - None → `record --status no_doc --reason "no Doc matched '<title>' near <email_utc>"`.
3. `read_file_content(fileId)`. The result normally overflows and the harness saves it to a JSON file with
   `{fileContent, title, viewUrl}` — pass that path as `--doc-json`. If it came back inline (short meeting), save
   that exact JSON to scratch and pass the scratch path.
4. `write --email-json <scratch> --message-id <id> --doc-json <path>`. Exit codes: 0 written, 3 duplicate (already
   known / manual export — it is recorded), 4 Gemini failure (recorded, no asset). English and Hebrew Docs both
   work (see "Hebrew-only meeting"); the output carries `notes_language`.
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

6. **Hebrew companion doc.** When a meeting is held in Hebrew, Gemini writes a second Doc and the English asset's
   `Meeting records` line links it as `[Notes by Gemini (Hebrew)](https://docs.google.com/document/d/<fileId>/…)`.
   Take `<fileId>` from that link (`grep -o "Notes by Gemini (Hebrew)\](https://docs.google.com/document/d/[^/]*"`
   on the asset) and put it in the manifest as `hebrew_doc`. Do not fetch it here and never write it to `raw/`:
   `write` keeps one asset per message, so the Hebrew Doc is a **linked Drive source** of the same meeting (see
   "Hebrew companion doc" below).

Manifest row: status, file, meeting title, meeting datetime, `notes_language`, transcript characters,
`transcript_complete`, `has_images`, `hebrew_doc` (file id or empty), warnings. No meeting content.

### Re-capturing a wrong `gemini_error`

Toolbox versions before 0.6.1 did not recognise Hebrew Doc headings: a Hebrew-notes email either got no ledger entry
(e.g. the Drive search on `Notes by Gemini` missed the Doc — the next scan picks it up, or pass a lookback) or a
`gemini_error` with reason
"Doc has no Transcript tab" although the Doc has a full transcript. `known-ids` lists every `gemini_error` key under
`gemini_errors`. Only when the human asks to repair one (or names the meeting): `read_file_content(<drive_file_id of
the entry>)`, save the thread JSON as in step 1, then
`write --email-json <scratch> --message-id <id> --doc-json <path> --recapture`. `--recapture` replaces only a
`gemini_error` entry of that same message; any other existing entry, or the Doc known under another message, is
still a duplicate (exit 3). Then run step 5 and treat the meeting as `fetched` (offer it in Step 2).

## Hebrew-only meeting (asset written from the Hebrew Doc)

Some meetings have **no English Doc**: the email says "For this meeting, notes were taken in Hebrew" and the only
Doc is in Hebrew. `write` recognises its tabs — `סיכום` (summary: date, title, `הוזמנו` invited, `קבצים מצורפים`
attachments, `תוצרי הפגישה` meeting records, `### סיכום` / `### החלטות` / `### מה הלאה?` / `### פרטים`) → Full
notes, `תמליל` → Transcript; an unrecognised tab before the summary becomes Quick notes and a tab with timestamp
headings becomes the Transcript, each with a warning — and writes the same asset structure with
`notes_language: he`.

- **Trust the Hebrew transcript** over the Hebrew summary (same rule as English: the transcript wins). It is the
  primary record; there is no English transcript to cross-check.
- **`transcript_complete: null`** means the end line was not recognised (Gemini's Hebrew end line is not known for
  certain). The Extract subagent reads to the last timestamp and reports whether the transcript looks cut off.
- **Pages are written in English.** Translate decisions, action items and facts; keep a Hebrew term only where the
  original wording matters, with its translation. Names: Hebrew transcription garbles names — map them to existing
  person pages and flag uncertain ones (Extract item 6).
- **Never record private conversation captured after the meeting ended** (the recording sometimes keeps running into
  family / home talk). Flag it under Sensitive content for the human; never put it on a page.
- The Hebrew Doc is the asset (a **file source**), not a linked companion: the "Hebrew companion doc" rules below
  apply only when an *English* asset links a `Notes by Gemini (Hebrew)` Doc.

## Hebrew companion doc (always ingested with its meeting)

Every meeting whose asset links a `Notes by Gemini (Hebrew)` Doc is ingested from **both** Docs. The human's
standing instruction: the Hebrew Doc is always part of the ingest — never ask whether to read it.

- **Why:** the meeting was spoken in Hebrew, so the English Doc's transcript is usually fragments and its summary is
  built on them. The Hebrew Doc carries the real summary, decisions, action items and transcript.
- **Read:** `read_file_content(<hebrew fileId>)` (read-only). It normally overflows to a saved JSON file; read
  `fileContent` from it into the session scratchpad with a small script (never into the vault) and read it all,
  through the end of the transcript.
- **Trust order:** Hebrew transcript > Hebrew summary > English summary > English transcript. The Hebrew summary
  often labels decisions made earlier elsewhere (e.g. presented from a forum) as "agreed" in this meeting — check
  each against the Hebrew transcript.
- **After the meeting ends:** the recording sometimes keeps running into private conversation (family, home). Flag
  it under Sensitive content; never record it.
- **Language on pages:** wiki pages are written in English. Translate; do not paste Hebrew passages beyond a short
  term where the original wording matters.

## Ask

Option label `[Meet] <short meeting title> <date>`; description: transcript size, `transcript_complete`, "has
images" when `has_images` is true, "+ Hebrew notes" when `hebrew_doc` is set, warnings. Declined meetings keep
their asset (available for manual ingest later).

## Extract (one subagent per selected meeting, read-only)

The subagent reads the **entire** asset (all tabs; for long files read in chunks until the end, confirming the
`Transcription ended after` line was reached — in a `notes_language: he` asset read to the last timestamp, see
"Hebrew-only meeting"), **opens every linked screenshot** (`![fig-NNN](<../../images/…>)` —
read the image file; they are often the slides/tables actually presented), **and, when the asset links a Hebrew
companion Doc, reads that Doc in full** (see "Hebrew companion doc"), and returns a structured digest. Mark
every item that comes from a screenshot with its `fig-NNN`, and every item that comes from the Hebrew Doc with
`[HE]` plus its timestamp:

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
- `notes_language: he` asset: write the pages in English (see "Hebrew-only meeting"), note on the source page that
  the notes and transcript are Gemini's Hebrew output, and never record post-meeting private conversation.
- `source` page: `source_type: transcript`, `author: "Gemini (auto-generated meeting notes)"`,
  `sources: ["raw/assets/automated/<file>"]` (+ the screenshot paths), slug `<title-kebab>-YYYY-MM-DD`, plus a
  `## Provenance` section listing `gmail_message_id`, `drive_file_id`, and both URLs from the asset frontmatter.
- **Hebrew companion Doc:** still **one** source page per meeting. Add the Hebrew Doc to its `sources` as a titled
  link, `"[<Hebrew Doc title>](https://docs.google.com/document/d/<hebrew fileId>/edit)"`, and to `## Provenance`
  (Hebrew `fileId`, its title, and the re-fetch call `Drive read_file_content(fileId="<hebrew fileId>")`). Say in
  the body which Doc each claim rests on when they differ. Derived pages cite the source page as usual.
- If the vault has a meeting kind (`llm-wiki fm kinds`), also create its page for this meeting (the transcript is
  already in `automated/` — do not save another copy elsewhere in `raw/`).
- Record flagged mis-transcriptions and summary/transcript conflicts in the source page's notes section; use the
  corrected names on derived pages only when the evidence is clear.

## Anti-patterns

- Re-fetching a Doc whose message id or file id is already known (always filter before calling).
- Treating a thread as one meeting.
- Ingesting from the Quick notes alone, or trusting the summary over the transcript.
- Ingesting a Hebrew-spoken meeting from the English Doc alone when the asset links a Hebrew companion Doc.
- Copying the Hebrew companion Doc (or any part of it) into `raw/` by hand — only `write` writes assets.
- Recording a Hebrew-notes email as `gemini_error` / `no_doc` because the Doc's headings or title are in Hebrew.
- Using `--recapture` on anything but a `gemini_error` the human asked to repair.
