"""``llm-wiki sync`` — pull, merge, check and push a shared wiki repository in one step.

1. Refuse (exit 4) when tracked files have uncommitted changes — commit first (``wiki-commit``).
   Untracked files (e.g. raw assets waiting to be ingested) are fine.
2. ``git pull --rebase``. The merge drivers (registered here if missing) resolve frontmatter,
   ``index.md``, ``log.md`` and ``queries.jsonl``. If real conflicts remain the rebase stays in
   progress: the conflicted files are listed and sync exits 4 — resolve them (the ``wiki-sync``
   skill), ``git rebase --continue``, then run ``llm-wiki sync`` again.
3. Rebuild ``index.md`` in every vault of the repository (committed as ``sync: rebuild index``
   when it changed), then ``llm-wiki check`` each vault; any failure → exit 1, nothing pushed.
4. ``git push`` (never forced). Prints what others changed since the last sync.

Never force-pushes, resets, or drops commits.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Optional

from llm_wiki_toolbox import style
from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_FINDINGS, EXIT_NEEDS_HUMAN, EXIT_OK, emit, warn
from llm_wiki_toolbox.vault import KINDS_FILE, SCHEMA_FILE, VaultError, resolve_root

SKIP = {".git", ".llm-wiki", ".obsidian", "node_modules", ".venv", "raw"}


def _git(top: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(top), *args], capture_output=True, text=True, timeout=300, check=check)


def vaults_in(top: Path) -> list[Path]:
    """Every folder in the repository that holds ``SCHEMA.md`` and ``kinds.py``."""
    found = []
    for folder, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith("."))
        if SCHEMA_FILE in files and KINDS_FILE in files:
            found.append(Path(folder))
    return found


def _conflicted(top: Path) -> list[str]:
    return [line for line in _git(top, "diff", "--name-only", "--diff-filter=U").stdout.splitlines() if line]


def _rebasing(top: Path) -> bool:
    git_dir = Path(_git(top, "rev-parse", "--absolute-git-dir").stdout.strip())
    return (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists()


def _changed_by_others(top: Path, before: Optional[str], after: Optional[str]) -> list[str]:
    if not before or not after or before == after:
        return []
    rows = [line.split("\t") for line in _git(top, "diff", "--name-status", before, after).stdout.splitlines() if line]
    return [f"{row[0]} {row[-1]}" for row in rows if re.search(r"(^|/)(pages|syntheses)/", row[-1])]


def run_sync(start: Path, pull: bool = True, push: bool = True, dry_run: bool = False) -> tuple[int, dict[str, Any]]:
    from llm_wiki_toolbox.check import check_vault_root
    from llm_wiki_toolbox.index import INDEX_FILE, render_index
    from llm_wiki_toolbox.merge import ensure_merge_drivers
    from llm_wiki_toolbox.vault import Vault

    top_out = _git(start, "rev-parse", "--show-toplevel")
    if top_out.returncode != 0:
        return EXIT_ENVIRONMENT, {"status": "error", "error": f"{start} is not inside a git repository"}
    top = Path(top_out.stdout.strip())
    report: dict[str, Any] = {"repo": str(top), "dry_run": dry_run}
    if _rebasing(top):
        return EXIT_NEEDS_HUMAN, {**report, "status": "rebase_in_progress", "conflicts": _conflicted(top),
                                  "hint": "finish it (wiki-sync skill, then `git rebase --continue`) or `git rebase --abort`; then sync again"}
    dirty = [line[3:] for line in _git(top, "status", "--porcelain").stdout.splitlines() if line and not line.startswith("??")]
    if dirty:
        return EXIT_NEEDS_HUMAN, {**report, "status": "uncommitted_changes", "files": dirty,
                                  "hint": "commit them first (wiki-commit skill), then sync"}
    remote = _git(top, "remote").stdout.split()
    if not remote:
        return EXIT_ENVIRONMENT, {**report, "status": "no_remote", "hint": "add one: git remote add origin <url>"}
    report["drivers_registered"] = ensure_merge_drivers(top) if not dry_run else []
    upstream = _git(top, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}").stdout.strip() or None
    before = _git(top, "rev-parse", "@{upstream}").stdout.strip() if upstream else None

    if pull and upstream:
        if dry_run:
            _git(top, "fetch", "--quiet")
            counts = _git(top, "rev-list", "--left-right", "--count", "@{upstream}...HEAD").stdout.split()
            behind, ahead = (counts + ["0", "0"])[:2]
            return EXIT_OK, {**report, "status": "dry_run", "behind": int(behind), "ahead": int(ahead)}
        pulled = _git(top, "pull", "--rebase", "--quiet")
        if pulled.returncode != 0:
            conflicts = _conflicted(top)
            if conflicts or _rebasing(top):
                return EXIT_NEEDS_HUMAN, {**report, "status": "conflicts", "conflicts": conflicts,
                                          "hint": "resolve with the wiki-sync skill, `git add` them, `git rebase --continue`, then `llm-wiki sync`"}
            return EXIT_ENVIRONMENT, {**report, "status": "pull_failed", "error": (pulled.stderr or pulled.stdout).strip()}
    after = _git(top, "rev-parse", "@{upstream}").stdout.strip() if upstream else None
    report["changed_by_others"] = _changed_by_others(top, before, after)

    rebuilt = []
    findings: list[dict[str, Any]] = []
    for root in vaults_in(top):
        try:
            vault = Vault.from_root(root)
        except VaultError as error:
            findings.append({"vault": root.name, "check": "kinds.py", "ok": False, "detail": str(error).splitlines()[0]})
            continue
        index = root / INDEX_FILE
        current = index.read_text(encoding="utf-8") if index.is_file() else ""
        fresh = render_index(vault, current)
        if fresh != current and not dry_run:
            index.write_text(fresh, encoding="utf-8", newline="\n")
            rebuilt.append(index.relative_to(top).as_posix())
        findings += [f.as_dict() for f in check_vault_root(root)]
    if rebuilt:
        _git(top, "add", "--", *rebuilt)
        committed = _git(top, "commit", "-q", "-m", "sync: rebuild index")
        if committed.returncode != 0:
            return EXIT_FINDINGS, {**report, "status": "commit_failed", "error": (committed.stderr or committed.stdout).strip(),
                                   "hint": "the rebuilt index.md is staged; fix the problem and commit it, then sync again"}
    report["index_rebuilt"] = rebuilt
    report["checks"] = findings
    if any(not f["ok"] for f in findings):
        return EXIT_FINDINGS, {**report, "status": "check_failed", "hint": "fix the findings, commit, then sync again; nothing was pushed"}

    if push:
        args = ["push", "--quiet"] if upstream else ["push", "--quiet", "-u", remote[0], "HEAD"]
        pushed = _git(top, *args)
        if pushed.returncode != 0:
            return EXIT_NEEDS_HUMAN, {**report, "status": "push_rejected", "error": (pushed.stderr or pushed.stdout).strip(),
                                      "hint": "someone pushed in the meantime: run `llm-wiki sync` again"}
        report["pushed"] = True
    return EXIT_OK, {**report, "status": "synced"}


def command(args: argparse.Namespace) -> int:
    try:
        start = resolve_root(args.vault) if args.vault else Path.cwd()
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    code, report = run_sync(start, pull=not args.push_only, push=not args.pull_only, dry_run=args.dry_run)
    if args.json:
        emit(report)
        return code
    status = report.get("status")
    if status == "synced":
        print(f"{style.mark('✓')} synced" + (" (pushed)" if report.get("pushed") else " (pull only)"))
        for line in report.get("changed_by_others", []):
            print(f"  from others: {line}")
        for path in report.get("index_rebuilt", []):
            print(f"  rebuilt {path}")
    elif status == "dry_run":
        print(f"behind {report['behind']}, ahead {report['ahead']} (after fetch); nothing changed")
    else:
        print(f"{style.mark('✗')} {style.bad(status)}: {report.get('error') or report.get('hint', '')}")
        for name in report.get("conflicts", []) or report.get("files", []):
            print(f"  {name}")
        for finding in report.get("checks", []):
            if not finding["ok"]:
                print(f"  {finding['vault']}: {finding['check']} — {finding.get('detail', '')}")
    return code


def register(groups: argparse._SubParsersAction) -> None:
    parser = groups.add_parser("sync", help="pull --rebase, merge, rebuild index, check, push", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vault", type=Path, help="a vault inside the repository (default: cwd)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--pull-only", action="store_true", help="pull and check; do not push")
    mode.add_argument("--push-only", action="store_true", help="check and push; do not pull")
    parser.add_argument("--dry-run", action="store_true", help="fetch and report ahead/behind; change nothing")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(handler=command)
