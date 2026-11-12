# Email type `shared_with_you_email` — Drive "X shared with you" notifications

Registry row in `SKILL.md`. Capture mode: **linked Drive source** — the unit is the **shared Drive file**, not the
email; the email only supplies provenance (who shared, when, their note). Nothing is written to `raw/`; `llm-wiki gmail`
records one ledger entry per shared file, keyed `<message id>:<drive file id>`. Commands are
`llm-wiki gmail <subcommand> …`.

## Query and classification

Query (shared with `general_email`, **no date filter** — a label can be added to an old email):
`label:wiki-candidate -label:wiki-ingested -label:wiki-ignored`.

A hit is this type when its labelled message is a Google Drive sharing notification — sender
`drive-shares-dm-noreply@google.com` / `drive-shares-noreply@google.com`, or a subject like `"<title>" shared with
you` / `<name> shared a document|spreadsheet|presentation|form|file|item(s) with you` — **and** the body links to a
Drive file. Otherwise it is a `general_email` (see `general-emails.md`).

## Capture (inside Step 1, per new share email)

1. `get_thread(threadId)` once; collect every Drive file id from the body links:
   `docs.google.com/(document|spreadsheets|presentation|forms)/d/<id>`, `drive.google.com/file/d/<id>`,
   `drive.google.com/open?id=<id>`. Shortcuts resolve to their target id.
2. `get_file_metadata(fileId)` per file → `title`, `mimeType`, owner, `webViewLink`, size.
3. **Eligibility by mimeType:**
   - **fetch:** Google Docs / Sheets / Slides / Forms; PDF; Office (`.docx` `.pptx` `.xlsx` and legacy `.doc` `.ppt`
     `.xls`); images (`image/*`); text / CSV / Markdown.
   - **skip:** video and audio (`video/*`, `audio/*`), folders (`application/vnd.google-apps.folder`), Gemini Gems
     (`gemini.google.com/gem` links or a Gem mimeType), and anything else (Sites, Drawings, Jamboard, unknown) —
     listed in the manifest with the reason.
4. Per eligible file: `register --type shared_with_you_email --message-id <id> --thread-id <tid>
   --subject "<file title>" --email-epoch-ms <internalDate> --drive-file-id <fid> --mime-type <mimeType>`
   (exit 3 = already known → see step 5).
   - Every file ineligible → `record --type shared_with_you_email --message-id <id> --status unsupported
     --reason "<mimeTypes>" --thread-id … --email-epoch-ms …` — labelled `wiki-ignored`, nothing to ingest.
   - Metadata or content refused (no permission) → `record --type shared_with_you_email --message-id <id>
     --file-id <fid> --status no_access --reason "<error>"` and tell the human (they request access; to retry,
     remove the entry's label and re-run).
5. **Dedupe:** a file id already in `file_ids` (an earlier share, a Gemini Doc) or cited by an existing source page
   (`grep -rl "<fid>" pages/source`) gets no new entry; offer it as an **update** of that source page.

Manifest row per file: key, file title, type (from mimeType), size, shared by, share date, the sharer's note
(first line), or the skip reason.

## Ask

Option label `[Shared] <file title> (<Doc|Sheet|Slides|Form|PDF|…>)`; description: shared by, date, size, note
snippet. When one email shares several files, they are vetted **one by one** — one option per file (multiSelect).
Declined files → `set-status --message-id <message id>:<fid> --status skipped`. The message is labelled
`wiki-ignored` only when every file of it is declined or unsupported (`pending_labels` works this out).

## Extract (one subagent per selected file, read-only, never writes files)

- Docs / Slides / Forms / text / CSV / Markdown → `read_file_content(fileId)`; read to the end (chunks if large).
- Sheets → `read_file_content`; summarise tabs, columns, row counts and the key numbers rather than copying tables.
- PDF / Office → `download_file_content` into a **scratch dir outside the vault**, then
  `llm-wiki prep convert <scratch file> --output <scratch>/converted --images-dir <scratch>/images`
  (wiki-ingest's Drive-binary path); read the converted `.md`.
- Images → `download_file_content` to scratch and read visually.
- Forms → if the connector returns no questions, report it and ask the human for an export.

Digest: what the file is (purpose, author/owner, date, status — draft/final), key claims and numbers, decisions and
action items, people → `pages/person/*.md` (unmatched listed separately), affected wiki pages, the sharer's note,
and links inside the file (**not fetched**; important ones listed for the human).

## Ingest (main session, one file at a time)

Follow the `wiki-ingest` skill as a **linked Drive source**:
- `source_type` by content (`internal_doc` / `article` / `other`); `url` = `webViewLink`;
  `sources: ["[<file title>](<webViewLink>)"]`; no `raw/` path.
- `## Provenance`: Drive `fileId`, `mimeType`, owner, shared by + share date, the share email's message id and
  thread id, and the re-fetch call (`Drive read_file_content(fileId="…")`, or `download_file_content` + docling for
  binaries).
- Re-sharing an already-ingested file updates its source page (bump `updated`), never a duplicate.
- Discard the scratch dir afterwards.
- After the ingest: `set-status --message-id <message id>:<fid> --status ingested`.
