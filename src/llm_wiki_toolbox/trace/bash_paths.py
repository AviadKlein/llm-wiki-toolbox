"""Turn a shell command into the files it read and the searches it ran (plan §3.1).

The hook gets the command string before the shell expands it, so this re-does the parts that matter:
split into simple commands, track a leading ``cd``, classify each program, expand globs. Anything it
can't follow (variables, ``$(…)``, back-ticks, here-docs, ``xargs``, ``find -exec``) or an unknown
program touching a vault path becomes a single fallback search holding the raw command.

Windows: agents there run Git Bash but often write native paths. ``C:\\Users\\x`` (unquoted, which
bash would mangle into ``C:Usersx``) is read as ``C:/Users/x``; Git Bash paths ``/c/Users/x`` are
mapped to ``C:/Users/x``; search output lines starting with a drive letter keep it.
"""
from __future__ import annotations

import glob
import re
import shlex
from pathlib import Path
from typing import Optional, Sequence

from pydantic import BaseModel, ConfigDict

from llm_wiki_toolbox.trace.locate import vault_root_of
from llm_wiki_toolbox.userdirs import IS_WINDOWS

READERS = frozenset({"cat", "bat", "less", "more", "nl", "head", "tail", "sed", "awk"})
SEARCHERS = frozenset({"rg", "grep", "egrep", "fgrep", "find", "ls", "fd", "tree"})
HIT_PRODUCERS = frozenset({"rg", "grep", "egrep", "fgrep", "find", "fd"})
PREFIXES = frozenset({"sudo", "command", "time", "nice", "builtin", "exec"})
SEPARATORS = frozenset({"|", "||", "&&", ";", "&", "|&"})
REDIRECTS = frozenset({">", ">>", "<", "2>", "&>", ">&", "2>>", "<>"})
VALUE_OPTIONS = {
    "head": frozenset({"-n", "-c"}),
    "tail": frozenset({"-n", "-c", "-s"}),
    "sed": frozenset({"-e", "-f", "-l"}),
    "awk": frozenset({"-F", "-v", "-f"}),
    "nl": frozenset({"-b", "-s", "-v", "-w", "-i", "-n"}),
    "bat": frozenset({"-l", "--language", "-r", "--line-range", "--style", "--theme"}),
}
UNFOLLOWABLE = re.compile(r"\$|`|<<|<\(")
WINDOWS_PATH = re.compile(r"(?<![\w/])[A-Za-z]:\\[^\s'\";&|<>]*")
MSYS_PATH = re.compile(r"^/([A-Za-z])(/.*)?$")
DRIVE_PREFIX = re.compile(r"^[A-Za-z]:[\\/]")
MAX_HITS = 200


class ShellRead(BaseModel):
    """One file whose content reached the model through a shell reader."""

    model_config = ConfigDict(frozen=True)
    path: Path
    partial: bool


class ShellSearch(BaseModel):
    """A search command (or an unparseable command) that touched a vault."""

    model_config = ConfigDict(frozen=True)
    scope: Optional[Path]
    hits: tuple[Path, ...]
    fallback: bool


class ParsedCommand(BaseModel):
    """What one Bash tool call did to vault files."""

    model_config = ConfigDict(frozen=True)
    reads: tuple[ShellRead, ...] = ()
    searches: tuple[ShellSearch, ...] = ()


def parse_command(command: str, cwd: Path, stdout: str = "") -> ParsedCommand:
    """Parse ``command`` (run in ``cwd``) into reads and searches of files inside a vault.

    Args:
        command: The raw command string from the Bash tool input.
        cwd: Directory the command ran in.
        stdout: The command's output; scanned in memory for searcher hits, never stored.
    """
    if not isinstance(command, str):
        raise TypeError(f"expected command as str, got {type(command).__name__}")
    if UNFOLLOWABLE.search(command) or re.search(r"\bxargs\b|-exec\b|-execdir\b", command):
        return _fallback(command, cwd)
    command = normalize_windows_paths(command)
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:  # unbalanced quotes: shlex is the only judge of shell quoting here
        return _fallback(command, cwd)
    reads: list[ShellRead] = []
    searches: list[ShellSearch] = []
    here = cwd
    for words in _simple_commands(tokens):
        words = _strip_prefixes(words)
        if not words:
            continue
        program = Path(words[0]).name
        arguments = words[1:]
        match program:
            case "cd":
                here = _resolve(arguments[0], here) if arguments else Path.home()
            case _ if program in READERS:
                if program == "sed" and any(a == "-i" or a.startswith("-i") for a in arguments):
                    continue  # in-place edit: a write, not a read
                partial = program in ("head", "tail") or (program == "sed" and "-n" in arguments)
                reads.extend(ShellRead(path=path, partial=partial) for path in _file_arguments(program, arguments, here))
            case _ if program in SEARCHERS:
                scope = next((p for p in _path_arguments(arguments, here) if p.exists() and vault_root_of(p) is not None), None)
                if scope is None and vault_root_of(here) is None:
                    continue
                hits = _hits(stdout, here) if program in HIT_PRODUCERS else ()
                searches.append(ShellSearch(scope=scope or here, hits=hits, fallback=False))
            case _:
                if any(vault_root_of(p) is not None for p in _path_arguments(arguments, here) if p.exists()):
                    return _fallback(command, cwd)
    return ParsedCommand(reads=tuple(dict.fromkeys(reads)), searches=tuple(searches))


