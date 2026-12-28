"""Keep the wiki-gmail-sync ledger and write Gemini meeting notes into ``<vault>/raw/assets/automated/``.

This is the ONLY sanctioned writer to ``raw/assets/automated/`` (see the vault's
``SCHEMA.md`` and the bundled ``wiki-gmail-sync`` skill). The LLM fetches
content through the Gmail / Google Drive MCP connectors and hands the raw JSON
results to ``llm-wiki gmail …``, which copies the Doc tabs verbatim — the model never
retypes meeting content.

Email types (``email_type`` on every ledger entry):
- ``gemini_notes``: Google Meet "Notes by Gemini" — an asset file is written (``write``).
- ``shared_with_you_email`` / ``general_email``: Gmail threads labelled ``wiki-candidate`` —
  linked sources, so only a ledger entry is recorded (``register``); nothing is written to ``raw/``.
  A shared-with-you entry is keyed ``<message id>:<drive file id>`` (one email can share several
  files); every other entry is keyed by the Gmail message id.

Inputs
------
- ``--email-json``: the result of ``Gmail.get_thread(threadId, PLAIN_TEXT)`` —
  ``{"id", "messages": [{"id", "threadId", "internalDate", "subject",
  "plaintextBody", ...}]}``.
- ``--doc-json``: the result of ``Drive.read_file_content(fileId)`` —
  ``{"fileContent", "title", "viewUrl"}``. When the MCP result overflows, the
  harness saves exactly this JSON to a file; pass that path.

Subcommands (``llm-wiki gmail <command> … [--vault V]``)
--------------------------------------------------------
    known-ids     [--rebuild]                       ids to exclude + Gmail high-water mark
    inspect-email --email-json P --message-id M     title / timestamps / Gemini problem check
    write         --email-json P --message-id M --doc-json P [--recapture]
    register      --type T --message-id M --thread-id T --subject S --email-epoch-ms E [--drive-file-id F --mime-type MT]
    record        --message-id M --status S --reason R [--type T] [--file-id F] [--thread-id T] [--email-epoch-ms E]
    set-status    --message-id KEY --status skipped|ingested|fetched
    mark-labeled  --label L --message-id M [M ...]  after Gmail mark-read + 'wiki-ingested' / 'wiki-ignored' label
    attach-images --message-id M --html P           save the Doc's screenshots to raw/images/ + link inline

Gemini Docs come in English or, when "notes were taken in Hebrew", with Hebrew tab headings
(``סיכום`` = full notes, ``תמליל`` = transcript). Both produce the same tabs; the asset records
``notes_language: en|he``. ``write --recapture`` replaces a ``gemini_error`` entry of the same message
(e.g. a Hebrew Doc recorded as "Doc has no Transcript tab" before Hebrew support); ``known-ids`` lists
those entries under ``gemini_errors``.

``attach-images`` takes ``Drive.download_file_content(fileId, exportMimeType="text/html")`` —
saved either as the raw ``.html`` page or as
``{"content": <base64 html>, "mimeType": "text/html", "id", "title"}``; the shape is detected, and
``--html-json`` is an alias of ``--html``. Raw HTML carries no Doc id, so the "is this the right Doc"
check is skipped (``id_check`` in the result). Gemini embeds on-screen
screenshots as data-URI images; ``read_file_content`` (text) drops them. Images are written to
``<vault>/raw/images/<asset stem>-fig-NNN.<ext>`` (the docling naming) — the only path outside
``raw/assets/automated/`` this add-on writes to.

Every subcommand prints one JSON object to stdout.

Exit codes (kept from ``gmail-sync.py`` so the skill text keeps working; they differ from the
toolbox-wide codes): 0 ok · 1 validation error (traceback) · 2 usage error · 3 duplicate
(nothing written) · 4 Gemini failure recorded (no asset written).
"""
