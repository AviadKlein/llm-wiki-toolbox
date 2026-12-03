"""``llm-wiki fm …`` subcommands.

Exit codes: 0 ok · 1 validation errors / refused write · 2 bad usage or vault error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Optional

from pydantic import TypeAdapter

from llm_wiki_toolbox import style
from llm_wiki_toolbox.frontmatter.ops import FrontmatterError, Issue, check_vault, format_page, patch_frontmatter, set_frontmatter
from llm_wiki_toolbox.frontmatter.spec import kind_card, render_kinds, render_spec, render_tree
from llm_wiki_toolbox.vault import Vault, VaultError


def register(groups: argparse._SubParsersAction) -> None:
    """Add the ``fm`` command group to the top-level parser."""
    fm = groups.add_parser("fm", help="page frontmatter: kinds, spec, set, patch, check, format, dirs")
    commands = fm.add_subparsers(dest="command", required=True)

    def add(name: str, handler: Callable[[argparse.Namespace, Vault], int], help_text: str) -> argparse.ArgumentParser:
        parser = commands.add_parser(name, help=help_text, description=help_text)
        parser.add_argument("--vault", type=Path, help="vault folder (default: found by walking up from the page path or cwd)")
        parser.set_defaults(handler=lambda args: _run(args, handler))
        return parser

    add("kinds", _kinds, "List this vault's kinds, the hierarchy and how to choose a kind.")
    spec = add("spec", _spec, "Everything about one kind: fields, placement, filename, body sections, example payload.")
    spec.add_argument("kind")
    spec.add_argument("--json", action="store_true", help="machine-readable output")
    tree = add("tree", _tree, "Show a page's parent chain and its children.")
    tree.add_argument("path")
    for name, help_text in (
        ("set", "Create or replace a page's frontmatter from a JSON object of content fields (stdin or --json)."),
        ("patch", 'Change a page\'s frontmatter: JSON {"set": {...}, "add": {field: [...]}, "remove": {field: [...]}}.'),
    ):
        parser = add(name, _set if name == "set" else _patch, help_text)
        parser.add_argument("path")
        parser.add_argument("--json", dest="payload", help="payload as a string (default: read stdin)")
        parser.add_argument("--today", type=dt.date.fromisoformat, default=dt.date.today(), help=argparse.SUPPRESS)
    check = add("check", _check, "Validate pages (default --all) and report errors grouped by field.")
    check.add_argument("paths", nargs="*")
    check.add_argument("--all", action="store_true", help="every page in the vault (also checks id uniqueness)")
    check.add_argument("--against", metavar="REF", help="also fail when a page's id differs from git REF (e.g. HEAD)")
    check.add_argument("--json", action="store_true", help="machine-readable output")
    check.add_argument("--strict", action="store_true", help="warnings also fail")
    fmt = add("format", _format, "Re-render frontmatter canonically, adding missing id/vault. Invalid pages are skipped.")
    fmt.add_argument("paths", nargs="*")
    fmt.add_argument("--all", action="store_true")
    fmt.add_argument("--dry-run", action="store_true")
    schema = add("schema", _schema, "Export JSON Schema for one kind or all kinds.")
    schema.add_argument("--kind")
    dirs = add("dirs", _dirs, "Compare page folders with kinds.py: missing kind folders, folders no kind owns, case clashes.")
    dirs.add_argument("--create", action="store_true", help="create the missing kind folders")
    dirs.add_argument("--json", action="store_true", help="machine-readable output")


# ------------------------------------------------------------------------------------------------


def _resolve(raw: str, vault: Optional[Vault]) -> Path:
    """A path argument is cwd-relative, unless only the vault-relative reading points somewhere real."""
    candidate = Path(raw).expanduser()
    if candidate.is_absolute() or vault is None:
        return candidate.resolve()
    in_vault = vault.root / raw
    if (in_vault.exists() and not candidate.exists()) or (in_vault.parent.is_dir() and not candidate.parent.is_dir()):
        return in_vault.resolve()
    return candidate.resolve()


def _run(args: argparse.Namespace, handler: Callable[[argparse.Namespace, Vault], int]) -> int:
    try:
        if args.vault is not None:
            vault = Vault.from_root(args.vault)
        else:
            raw_paths = [p for p in [getattr(args, "path", None), *getattr(args, "paths", [])] if p]
            vault = Vault.discover(_resolve(raw_paths[0], None).parent if raw_paths else Path.cwd())
        return handler(args, vault)
    except VaultError as error:
        print(style.prefixed(f"error: {error}", sys.stderr), file=sys.stderr)
        return 2
    except FrontmatterError as error:
        print(style.paint("refused — nothing written:", "red", "bold", stream=sys.stderr), file=sys.stderr)
        print(str(error), file=sys.stderr)
        return 1
    except (json.JSONDecodeError, TypeError) as error:
        print(style.prefixed(f"error: bad payload: {error}", sys.stderr), file=sys.stderr)
        return 2


def _relative(vault: Vault, raw: str) -> str:
    return vault.relative(_resolve(raw, vault))


def _payload(args: argparse.Namespace) -> Any:
    text = args.payload if args.payload is not None else sys.stdin.read()
    return json.loads(text)


def folder_report(vault: Vault) -> dict[str, list[str]]:
    """Kind folders that don't exist, page folders no kind owns, and folders differing only by case."""
    expected = set(vault.folders.values())
    tops = sorted({Path(folder).parts[0] for folder in expected})
    existing = set()
    for top in tops:
        base = vault.root / top
        if base.is_dir():
            existing.add(top)
            existing.update(p.relative_to(vault.root).as_posix() for p in base.rglob("*")
                            if p.is_dir() and not any(part.startswith(".") for part in p.relative_to(vault.root).parts))
    ancestors = {"/".join(Path(folder).parts[:i]) for folder in expected for i in range(1, len(Path(folder).parts))}
    orphans = sorted(folder for folder in existing - expected - ancestors
                     if not any(folder.startswith(f"{owned}/") for owned in expected))
    by_case: dict[str, list[str]] = {}
    for folder in sorted(existing | expected):
        by_case.setdefault(folder.casefold(), []).append(folder)
    return {
        "missing": sorted(expected - existing),
        "orphaned": orphans,
        "case_clashes": [" / ".join(group) for group in by_case.values() if len(group) > 1],
    }