# --------------------------------------------------------------------------------------------


def normalize_windows_paths(command: str) -> str:
    """Rewrite unquoted ``C:\\a\\b`` paths as ``C:/a/b`` so POSIX shell splitting keeps them intact."""
    return WINDOWS_PATH.sub(lambda match: match.group(0).replace("\\", "/"), command)


def msys_to_windows(word: str) -> str:
    """Git Bash path ``/c/Users/x`` → ``C:/Users/x``; anything else unchanged."""
    match = MSYS_PATH.match(word)
    return f"{match.group(1).upper()}:{match.group(2) or '/'}" if match else word


def hit_head(line: str) -> str:
    """The path at the start of a search-output line (``path:line:text``), keeping a drive letter."""
    if DRIVE_PREFIX.match(line):
        return line[:2] + line[2:].split(":", 1)[0].strip()
    return line.split(":", 1)[0].strip()


def _fallback(command: str, cwd: Path) -> ParsedCommand:
    """One search holding the raw command, scoped to the first vault the command points at."""
    command = normalize_windows_paths(command)
    candidates = [cwd, *(_resolve(word, cwd) for word in re.findall(r"[^\s'\"=]+", command) if "/" in word or "." in word)]
    scope = next((p for p in candidates if p.exists() and vault_root_of(p) is not None), None)
    return ParsedCommand(searches=() if scope is None else (ShellSearch(scope=scope, hits=(), fallback=True),))


def _simple_commands(tokens: Sequence[str]) -> list[list[str]]:
    """Split on separators and drop redirections together with their targets."""
    commands: list[list[str]] = [[]]
    skip_next = False
    for token in tokens:
        if skip_next:
            skip_next = False
        elif token in SEPARATORS:
            commands.append([])
        elif token in REDIRECTS or (token and set(token) <= set("<>&")):
            skip_next = True
        else:
            commands[-1].append(token)
    return [words for words in commands if words]


def _strip_prefixes(words: list[str]) -> list[str]:
    index = 0
    while index < len(words) and (words[index] in PREFIXES or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[index])):
        index += 1
    return words[index:]


def _resolve(word: str, here: Path) -> Path:
    path = Path(msys_to_windows(word) if IS_WINDOWS else word).expanduser()
    return path if path.is_absolute() else here / path


def _expand(word: str, here: Path) -> list[Path]:
    """Expand a glob word against ``here`` (the vault doesn't change between command and hook)."""
    target = _resolve(word, here)
    if glob.has_magic(word):
        return sorted(Path(match) for match in glob.glob(str(target), recursive=True))
    return [target]


def _path_arguments(arguments: Sequence[str], here: Path) -> list[Path]:
    return [path for word in arguments if not word.startswith("-") for path in _expand(word, here)]


def _file_arguments(program: str, arguments: Sequence[str], here: Path) -> list[Path]:
    """File operands of a reader: options and their values dropped, a sed/awk script operand skipped."""
    value_options = VALUE_OPTIONS.get(program, frozenset())
    operands: list[str] = []
    has_script_option = False
    skip_next = False
    for word in arguments:
        if skip_next:
            skip_next = False
        elif word in value_options:
            skip_next = True
            has_script_option = has_script_option or word in ("-e", "-f")
        elif word.startswith("-") and word != "-":
            continue
        else:
            operands.append(word)
    if program in ("sed", "awk") and not has_script_option:
        operands = operands[1:]
    return [path.resolve() for word in operands for path in _expand(word, here) if path.is_file() and vault_root_of(path)]


def _hits(stdout: str, here: Path) -> tuple[Path, ...]:
    """Vault files named at the start of output lines (``path:line:text``, ``path``, ``./path``)."""
    found: dict[Path, None] = {}
    for line in stdout.splitlines():
        head = hit_head(line)
        if not head:
            continue
        path = _resolve(head, here)
        if path.is_file() and vault_root_of(path) is not None:
            found[path.resolve()] = None
            if len(found) >= MAX_HITS:
                break
    return tuple(found)
