"""End-to-end: Claude Code hook payloads through ``llm-wiki trace hook`` into ``queries.jsonl``."""
from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Optional
from unittest import mock

from llm_wiki_toolbox.cli import main
from llm_wiki_toolbox.trace.store import STATE_ENV, assemble, load_events, validate_vault
from tests.helpers import git, make_vault

SESSION = "11111111-2222-3333-4444-555555555555"


class TestClaudeHooks(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.vault = make_vault(base, with_git=True).resolve()
        self.project = base / "elsewhere"
        self.project.mkdir()
        self.env = mock.patch.dict(os.environ, {STATE_ENV: str(base / "state")})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    # ----------------------------------------------------------------------------------------

    def hook(self, event: str, prompt_id: str = "p1", **fields: Any) -> str:
        payload = {"session_id": SESSION, "prompt_id": prompt_id, "transcript_path": "/nonexistent/t.jsonl",
                   "cwd": str(self.project), "hook_event_name": event, **fields}
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(out):
            self.assertEqual(main(["trace", "hook", "claude", event]), 0)
        return out.getvalue()

    def ask(self, question: str, prompt_id: str = "p1") -> None:
        self.hook("UserPromptExpansion", prompt_id, expansion_type="slash_command", command_name="wiki-query",
                  command_args=question, prompt=f"/wiki-query {question}")
        self.hook("UserPromptSubmit", prompt_id, prompt=f"/wiki-query {question}")

    def read(self, relative: str, prompt_id: str = "p1", **extra: Any) -> None:
        self.hook("PostToolUse", prompt_id, tool_name="Read",
                  tool_input={"file_path": str(self.vault / relative), **extra}, tool_response={})

    def stop(self, message: str, prompt_id: str = "p1", active: bool = False) -> str:
        return self.hook("Stop", prompt_id, last_assistant_message=message, stop_hook_active=active)

    def only_trace(self):
        traces = assemble(load_events(self.vault))
        self.assertEqual(len(traces), 1)
        return next(iter(traces.values()))

    # ----------------------------------------------------------------------------------------

    def test_full_query_is_traced(self) -> None:
        (self.vault / "pages/person/jane-doe.md").write_text("changed\n", encoding="utf-8")
        self.ask("what is alpha?")
        self.read("pages/project/alpha.md")
        self.read("pages/person/jane-doe.md", offset=1, limit=5)
        self.hook("PostToolUse", tool_name="Grep", tool_input={"pattern": "Build", "path": str(self.vault / "pages")},
                  tool_response={"filenames": [str(self.vault / "pages/task/build.md")]})
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": f"cd {self.vault} && head -3 raw/notes.md"},
                  tool_response={"stdout": "raw notes\n"})
        self.assertEqual(self.stop("Alpha is active ([a](pages/project/alpha.md)); raw/notes.md."), "")
        trace = self.only_trace()
        self.assertEqual(trace.start.prompt, "what is alpha?")
        self.assertEqual(trace.start.git_head, git(self.vault, "rev-parse", "HEAD").strip())
        self.assertTrue(trace.start.git_dirty)
        self.assertEqual(trace.start.session.turn_id, "p1")
        self.assertEqual(trace.start.cwd, str(self.project))
        self.assertEqual([(r.path, r.tool, r.partial, r.dirty, r.page_id) for r in trace.reads], [
            ("pages/project/alpha.md", "Read", False, False, "a000000001"),
            ("pages/person/jane-doe.md", "Read", True, True, None),
            ("raw/notes.md", "Bash", True, False, None),
        ])
        self.assertEqual([(s.tool, s.scope, s.hits) for s in trace.searches],
                         [("Grep", "pages", ("pages/task/build.md",))])
        self.assertEqual((trace.end.status, trace.end.cited, trace.end.cited_unread, trace.end.warned),
                         ("completed", ("pages/project/alpha.md", "raw/notes.md"), (), False))
        self.assertEqual(validate_vault(self.vault), [])

    def test_cited_but_not_read_warns_once_then_closes(self) -> None:
        self.ask("who builds?")
        self.read("pages/project/alpha.md")
        feedback = json.loads(self.stop("See pages/task/build.md and pages/project/alpha.md"))
        self.assertEqual(feedback["hookSpecificOutput"]["hookEventName"], "Stop")
        self.assertEqual(feedback["hookSpecificOutput"]["additionalContext"],
                         "wiki-query trace: 1 citation never read and never seen in search output: pages/task/build.md. "
                         "Verify the claims resting on them with a targeted grep or a partial Read (offset/limit), "
                         "not whole files, or mark those citations as unverified.")
        self.assertIsNone(self.only_trace().end)
        self.read("pages/task/build.md")
        self.assertEqual(self.stop("See pages/task/build.md and pages/project/alpha.md", active=True), "")
        end = self.only_trace().end
        self.assertEqual((end.cited_unread, end.warned), ((), True))
        self.assertEqual(validate_vault(self.vault), [])

    def test_citations_of_warned_answer_and_follow_up_are_combined(self) -> None:
        self.ask("who builds?")
        self.read("pages/project/alpha.md")
        self.assertNotEqual(self.stop("Alpha (pages/project/alpha.md) is built by pages/task/build.md"), "")
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": f"cd {self.vault} && head -3 pages/task/build.md"},
                  tool_response={"stdout": "x\n"})
        self.assertEqual(self.stop("Checked pages/task/build.md; also see pages/person/jane-doe.md", active=True), "")
        end = self.only_trace().end
        self.assertEqual(end.cited, ("pages/project/alpha.md", "pages/task/build.md", "pages/person/jane-doe.md"))
        self.assertEqual(end.cited_unread, ("pages/person/jane-doe.md",))
        self.assertEqual(validate_vault(self.vault), [])

    def test_interrupt_after_warning_keeps_warned_answer_citations(self) -> None:
        self.ask("who builds?", "p1")
        self.read("pages/project/alpha.md", "p1")
        self.stop("pages/project/alpha.md and pages/task/build.md", "p1")
        self.hook("UserPromptSubmit", "p2", prompt="stop")
        end = self.only_trace().end
        self.assertEqual((end.status, end.cited, end.cited_unread),
                         ("interrupted", ("pages/project/alpha.md", "pages/task/build.md"), ("pages/task/build.md",)))

    def test_ignored_warning_is_recorded_as_a_gap(self) -> None:
        self.ask("who builds?")
        self.read("pages/project/alpha.md")
        self.assertNotEqual(self.stop("pages/task/build.md"), "")
        self.assertEqual(self.stop("pages/task/build.md", active=True), "")
        self.assertEqual(self.only_trace().end.cited_unread, ("pages/task/build.md",))

    def test_citation_seen_in_search_output_is_recorded_but_not_warned(self) -> None:
        self.ask("who builds?")
        self.hook("PostToolUse", tool_name="Bash",
                  tool_input={"command": f"cd {self.vault} && grep -ril build pages"},
                  tool_response={"stdout": "pages/task/build.md\n"})
        self.assertEqual(self.stop("See pages/task/build.md"), "")
        end = self.only_trace().end
        self.assertEqual((end.cited_unread, end.warned), (("pages/task/build.md",), False))

    def test_long_gap_list_is_summarised(self) -> None:
        for index in range(6):
            (self.vault / f"pages/person/p{index}.md").write_text("x\n", encoding="utf-8")
        self.ask("people?")
        self.read("pages/project/alpha.md")
        answer = " ".join(f"pages/person/p{index}.md" for index in range(6))
        feedback = json.loads(self.stop(answer))["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(feedback, "wiki-query trace: 6 citations never read and never seen in search output "
                                   "(e.g. pages/person/p0.md, pages/person/p1.md, pages/person/p2.md). Don't read them: "
                                   "mark every citation you neither read nor saw in search output as unverified.")

    def test_reads_from_earlier_query_in_session_count(self) -> None:
        self.ask("q1", "p1")
        self.read("pages/task/build.md", "p1")
        self.stop("ok", "p1")
        self.ask("q2", "p2")
        self.read("pages/project/alpha.md", "p2")
        self.assertEqual(self.stop("pages/task/build.md", "p2"), "")
        traces = list(assemble(load_events(self.vault)).values())
        self.assertEqual([t.end.cited_unread for t in traces], [(), ()])

    def test_prompt_without_wiki_query_traces_nothing(self) -> None:
        self.hook("UserPromptSubmit", prompt="explain alpha")
        self.read("pages/project/alpha.md")
        self.stop("pages/project/alpha.md")
        self.assertFalse((self.vault / "queries.jsonl").exists())

    def test_interrupted_query_is_closed_by_next_prompt(self) -> None:
        self.ask("q1", "p1")
        self.read("pages/project/alpha.md", "p1")
        self.hook("UserPromptSubmit", "p2", prompt="never mind")
        self.read("pages/task/build.md", "p2")
        trace = self.only_trace()
        self.assertEqual((trace.end.status, [r.path for r in trace.reads]), ("interrupted", ["pages/project/alpha.md"]))

    def test_query_with_no_vault_reads_writes_nothing(self) -> None:
        self.ask("hello?")
        self.stop("no citations")
        self.assertFalse((self.vault / "queries.jsonl").exists())

    def test_filed_synthesis_is_recorded_and_tagged_in_log(self) -> None:
        log = "# log\n\n## [2026-11-07] query | q\n- synthesis: syntheses/alpha-summary.md\n\n## [2026-11-06] ingest | x\n"
        self.ask("summarise alpha")
        self.read("pages/project/alpha.md")
        (self.vault / "syntheses/alpha-summary.md").write_text("body\n", encoding="utf-8")
        (self.vault / "log.md").write_text(log, encoding="utf-8")
        self.assertEqual(self.stop("Filed, from pages/project/alpha.md"), "")
        trace = self.only_trace()
        self.assertEqual(trace.end.synthesis, "syntheses/alpha-summary.md")
        self.assertEqual((self.vault / "log.md").read_text(encoding="utf-8"),
                         log.replace("alpha-summary.md\n", f"alpha-summary.md\n- query: {trace.query_id}\n", 1))

    def test_bad_payload_never_fails_and_is_logged(self) -> None:
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO("{not json")), contextlib.redirect_stdout(out):
            self.assertEqual(main(["trace", "hook", "claude", "PostToolUse"]), 0)
        self.assertEqual(out.getvalue(), "")
        errors = Path(os.environ[STATE_ENV]) / "trace-errors.log"
        self.assertIn("trace hook claude PostToolUse", errors.read_text(encoding="utf-8"))


