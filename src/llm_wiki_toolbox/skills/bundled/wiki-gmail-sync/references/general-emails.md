# Email type `general_email` — other `wiki-candidate` threads

Registry row in `SKILL.md`. Capture mode: **linked Gmail source** — nothing is written to `raw/`; `llm-wiki gmail` records
one ledger entry keyed by the labelled message id. The unit is the **whole thread**. Commands are
`llm-wiki gmail <subcommand> …`.

## Query

`label:wiki-candidate -label:wiki-ingested -label:wiki-ignored` — **no date filter** (a label can be added to an old
email). Hits that are Drive sharing notifications are `shared_with_you_email` instead (see `shared-with-you.md`).
Threads already in `wiki_candidate_thread_ids` are dropped (one entry per thread).

## Capture (inside Step 1, per new thread)

1. `get_thread(threadId, FULL_CONTENT)` once (inline result → see SKILL.md "Inline results"; never retype it).
2. `register --type general_email --message-id <labelled message id> --thread-id <tid> --subject "<subject>"
   --email-epoch-ms <internalDate of the labelled message>`.
3. Manifest row: subject, participants, date range, message count, **attachment list** (name, type, size; Drive
   links in the body count as attachments) and link count. No email content.

## Ask

Option label `[Email] <subject> <date>`; description: participants, message count, attachments count.
Then, for each selected thread with attachments, vet the **attachments one by one** (multiSelect, one option per
attachment):
- included Drive files / Drive links → fetched as linked Drive sources, exactly as in `shared-with-you.md`
  (eligibility by mimeType, Extract, Ingest), cross-linked from the email's source page;
- included binary Gmail attachments → the connector cannot download them: ask the human to save the file into
  `raw/assets/`; it is then ingested as an ordinary file source (wiki-ingest + wiki-prep) and cross-linked;
- excluded attachments → listed by name only on the source page.

## Extract (one subagent per selected thread, read-only)

Read every message of the thread (`get_thread(threadId, FULL_CONTENT)`) and return:

1. **What it is** — topic, participants (from → to/cc), date range.
2. **Decisions** and **action items** (owner, task, due date).
3. **Numbers, dates, definitions** stated.
4. **Open questions / disagreements.**
5. **People** → existing `pages/person/*.md`; unmatched names separately (with emails).
6. **Affected wiki pages.**
7. **Attachments** — the vetted list and what each contributes.
8. **Links** — never fetched. Drop signatures, unsubscribe and tracking links; list the important ones (title or
   anchor text, URL, why it matters) so the human can fetch the content behind them.
9. **Sensitive content** — personal/HR matters; flag for the human rather than recording.

## Ingest (main session, one thread at a time)

Follow the `wiki-ingest` skill as a **linked Gmail source**:
- `source_type: email`; `url` = `https://mail.google.com/mail/u/0/#all/<threadId>`;
  `sources: ["[<subject>](<url>)"]`; no `raw/` path.
- `## Provenance`: provider, `threadId`, the labelled message id, each message's `rfc822msgid`, participants,
  dates, and the re-fetch call `Gmail get_thread(threadId="…", messageFormat=FULL_CONTENT)`.
- `## Links not fetched` — the important links from the digest, with a note that the human should fetch them (and
  drop the content into `raw/` for a follow-up ingest). Repeat them in the final report to the human.
- A thread that already has a source page is updated (bump `updated`), never duplicated.
- After the ingest: `set-status --message-id <labelled message id> --status ingested`.
