"""``llm-wiki skills list|install|status|update|uninstall`` — the agent skills bundled with the toolbox.

Vault skills (wiki-ingest, wiki-prep, wiki-commit, wiki-errata, wiki-design, and the gmail add-on's
wiki-gmail-sync) install into the vault's ``.claude/skills/`` and ``.cursor/skills/``; user skills
(wiki-query) into the same folders under your home. Installed copies carry ``llm_wiki_version`` and
are tracked in a lock file; a copy you edited is never overwritten unless you pass ``--force``
(the old file goes to the trash first).
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Optional

from llm_wiki_toolbox import style
from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_FINDINGS, EXIT_OK, EXIT_USAGE, emit, warn
from llm_wiki_toolbox.skills.installer import AGENT_DIRS, CATALOG, Scope, SkillError, describe, install, status, uninstall
from llm_wiki_toolbox.vault import VaultError, resolve_root


def _vault(args: argparse.Namespace, required: bool) -> Optional[Path]:
    try:
        return resolve_root(args.vault)
    except VaultError as error:
        if required:
            raise SkillError(str(error)) from error
        return None


def _agents(raw: str) -> list[str]:
    agents = [agent.strip() for agent in raw.split(",") if agent.strip()]
    if not agents or any(agent not in AGENT_DIRS for agent in agents):
        raise SkillError(f"--agents takes a comma-separated subset of {sorted(AGENT_DIRS)}, got {raw!r}")
    return agents


def _select(names: list[str], scope: Optional[Scope], addons: list[str]) -> dict[Scope, list[str]]:
    """Group the requested skills by scope; no names = every skill of the scope (add-ons only with --with)."""
    for name in names:
        if name not in CATALOG:
            raise SkillError(f"unknown skill {name!r}; bundled: {sorted(CATALOG)}")
    if not names:
        chosen_scope: Scope = scope or "vault"
        names = [n for n, info in CATALOG.items() if info.scope == chosen_scope and (info.addon is None or info.addon in addons)]
    groups: dict[Scope, list[str]] = {}
    for name in names:
        groups.setdefault(scope or CATALOG[name].scope, []).append(name)
    return groups


def _report(results: dict, as_json: bool, dry_run: bool) -> None:
    payload = {name: result.as_dict() for name, result in results.items()}
    if as_json:
        emit({"dry_run": dry_run, "skills": payload})
        return
    for name, parts in payload.items():
        summary = ", ".join(f"{len(paths)} {label.replace('_', ' ')}" for label, paths in parts.items()) or "nothing to do"
        print(f"{name}: {summary}" + (" (dry run)" if dry_run else ""))
        for path in parts.get("skipped_modified", []):
            print(f"  kept your edited copy: {path}  (--force replaces it; the old file goes to the trash)")


def _install(args: argparse.Namespace) -> int:
    groups = _select(args.names, args.scope, args.with_addons)
    results = {}
    for scope, names in groups.items():
        results.update(install(names, _agents(args.agents), scope, _vault(args, scope == "vault"), args.force, args.dry_run))
    _report(results, args.json, args.dry_run)
    return EXIT_FINDINGS if any(r.skipped_modified for r in results.values()) else EXIT_OK


def _status(args: argparse.Namespace) -> int:
    report: dict[str, dict] = {}
    for scope in ([args.scope] if args.scope else ["vault", "user"]):
        vault = _vault(args, required=args.scope == "vault")
        if scope == "vault" and vault is None:
            continue
        report.update({name: {"scope": scope, **row} for name, row in status(scope, vault, args.names or None).items()})
    if args.json:
        emit(report)
    elif not report:
        print("no skills installed; run `llm-wiki skills install`")
    else:
        for name, row in sorted(report.items()):
            shown = style.paint(f"{row['status']:8}", "green" if row["status"] == "current" else "yellow")
            print(f"{style.bold(f'{name:16}')} {row['scope']:5} {shown} {row.get('installed_version') or ''}")
    return EXIT_OK if report and all(row["status"] == "current" for row in report.values()) else EXIT_FINDINGS


def _update(args: argparse.Namespace) -> int:
    results = {}
    for scope in ([args.scope] if args.scope else ["vault", "user"]):
        vault = _vault(args, required=args.scope == "vault")
        if scope == "vault" and vault is None:
            continue
        for name, row in status(scope, vault).items():
            if row["status"] in ("outdated", "missing") or (row["status"] == "modified" and args.force):
                results.update(install([name], row.get("agents") or sorted(AGENT_DIRS), scope, vault, args.force, args.dry_run))
            elif row["status"] == "modified":
                print(f"{name}: modified copy kept (run with --force to replace it)")
    _report(results, args.json, args.dry_run)
    return EXIT_OK


def _uninstall(args: argparse.Namespace) -> int:
    results = {}
    for scope, names in _select(args.names, args.scope, []).items():
        results.update(uninstall(names, scope, _vault(args, scope == "vault"), args.dry_run))
    _report(results, args.json, args.dry_run)
    return EXIT_OK


def _list(args: argparse.Namespace) -> int:
    vault = _vault(args, required=False)
    installed: dict[str, str] = {}
    for scope in ("vault", "user"):
        if scope == "vault" and vault is None:
            continue
        installed.update({name: row["status"] for name, row in status(scope, vault).items()})
    rows = [{"name": name, "scope": info.scope, "addon": info.addon, "installed": installed.get(name, "missing"),
             "description": describe(name)} for name, info in CATALOG.items()]
    if args.json:
        emit({"skills": rows})
    else:
        for row in rows:
            addon = f" [add-on: {row['addon']}]" if row["addon"] else ""
            print(f"{row['name']:16} {row['scope']:5} {row['installed']:8}{addon}")
    return EXIT_OK


def _guard(handler):  # type: ignore[no-untyped-def]
    def run(args: argparse.Namespace) -> int:
        try:
            return handler(args)
        except SkillError as error:
            warn(f"ERROR: {error}")
            return EXIT_ENVIRONMENT if "vault" in str(error) else EXIT_USAGE
    return run


def register(groups: argparse._SubParsersAction) -> None:
    skills = groups.add_parser("skills", help="install and update the bundled agent skills", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = skills.add_subparsers(dest="command", required=True)

    def add(name: str, handler, help_text: str, names: bool = True) -> argparse.ArgumentParser:  # type: ignore[no-untyped-def]
        parser = commands.add_parser(name, help=help_text)
        if names:
            parser.add_argument("names", nargs="*", help="skill names (default: every skill of the scope)")
        parser.add_argument("--vault", type=Path, help="vault folder or registered name (default: walk up from cwd)")
        parser.add_argument("--scope", choices=("vault", "user"), help="default: each skill's own scope")
        parser.add_argument("--json", action="store_true", help="one JSON object on stdout")
        parser.set_defaults(handler=_guard(handler))
        return parser

    add("list", _list, "bundled skills, their scope and install status", names=False)
    inst = add("install", _install, "install skills (vault skills into the vault, wiki-query into your home)")
    inst.add_argument("--agents", default="claude,cursor", help="comma-separated: claude, cursor (default: both)")
    inst.add_argument("--with", dest="with_addons", action="append", default=[], metavar="ADDON", help="include an add-on's skills (gmail)")
    inst.add_argument("--force", action="store_true", help="replace edited copies (old files go to the trash)")
    inst.add_argument("--dry-run", action="store_true")
    add("status", _status, "current / outdated / modified / missing per installed skill (exit 1 unless all current)")
    upd = add("update", _update, "refresh outdated skills; edited copies are kept unless --force", names=False)
    upd.add_argument("--force", action="store_true")
    upd.add_argument("--dry-run", action="store_true")
    rem = add("uninstall", _uninstall, "move installed copies to the trash and forget them")
    rem.add_argument("--dry-run", action="store_true")