def _dirs(args: argparse.Namespace, vault: Vault) -> int:
    report = folder_report(vault)
    if args.create:
        for folder in report["missing"]:
            (vault.root / folder).mkdir(parents=True, exist_ok=True)
        report["created"], report["missing"] = report["missing"], []
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for label in ("created", "missing", "orphaned", "case_clashes"):
            for item in report.get(label, []):
                print(f"{label}: {item}")
        if not any(report[label] for label in ("missing", "orphaned", "case_clashes")):
            print(style.prefixed(f"ok: {len(vault.folders)} kind folder(s) match"))
    return 1 if any(report[label] for label in ("missing", "orphaned", "case_clashes")) else 0


def _kinds(args: argparse.Namespace, vault: Vault) -> int:
    print(render_kinds(vault))
    return 0


def _spec(args: argparse.Namespace, vault: Vault) -> int:
    kind = vault.by_kind.get(args.kind)
    if kind is None:
        raise VaultError(f"unknown kind {args.kind!r}; this vault defines: {', '.join(vault.by_kind)}")
    print(json.dumps(kind_card(kind, vault), indent=2, ensure_ascii=False) if args.json else render_spec(kind, vault))
    return 0


def _tree(args: argparse.Namespace, vault: Vault) -> int:
    print(render_tree(vault, _relative(vault, args.path)))
    return 0


def _set(args: argparse.Namespace, vault: Vault) -> int:
    relative = _relative(vault, args.path)
    model = set_frontmatter(vault, relative, _payload(args), args.today)
    print(style.prefixed(f"ok: {relative} [{model.kind}] id={model.id}"))
    return 0


def _patch(args: argparse.Namespace, vault: Vault) -> int:
    relative = _relative(vault, args.path)
    model = patch_frontmatter(vault, relative, _payload(args), args.today)
    print(style.prefixed(f"ok: {relative} [{model.kind}] id={model.id} updated={model.updated}"))
    return 0


def _targets(args: argparse.Namespace, vault: Vault) -> Optional[list[str]]:
    if args.all or not args.paths:
        return None
    return [_relative(vault, raw) for raw in args.paths]


def _check(args: argparse.Namespace, vault: Vault) -> int:
    targets = _targets(args, vault)
    issues = check_vault(vault, targets, args.against)
    errors = [issue for issue in issues if issue.severity == "error"]
    warnings = [issue for issue in issues if issue.severity == "warning"]
    if args.json:
        print(json.dumps([issue.model_dump() for issue in issues], indent=2, ensure_ascii=False))
    else:
        for issue in issues:
            print(style.paint(str(issue), "yellow" if issue.severity == "warning" else "red"))
        checked = len(targets) if targets is not None else len(vault.page_paths())
        failing = len({issue.path for issue in errors})
        print(f"\n{checked} page(s) checked: {failing} with errors ({len(errors)} errors), {len(warnings)} warning(s)")
        if len(issues) > 10:
            by_field = Counter(re.sub(r"\.\d+(?=\.|$)", "[]", issue.field) or "(page)" for issue in errors)
            print("errors by field: " + ", ".join(f"{field}={count}" for field, count in by_field.most_common()))
    return 1 if errors or (args.strict and warnings) else 0


def _format(args: argparse.Namespace, vault: Vault) -> int:
    targets = _targets(args, vault) or vault.page_paths()
    changed, skipped = [], []
    for relative in targets:
        did_change, issues = format_page(vault, relative, dry_run=args.dry_run)
        if did_change:
            changed.append(relative)
        if any(issue.severity == "error" for issue in issues):
            skipped.append(relative)
    verb = "would change" if args.dry_run else "changed"
    for relative in changed:
        print(f"{verb}: {relative}")
    print(f"\n{len(targets)} page(s): {len(changed)} {verb}, {len(skipped)} skipped as invalid (see `llm-wiki fm check`)")
    return 1 if skipped else 0


def _schema(args: argparse.Namespace, vault: Vault) -> int:
    if args.kind and args.kind not in vault.by_kind:
        raise VaultError(f"unknown kind {args.kind!r}; this vault defines: {', '.join(vault.by_kind)}")
    kinds = [vault.by_kind[args.kind]] if args.kind else list(vault.kinds)
    schemas = {kind.kind_name(): TypeAdapter(kind).json_schema() for kind in kinds}
    print(json.dumps(schemas if not args.kind else schemas[args.kind], indent=2, ensure_ascii=False))
    return 0
