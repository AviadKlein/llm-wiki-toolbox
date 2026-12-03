"""``llm-wiki check [--staged]`` — the umbrella check used by the pre-commit hook and CI.

Without ``--staged`` (one vault): every page's frontmatter (errors fail; ids are compared with git
``HEAD``), ``index.md`` freshness, ``queries.jsonl`` and — when the vault tracks skills — skills
status (outdated skills are reported, not failed).

With ``--staged`` (the whole repo, every vault that has staged files): staged ``queries.jsonl``
blobs (the working copy may still be growing), staged pages, and an ``index.md`` freshness hint
(a warning: unstaged pages can make it look stale). Exit 1 on any failure.
"""
from __future__ import annotations

import argparse
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from llm_wiki_toolbox import style
from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_FINDINGS, EXIT_OK, emit, warn
from llm_wiki_toolbox.vault import Vault, VaultError, resolve_root

TRACE_FILE = "queries.jsonl"


@dataclass
class Finding:
    """One check's outcome."""

    vault: str
    check: str
    ok: bool
    detail: str = ""
    problems: list[str] = field(default_factory=list)
    warning: bool = False

    def as_dict(self) -> dict[str, object]:
        return {k: v for k, v in self.__dict__.items() if v not in ("", [], False) or k == "ok"}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)


def _has_head(root: Path) -> bool:
    return _git(root, "rev-parse", "--verify", "--quiet", "HEAD").returncode == 0


def check_pages(vault: Vault, paths: Optional[list[str]] = None) -> Finding:
    from llm_wiki_toolbox.frontmatter.ops import check_vault

    issues = check_vault(vault, paths, against="HEAD" if _has_head(vault.root) else None)
    errors = [str(issue) for issue in issues if issue.severity == "error"]
    warnings = sum(issue.severity == "warning" for issue in issues)
    checked = len(paths) if paths is not None else len(vault.page_paths())
    return Finding(vault.name, "pages", not errors, f"{checked} checked, {len(errors)} errors, {warnings} warnings", errors[:50])


def check_index(vault: Vault, warning: bool = False) -> Finding:
    from llm_wiki_toolbox.index import INDEX_FILE, render_index

    path = vault.root / INDEX_FILE
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    fresh = render_index(vault, current) == current
    return Finding(vault.name, "index", fresh or warning, "up to date" if fresh else "stale: run `llm-wiki index build`",
                   warning=warning and not fresh)


def check_trace(root: Path, name: str, blob: Optional[Path] = None) -> Optional[Finding]:
    from llm_wiki_toolbox.trace.store import validate_vault

    if blob is None and not (root / TRACE_FILE).is_file():
        return None
    problems = validate_vault(root, blob)
    return Finding(name, "queries", not problems, "ok" if not problems else f"{len(problems)} problem(s)", problems[:50])


def check_skills(root: Path, name: str) -> Optional[Finding]:
    from llm_wiki_toolbox.skills.installer import lock_path, status

    if not lock_path("vault", root).is_file():
        return None
    report = status("vault", root)
    bad = {skill: row["status"] for skill, row in report.items() if row["status"] != "current"}
    return Finding(name, "skills", True, "current" if not bad else ", ".join(f"{k}: {v}" for k, v in sorted(bad.items())),
                   warning=bool(bad))


def check_vault_root(root: Path) -> list[Finding]:
    vault = Vault.from_root(root)
    findings = [check_pages(vault), check_index(vault)]
    findings += [f for f in (check_trace(root, vault.name), check_skills(root, vault.name)) if f is not None]
    return findings


def staged_findings(start: Path) -> list[Finding]:
    """Findings for every vault with staged files in the repo around ``start``."""
    from llm_wiki_toolbox.trace.locate import vault_root_of

    top_out = _git(start, "rev-parse", "--show-toplevel")
    if top_out.returncode != 0:
        raise VaultError(f"{start} is not inside a git repository")
    top = Path(top_out.stdout.strip())
    names = [n for n in _git(top, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR").stdout.split("\0") if n]
    by_vault: dict[Path, list[str]] = {}
    for name in names:
        root = vault_root_of((top / name).parent)
        if root is not None:
            by_vault.setdefault(root, []).append((top / name).resolve().relative_to(root.resolve()).as_posix())
    findings: list[Finding] = []
    with tempfile.TemporaryDirectory() as scratch:
        for root, files in sorted(by_vault.items()):
            vault = Vault.from_root(root)
            if TRACE_FILE in files:
                blob = Path(scratch) / f"{vault.name}-{TRACE_FILE}"
                relative = (root / TRACE_FILE).resolve().relative_to(top.resolve()).as_posix()
                blob.write_bytes(subprocess.run(["git", "-C", str(top), "show", f":{relative}"], capture_output=True, check=True).stdout)
                findings.append(check_trace(root, vault.name, blob))  # type: ignore[arg-type]
            pages = [f for f in files if vault.kind_for_path(f) is not None]
            if pages:
                findings.append(check_pages(vault, pages))
            if pages or "index.md" in files:
                findings.append(check_index(vault, warning=True))
    return findings


def command(args: argparse.Namespace) -> int:
    try:
        findings = staged_findings(Path.cwd() if args.vault is None else resolve_root(args.vault)) if args.staged \
            else check_vault_root(resolve_root(args.vault))
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    failed = [f for f in findings if not f.ok]
    if args.json:
        emit({"ok": not failed, "findings": [f.as_dict() for f in findings]})
    else:
        for f in findings:
            mark = "✗" if not f.ok else "!" if f.warning else "✓"
            print(f"{style.mark(mark)} {style.bold(f.vault)}: {f.check} {style.dim('—')} {f.detail}")
            for problem in f.problems[:20]:
                print(f"    {style.bad(problem) if not f.ok else problem}")
        if args.staged and not findings:
            print("nothing staged in a vault")
    return EXIT_FINDINGS if failed else EXIT_OK


def register(groups: argparse._SubParsersAction) -> None:
    parser = groups.add_parser("check", help="umbrella check: pages, index, queries.jsonl, skills (pre-commit, CI)",
                               description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vault", type=Path, help="vault folder or registered name (default: walk up from cwd)")
    parser.add_argument("--staged", action="store_true", help="check only staged files, in every vault of the repo")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(handler=command)