class TestCursorHooks(unittest.TestCase):
    """Provisional: synthetic payloads until fresh Cursor captures replace them (plan §7 phase 3)."""

    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.vault = make_vault(base, with_git=True).resolve()
        self.transcript = base / "t.jsonl"
        self.env = mock.patch.dict(os.environ, {STATE_ENV: str(base / "state")})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    def hook(self, event: str, **fields: Any) -> str:
        payload = {"conversation_id": "c1", "generation_id": "g1", "transcript_path": str(self.transcript),
                   "workspace_roots": [str(self.vault)], **fields}
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(out):
            self.assertEqual(main(["trace", "hook", "cursor", event]), 0)
        return out.getvalue()

    def test_query_traced_and_stdout_is_empty_object(self) -> None:
        self.assertEqual(self.hook("beforeSubmitPrompt", prompt="/wiki-query what is alpha?"), "{}\n")
        self.hook("postToolUse", tool_name="Read", tool_input={"file_path": str(self.vault / "pages/project/alpha.md")})
        self.transcript.write_text(json.dumps({"role": "assistant", "content": "See pages/task/build.md"}) + "\n",
                                   encoding="utf-8")
        self.assertEqual(self.hook("stop", status="completed"), "{}\n")
        trace = next(iter(assemble(load_events(self.vault)).values()))
        self.assertEqual((trace.end.cited_unread, trace.end.warned), (("pages/task/build.md",), False))

    def test_missing_transcript_closes_with_error(self) -> None:
        self.hook("beforeSubmitPrompt", prompt="/wiki-query q")
        self.hook("postToolUse", tool_name="Read", tool_input={"file_path": str(self.vault / "pages/project/alpha.md")})
        self.hook("stop", status="completed")
        end = next(iter(assemble(load_events(self.vault)).values())).end
        self.assertEqual((end.status, end.cited), ("error", ()))


if __name__ == "__main__":
    unittest.main()
