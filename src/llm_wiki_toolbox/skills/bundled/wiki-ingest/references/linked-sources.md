# Linked sources (Gmail & Google Drive)

A **linked source** is ingested *by reference*: the email or Drive file stays where it lives and the
`source` page cites it with a **titled link that embeds a stable identifier**. Nothing is copied into
`raw/`.

Two rules:
1. **One `url:`, two jobs.** The link is clickable for the human *and* the agent's re-fetch handle:
   the identifier is inside it (Gmail `threadId` / `rfc822msgid`, Drive `fileId`). A `## Provenance`
   body section repeats the raw ids and the exact connector call, in case a URL format changes.
2. **Every stored link is titled**: `[<title>](<url>)`, never a bare URL.

## Step 0 — prep

- **Gmail**: text; nothing to prep.
- **Drive**: check `mimeType` (`get_file_metadata`).
  - Google-native doc or text/markdown → read it directly in Step 1.
  - A binary docling handles (PDF, Office, HTML, EPUB, …) → `download_file_content` into a
    **scratch folder outside the vault**, then convert it there:
    ```bash
    llm-wiki prep convert <scratch>/<file> --output <scratch>/converted --images-dir <scratch>/images
    ```
    Read the converted `.md`; delete the scratch folder after the ingest.

## Step 1 — read

- **Gmail**: find the thread (the id/link given, or `search_threads`), then
  `get_thread(threadId, messageFormat=FULL_CONTENT)` and read every message — the **whole thread** is
  the unit. Record subject, participants, dates, `threadId`, each message's `rfc822msgid`.
- **Drive**: the converted `.md` if prep ran, else `read_file_content(fileId)`. Record `name`,
  `mimeType`, `webViewLink`, `fileId`.

## Step 3 — the source page

- `source_type`: `email` for Gmail; for Drive pick by content (`internal_doc`, `article`, …).
- `url`: the bare canonical link —
  - Gmail thread: `https://mail.google.com/mail/u/0/#all/<threadId>`
  - Gmail message: `https://mail.google.com/mail/u/0/#search/rfc822msgid:<msgid>`
  - Drive: the file's `webViewLink`.
- `sources: ["[<title>](<url>)"]` — the same URL, titled. No `raw/` path.
- Body section `## Provenance`: provider, raw ids, participants/owner, date, and the re-fetch call,
  e.g. `Gmail get_thread(threadId="…", messageFormat=FULL_CONTENT)` or
  `Drive read_file_content(fileId="…")`.

## Example — a Gmail thread

The human says "ingest the email to Dana about the hackathon budget".

1. `search_threads(query="to:dana hackathon")` → thread `18c0ffee0000abcd`; `get_thread(...)`.
2. Takeaways; pause.
3. Body of `pages/source/hackathon-budget.md`, then:
   ```bash
   llm-wiki fm set pages/source/hackathon-budget.md <<'JSON'
   {"title": "Hackathon budget", "summary": "Request and approval of the prize budget for the team hackathon.",
    "tags": ["hackathon"], "source_type": "email",
    "url": "https://mail.google.com/mail/u/0/#all/18c0ffee0000abcd",
    "sources": ["[Hackathon budget](https://mail.google.com/mail/u/0/#all/18c0ffee0000abcd)"],
    "links": []}
   JSON
   ```
   with
   ```markdown
   ## Provenance

   - Provider: Gmail (thread ingested whole)
   - threadId: `18c0ffee0000abcd`
   - Participants: you@example.com → dana@example.com
   - Date: 2026-07-29
   - Re-fetch: `Gmail get_thread(threadId="18c0ffee0000abcd", messageFormat=FULL_CONTENT)`
   ```
4. Related pages, `fm check`, `index build`, `log append` as usual. `git status` shows nothing new
   under `raw/`.

`llm-wiki assets status` does not track linked sources (it reconciles `raw/assets/` only); that is
expected.
