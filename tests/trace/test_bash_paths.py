"""Tests for turning shell commands into vault reads and searches (plan §3.1).

The table holds command shapes taken from real wiki transcripts, rewritten against the fixture vault.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.trace.bash_paths import hit_head, msys_to_windows, normalize_windows_paths, parse_command
from tests.helpers import make_vault


class TestParseCommand(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.outside = Path(self.temp.name).resolve()
        self.vault = make_vault(self.outside).resolve()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def reads(self, command: str, cwd: Path | None = None) -> list[tuple[str, bool]]:
        parsed = parse_command(command, cwd or self.vault)
        return [(r.path.relative_to(self.vault).as_posix(), r.partial) for r in parsed.reads]

    def test_real_command_table(self) -> None:
        v = self.vault
        table = [
            ("cat pages/project/alpha.md", [("pages/project/alpha.md", False)]),
            (f'cd {v}; head -25 "pages/task/build.md"', [("pages/task/build.md", True)]),
            (f"cd {v} && cat -n raw/notes.md", [("raw/notes.md", False)]),
            ("sed -n '1,40p' pages/person/jane-doe.md", [("pages/person/jane-doe.md", True)]),
            ("tail -n 5 pages/project/alpha.md pages/task/build.md",
             [("pages/project/alpha.md", True), ("pages/task/build.md", True)]),
            ("cat pages/*/*.md | head -50", [("pages/person/jane-doe.md", False), ("pages/project/alpha.md", False),
                                             ("pages/task/build.md", False)]),
            ("awk '/Alpha/ {print}' pages/project/alpha.md", [("pages/project/alpha.md", False)]),
            ("cat pages/project/alpha.md 2>/dev/null > /tmp/out.txt", [("pages/project/alpha.md", False)]),
            ("sed -i '' 's/a/b/' pages/project/alpha.md", []),
            ("cat pages/project/missing.md", []),
        ]
        for command, expected in table:
            with self.subTest(command=command):
                self.assertEqual(self.reads(command), expected)

    def test_cd_then_relative_path_from_outside(self) -> None:
        self.assertEqual(self.reads(f"cd {self.vault}/pages && cat project/alpha.md", cwd=self.outside),
                         [("pages/project/alpha.md", False)])

    def test_reader_outside_any_vault_is_ignored(self) -> None:
        (self.outside / "notes.txt").write_text("x\n", encoding="utf-8")
        parsed = parse_command("cat notes.txt", self.outside)
        self.assertEqual((parsed.reads, parsed.searches), ((), ()))

    def test_grep_with_hits_from_stdout(self) -> None:
        stdout = "pages/project/alpha.md:3:Alpha\npages/task/build.md\nnot-a-file:1:x\n"
        parsed = parse_command("grep -ril -E 'alpha|build' pages syntheses | head -15", self.vault, stdout)
        self.assertEqual(parsed.reads, ())
        self.assertEqual(len(parsed.searches), 1)
        self.assertEqual(parsed.searches[0].scope, self.vault / "pages")
        self.assertEqual([h.relative_to(self.vault).as_posix() for h in parsed.searches[0].hits],
                         ["pages/project/alpha.md", "pages/task/build.md"])

    def test_grep_pattern_word_is_not_taken_as_scope(self) -> None:
        parsed = parse_command("grep -i -B2 -A8 'brain' pages/project/alpha.md | head -50", self.vault)
        self.assertEqual(parsed.searches[0].scope, self.vault / "pages/project/alpha.md")

    def test_ls_piped_to_grep_is_a_search(self) -> None:
        parsed = parse_command(f'cd {self.vault}; ls pages/person | grep -iE "jane"', self.outside)
        self.assertEqual([s.scope for s in parsed.searches], [self.vault / "pages/person", self.vault])
        self.assertEqual(parsed.reads, ())

    def test_unfollowable_commands_fall_back_to_one_search(self) -> None:
        for command in (
            'for f in pages/person/*.md; do head -3 "$f"; done',
            "F=pages/project/alpha.md && cat $F",
            "cat $(ls pages/project/*.md)",
            "find pages -name '*.md' -exec cat {} +",
            "ls pages | xargs cat",
            "python3 - <<'EOF'\nprint(open('pages/project/alpha.md').read())\nEOF",
        ):
            with self.subTest(command=command):
                parsed = parse_command(command, self.vault)
                self.assertEqual(parsed.reads, ())
                self.assertEqual([(s.scope, s.fallback) for s in parsed.searches], [(self.vault, True)])

    def test_unknown_program_on_vault_path_falls_back(self) -> None:
        parsed = parse_command(f"llm-wiki fm check {self.vault}/pages/project/alpha.md", self.outside)
        self.assertEqual([s.fallback for s in parsed.searches], [True])
        self.assertEqual(parsed.searches[0].scope, self.vault / "pages/project/alpha.md")

    def test_unbalanced_quote_falls_back(self) -> None:
        parsed = parse_command("cat 'pages/project/alpha.md", self.vault)
        self.assertEqual([s.fallback for s in parsed.searches], [True])

    def test_non_str_command_raises(self) -> None:
        with self.assertRaises(TypeError) as cm:
            parse_command(["cat"], self.vault)  # type: ignore[arg-type]
        self.assertEqual(str(cm.exception), "expected command as str, got list")


if __name__ == "__main__":
    unittest.main()


class TestWindowsPaths(unittest.TestCase):
    def test_unquoted_backslash_paths_become_forward_slashes(self) -> None:
        self.assertEqual(normalize_windows_paths(r"cd C:\Users\me\vault && cat raw\notes.md"),
                         r"cd C:/Users/me/vault && cat raw\notes.md")
        self.assertEqual(normalize_windows_paths(r'head -3 D:\w\a.md; cat "E:\x y\b.md"'),
                         r'head -3 D:/w/a.md; cat "E:/x y\b.md"')
        self.assertEqual(normalize_windows_paths("cat a:b pages/x.md"), "cat a:b pages/x.md")

    def test_git_bash_drive_paths(self) -> None:
        self.assertEqual(msys_to_windows("/c/Users/me/vault"), "C:/Users/me/vault")
        self.assertEqual(msys_to_windows("/d"), "D:/")
        self.assertEqual(msys_to_windows("/usr/bin"), "/usr/bin")

    def test_search_output_keeps_the_drive_letter(self) -> None:
        self.assertEqual(hit_head("C:/Users/me/vault/pages/x.md:3:text"), "C:/Users/me/vault/pages/x.md")
        self.assertEqual(hit_head(r"C:\v\pages\x.md:3:text"), r"C:\v\pages\x.md")
        self.assertEqual(hit_head("pages/x.md:3:text"), "pages/x.md")
