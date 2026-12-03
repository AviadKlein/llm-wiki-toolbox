"""Vault lifecycle: ``llm-wiki init``, ``setup``, ``doctor``, ``upgrade``.

- ``init <dir> --name N`` — a new vault: starter files, ``.llm-wiki/vault.toml``, managed
  ``.gitignore`` / ``.gitattributes`` blocks, Obsidian attachment settings, skills, git (+ hook,
  remote, LFS), registry entry. ``init <dir> --adopt`` adds only the missing *tooling* files to an
  existing vault and never touches its content (``SCHEMA.md``, ``kinds.py``, pages, index, log).
- ``setup`` — once per clone, per machine: checks the toolbox version against the vault's pin,
  enables the committed git hook, registers the vault, installs user-level hooks and wiki-query.
  Never changes committed files.
- ``doctor`` — one line per check (✓ ok, ! hint, ✗ problem); exit 1 on any ✗.
- ``upgrade`` — after installing a newer toolbox: bumps the pin, refreshes skills, the git hook
  and the managed blocks. Leaves the changes uncommitted for review (``wiki-commit``).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

from llm_wiki_toolbox import __version__, config, gitfiles, style, vaultconf
from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_FINDINGS, EXIT_OK, EXIT_USAGE, emit, warn
from llm_wiki_toolbox.fsops import read_text, write_text_atomic
from llm_wiki_toolbox.vault import KINDS_FILE, SCHEMA_FILE, Vault, VaultError, resolve_root

INSTALL_HINT = "uv tool install --force 'llm-wiki-toolbox[all] @ <your toolbox source>@v<version>'"
OBSIDIAN_HINTS = {"attachmentFolderPath": "raw/images", "useMarkdownLinks": True, "newLinkFormat": "relative"}
CLAUDE_PERMISSION = "Bash(llm-wiki *)"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)


def _in_repo(root: Path) -> bool:
    return shutil.which("git") is not None and _git(root, "rev-parse", "--show-toplevel").returncode == 0


def _register_drivers(root: Path, done: list[str]) -> None:
    """Register the page/index merge drivers in this clone's .git/config."""
    from llm_wiki_toolbox.merge import ensure_merge_drivers

    top = Path(_git(root, "rev-parse", "--show-toplevel").stdout.strip())
    if changed := ensure_merge_drivers(top):
        done.append(f"merge drivers registered in .git/config ({', '.join(changed)})")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", text.casefold()).strip("-") or "vault"


# --------------------------------------------------------------------------------------------
# small writers (each returns a short description of what changed, or None)
# --------------------------------------------------------------------------------------------


def merge_json_file(path: Path, update: Callable[[dict[str, Any]], dict[str, Any]], dry_run: bool) -> Optional[str]:
    """Apply ``update`` to a JSON object file (created when absent); never rewrites an unparseable file."""
    current: dict[str, Any] = {}
    if path.is_file():
        try:
            current = json.loads(read_text(path) or "{}")
        except json.JSONDecodeError:
            return f"skipped {path.name}: not valid JSON"
    new = update(json.loads(json.dumps(current)))
    if new == current:
        return None
    if not dry_run:
        write_text_atomic(path, json.dumps(new, indent=2, ensure_ascii=False) + "\n")
    return f"{'updated' if current else 'created'} {path.name}"


def obsidian_hints(root: Path, dry_run: bool) -> Optional[str]:
    """Point Obsidian's pasted images at raw/images with relative markdown links — only unset keys."""
    def update(data: dict[str, Any]) -> dict[str, Any]:
        for key, value in OBSIDIAN_HINTS.items():
            data.setdefault(key, value)
        return data
    return merge_json_file(root / ".obsidian" / "app.json", update, dry_run)


def claude_permission(root: Path, dry_run: bool) -> Optional[str]:
    """Let Claude Code run ``llm-wiki …`` in this vault without asking each time."""
    def update(data: dict[str, Any]) -> dict[str, Any]:
        allow = data.setdefault("permissions", {}).setdefault("allow", [])
        if CLAUDE_PERMISSION not in allow:
            allow.append(CLAUDE_PERMISSION)
        return data
    return merge_json_file(root / ".claude" / "settings.json", update, dry_run)


# --------------------------------------------------------------------------------------------
# init
# --------------------------------------------------------------------------------------------


def init(args: argparse.Namespace) -> int:
    from llm_wiki_toolbox import scaffold
    from llm_wiki_toolbox.hooks import HookError, change_git
    from llm_wiki_toolbox.skills.installer import CATALOG, install

    root = args.dir.expanduser().resolve()
    agents = [a.strip() for a in args.agents.split(",") if a.strip()]
    if any(agent not in ("claude", "cursor") for agent in agents):
        warn(f"ERROR: --agents takes claude and/or cursor, got {args.agents!r}")
        return EXIT_USAGE
    if not args.adopt and root.exists() and any(root.iterdir()):
        warn(f"ERROR: {root} is not empty; to add the toolbox to an existing vault use `llm-wiki init {args.dir} --adopt`")
        return EXIT_ENVIRONMENT
    if args.adopt and not (root / SCHEMA_FILE).is_file():
        warn(f"ERROR: --adopt needs an existing vault ({root / SCHEMA_FILE} not found)")
        return EXIT_ENVIRONMENT
    name = args.name or _vault_name(root)
    if not scaffold.NAME_RE.match(name):
        warn(f"ERROR: --name must be a lowercase slug, got {name!r}")
        return EXIT_USAGE
    done: list[str] = []
    notes: list[str] = []
    dry = args.dry_run

    if not args.adopt:
        written = scaffold.write_starter(root, name, dry_run=dry)
        done += [f"created {item}" for item in written["created"]]
    existing = vaultconf.load(root)
    settings = existing or vaultconf.VaultConfig(name=name, agents=agents, addons=args.with_addons)
    if args.lfs:
        settings.files.lfs = sorted(set(settings.files.lfs) | set(vaultconf.DEFAULT_LFS))
    if existing is None or args.lfs:
        done.append(f"{'updated' if existing else 'created'} {vaultconf.CONFIG_FILE}")
        if not dry:
            vaultconf.save(root, settings)
    done += [f"updated {f} (managed block)" for f in gitfiles.apply(root, settings.files, dry)]
    if not args.adopt and (note := obsidian_hints(root, dry)):
        done.append(f"{note} (.obsidian: pasted images go to raw/images)")
    if "claude" in settings.agents and (note := claude_permission(root, dry)):
        done.append(f"{note} (.claude: allow `llm-wiki …`)")

    skills = [n for n, info in CATALOG.items() if info.scope == "vault" and (info.addon is None or info.addon in settings.addons)]
    results = install(skills, settings.agents, "vault", root, dry_run=dry)
    kept = [path for result in results.values() for path in result.skipped_modified]
    written_skills = sum(bool(result.written) for result in results.values())
    done.append(f"installed {written_skills} skill(s) for {', '.join(settings.agents)}")
    notes += [f"kept your edited skill file {path}" for path in kept]

    if not args.no_git and shutil.which("git"):
        if not _in_repo(root):
            if not dry:
                root.mkdir(parents=True, exist_ok=True)
                _git(root, "init", "-q", "-b", "main")
            done.append("git init")
            if args.remote:
                if not dry:
                    _git(root, "remote", "add", "origin", args.remote)
                done.append(f"remote origin → {args.remote}")
        elif args.remote:
            notes.append("--remote ignored: the folder is already inside a git repository")
        if not dry:
            try:
                hook = change_git(root, install=True)
                done.append(f"git hook: {hook['action']}")
                if hook.get("note"):
                    notes.append(hook["note"])
            except HookError as error:
                notes.append(str(error))
            if _in_repo(root):
                _register_drivers(root, done)
        if settings.files.lfs:
            if _git(root, "lfs", "version").returncode == 0:
                if not dry:
                    _git(root, "lfs", "install", "--local")
                done.append("git lfs enabled for this repo")
            else:
                notes.append("Git LFS is not installed; [files] lfs patterns take effect once it is (`git lfs install`)")
    elif not args.no_git:
        notes.append("git not found: no repository created")

    if args.ci == "github" and not dry and _in_repo(root):
        from llm_wiki_toolbox.ci import write_workflow

        workflow = write_workflow(root)
        done.append(f"CI workflow: {workflow['action']} ({workflow['path']})")
        if workflow.get("setup"):
            notes.append("CI needs a deploy key and a variable — see `llm-wiki ci --help`")

    if not args.no_register and not dry:
        try:
            config.add_vault(name, root, make_default=args.default)
            done.append(f"registered as `{name}` (llm-wiki vaults)")
        except config.ConfigError as error:
            notes.append(f"not registered: {error}")

    if not args.adopt and not dry:
        from llm_wiki_toolbox.index import render_index
        from llm_wiki_toolbox.log import append_entry, git_user, render_entry
        import datetime as dt

        vault = Vault.from_root(root)
        write_text_atomic(root / "index.md", render_index(vault, read_text(root / "index.md")))
        append_entry(root, render_entry(dt.date.today(), "init", f"vault {name} created",
                                        [("toolbox", __version__), ("agents", ", ".join(settings.agents))], git_user(root)))

    report = {"vault": str(root), "name": name, "adopt": args.adopt, "dry_run": dry, "done": done, "notes": notes}
    if args.json:
        emit(report)
    else:
        for line in done:
            print(f"{style.mark('✓')} {line}")
        for line in notes:
            print(f"{style.mark('!')} {line}")
        if not args.adopt:
            print(f"\n{style.heading('Next:')} open {root} in Claude Code or Cursor and run /wiki-design to shape kinds.py.")
        elif not (root / KINDS_FILE).is_file():
            print(f"\n{style.heading('Next:')} this vault has no kinds.py yet — run /wiki-design to create it.")
    return EXIT_OK


def _vault_name(root: Path) -> str:
    from llm_wiki_toolbox.vaults import declared_name

    return declared_name(root) if root.is_dir() else _slug(root.name)


# --------------------------------------------------------------------------------------------
# setup
# --------------------------------------------------------------------------------------------


def _pin_problem(settings: vaultconf.VaultConfig) -> Optional[str]:
    if vaultconf.satisfies(__version__, settings.toolbox):
        return None
    return (f"this vault is pinned to llm-wiki-toolbox {settings.toolbox}; you have {__version__}. "
            f"Install a matching version: {INSTALL_HINT}")


def setup(args: argparse.Namespace) -> int:
    from llm_wiki_toolbox.hooks import GIT_MARKER, HookError, change_agent, git_status
    from llm_wiki_toolbox.skills.installer import install

    try:
        root = resolve_root(args.vault)
        settings = vaultconf.load(root)
    except (VaultError, vaultconf.VaultConfigError) as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    if settings is None:
        warn(f"ERROR: {root} has no {vaultconf.CONFIG_FILE}; add the toolbox with `llm-wiki init {root} --adopt`")
        return EXIT_ENVIRONMENT
    if problem := _pin_problem(settings):
        warn(f"ERROR: {problem}")
        return EXIT_ENVIRONMENT
    done: list[str] = []
    notes: list[str] = []
    if _in_repo(root):
        try:
            state = git_status(root)
        except HookError as error:
            state = {"status": "unavailable", "note": str(error)}
        if state["status"] == "not-enabled":
            top = Path(_git(root, "rev-parse", "--show-toplevel").stdout.strip())
            hooks_dir = Path(state["path"]).parent.relative_to(top).as_posix()
            _git(top, "config", "--local", "core.hooksPath", hooks_dir)
            done.append(f"enabled the committed git hook (core.hooksPath = {hooks_dir})")
        elif state["status"] == "installed":
            done.append("git hook already enabled")
        elif state["status"] == "missing":
            notes.append("no llm-wiki pre-commit hook in the repo; `llm-wiki upgrade` writes it (then commit it)")
        else:
            notes.append(f"git hook: {state['status']} {state.get('path', '')} — see `llm-wiki hooks status git`".strip())
        _register_drivers(root, done)
    try:
        config.add_vault(settings.name, root)
        done.append(f"registered `{settings.name}` → {root}")
    except config.ConfigError as error:
        notes.append(f"not registered: {error} (use `llm-wiki vaults add {root} --name <other>`)")
    if not args.no_user:
        for agent in settings.agents:
            try:
                result = change_agent(agent, install=True)  # type: ignore[arg-type]
                done.append(f"{agent} trace hooks: {result['action']}")
            except HookError as error:
                notes.append(f"{agent} hooks: {error}")
        query = install(["wiki-query"], settings.agents, "user", None)["wiki-query"]
        done.append("wiki-query (user skill): " + ("installed" if query.written else "up to date"))
        notes += [f"kept your own copy of {path} (replace with `llm-wiki skills install wiki-query --force`)"
                  for path in query.skipped_modified]
    if args.json:
        emit({"vault": str(root), "done": done, "notes": notes})
    else:
        for line in done:
            print(f"{style.mark('✓')} {line}")
        for line in notes:
            print(f"{style.mark('!')} {line}")
    return EXIT_OK


# --------------------------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------------------------


def doctor(args: argparse.Namespace) -> int:
    from llm_wiki_toolbox.check import check_index, check_pages, check_trace
    from llm_wiki_toolbox.hooks import HookError, agent_status, git_status
    from llm_wiki_toolbox.skills.installer import lock_path, status as skills_status

    rows: list[dict[str, str]] = []

    def add(mark: str, check: str, detail: str) -> None:
        rows.append({"mark": mark, "check": check, "detail": detail})

    add("✓" if shutil.which("git") else "✗", "git", shutil.which("git") or "not found — install git")
    add("✓" if shutil.which("uv") else "!", "uv", shutil.which("uv") or "not found — needed to install/upgrade the toolbox")
    add("✓", "toolbox", __version__)
    add("✓" if importlib.util.find_spec("docling") else "!", "extra [docling]",
        "installed" if importlib.util.find_spec("docling") else "not installed — `prep convert` unavailable")
    add("✓" if importlib.util.find_spec("anthropic") else "!", "extra [caption]",
        "installed" if importlib.util.find_spec("anthropic") else "not installed — figures are not captioned")
    add("✓" if os.environ.get("ANTHROPIC_API_KEY") else "!", "ANTHROPIC_API_KEY",
        "set" if os.environ.get("ANTHROPIC_API_KEY") else "not set (captioning also works with `ant auth login`)")

    root: Optional[Path] = None
    try:
        root = resolve_root(args.vault)
    except VaultError as error:
        add("!", "vault", f"{error}")
    settings = None
    if root is not None:
        add("✓", "vault", str(root))
        try:
            settings = vaultconf.load(root)
        except vaultconf.VaultConfigError as error:
            add("✗", "vault.toml", str(error).splitlines()[0])
        if settings is None and not any(r["check"] == "vault.toml" for r in rows):
            add("!", "vault.toml", f"missing — run `llm-wiki init {root} --adopt`")
        elif settings is not None:
            problem = _pin_problem(settings)
            add("✗" if problem else "✓", "toolbox pin", problem or f"{settings.toolbox} ok")
        try:
            vault = Vault.from_root(root)
            add("✓", "kinds.py", f"{len(vault.kinds)} kinds")
            for finding in (check_pages(vault), check_index(vault)):
                add("✓" if finding.ok else "✗", finding.check, finding.detail)
            if (trace := check_trace(root, vault.name)) is not None:
                add("✓" if trace.ok else "✗", "queries.jsonl", trace.detail)
        except VaultError as error:
            add("✗", "kinds.py", str(error).splitlines()[0])
        if lock_path("vault", root).is_file():
            bad = {k: v["status"] for k, v in skills_status("vault", root).items() if v["status"] != "current"}
            add("!" if bad else "✓", "skills", ", ".join(f"{k}: {v}" for k, v in bad.items()) or "current")
        else:
            add("!", "skills", "none installed — `llm-wiki skills install`")
        if _in_repo(root):
            try:
                state = git_status(root)
                add("✓" if state["status"] == "installed" else "!", "git hook", f"{state['status']} ({state['path']})")
            except HookError as error:
                add("!", "git hook", str(error))
            from llm_wiki_toolbox.merge import drivers_registered

            top = Path(_git(root, "rev-parse", "--show-toplevel").stdout.strip())
            add("✓" if drivers_registered(top) else "!", "merge drivers",
                "registered" if drivers_registered(top) else "not registered in this clone — run `llm-wiki setup`")
            remote = _git(root, "remote", "get-url", "origin")
            if remote.returncode != 0:
                add("!", "remote", "no `origin` — collaborators need one (`git remote add origin <url>`)")
            else:
                counts = _git(root, "rev-list", "--left-right", "--count", "@{upstream}...HEAD")
                if counts.returncode == 0:
                    behind, ahead = counts.stdout.split()
                    add("✓", "remote", f"{remote.stdout.strip()} (ahead {ahead}, behind {behind} since last fetch)")
                else:
                    add("!", "remote", f"{remote.stdout.strip()} (no upstream branch yet)")
        else:
            add("!", "git", "the vault is not in a git repository")
        registered = config.registered()
        match = [n for n, p in registered.items() if p.resolve() == root.resolve()]
        add("✓" if match else "!", "registry", f"registered as {match[0]}" if match else f"not registered — `llm-wiki vaults add {root}`")
    for agent in (settings.agents if settings else ["claude", "cursor"]):
        try:
            state = agent_status(agent)  # type: ignore[arg-type]
            add("✓" if state["status"] == "installed" else "!", f"{agent} hooks",
                state["status"] + ("" if state["status"] == "installed" else f" — `llm-wiki hooks install {agent}`"))
        except HookError as error:
            add("!", f"{agent} hooks", str(error))
    if settings and "gmail" in settings.addons:
        add("!", "gmail add-on", "needs the Gmail and Google Drive connectors in your agent (not checkable here)")
    if args.json:
        emit({"ok": not any(r["mark"] == "✗" for r in rows), "checks": rows})
    else:
        width = max(len(r["check"]) for r in rows)
        for r in rows:
            print(f"{style.mark(r['mark'])} {style.bold(r['check'].ljust(width))}  {r['detail']}")
    return EXIT_FINDINGS if any(r["mark"] == "✗" for r in rows) else EXIT_OK


# --------------------------------------------------------------------------------------------
# upgrade
# --------------------------------------------------------------------------------------------

# (applies to vaults pinned below this version, description, function(root, dry_run) -> changes)
MIGRATIONS: list[tuple[str, str, Callable[[Path, bool], list[str]]]] = []


def upgrade(args: argparse.Namespace) -> int:
    from llm_wiki_toolbox.hooks import HookError, change_git
    from llm_wiki_toolbox.skills.installer import install, lock_path, status as skills_status

    try:
        root = resolve_root(args.vault)
        settings = vaultconf.load(root)
    except (VaultError, vaultconf.VaultConfigError) as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    if settings is None:
        warn(f"ERROR: {root} has no {vaultconf.CONFIG_FILE}; run `llm-wiki init {root} --adopt` first")
        return EXIT_ENVIRONMENT
    floor = re.match(r"\s*>=\s*([\d.]+)", settings.toolbox)
    if floor and vaultconf.version_tuple(__version__) < vaultconf.version_tuple(floor.group(1)):
        warn(f"ERROR: this toolbox ({__version__}) is older than the vault's pin {settings.toolbox}; install a newer one: {INSTALL_HINT}")
        return EXIT_ENVIRONMENT
    dry = args.dry_run
    done: list[str] = []
    notes: list[str] = []
    old_pin, new_pin = settings.toolbox, vaultconf.pin_for(__version__)
    for applies_below, description, migrate in MIGRATIONS:
        if floor and vaultconf.version_tuple(floor.group(1)) < vaultconf.version_tuple(applies_below):
            done += [f"migration ({description}): {change}" for change in migrate(root, dry)]
    if new_pin != old_pin:
        done.append(f"toolbox pin {old_pin} → {new_pin}")
        if not dry:
            vaultconf.save(root, settings.model_copy(update={"toolbox": new_pin}))
    if lock_path("vault", root).is_file():
        for name, row in skills_status("vault", root).items():
            if row["status"] in ("outdated", "missing"):
                install([name], row.get("agents") or settings.agents, "vault", root, dry_run=dry)
                done.append(f"skill {name}: updated")
            elif row["status"] == "modified":
                notes.append(f"skill {name}: you edited it — kept (`llm-wiki skills update --force` replaces it)")
    done += [f"{name}: managed block refreshed" for name in gitfiles.apply(root, settings.files, dry)]
    if _in_repo(root):
        if not dry:
            _register_drivers(root, done)
        try:
            hook = change_git(root, install=True, dry_run=dry)
            if hook["action"] != "unchanged":
                done.append(f"git hook: {hook['action']}")
            if hook.get("note"):
                notes.append(hook["note"])
        except HookError as error:
            notes.append(str(error))
    if args.json:
        emit({"vault": str(root), "dry_run": dry, "done": done, "notes": notes})
    else:
        for line in done or ["nothing to upgrade"]:
            print(f"{style.mark('✓')} {line}")
        for line in notes:
            print(f"{style.mark('!')} {line}")
        if done and not dry:
            print("\nChanges are uncommitted: review them and commit with the wiki-commit skill (`chore: upgrade llm-wiki`).")
    return EXIT_OK


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def register(groups: argparse._SubParsersAction) -> None:
    init_parser = groups.add_parser("init", help="create a new vault (or --adopt an existing one)",
                                    description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    init_parser.add_argument("dir", type=Path)
    init_parser.add_argument("--name", help="vault name, a lowercase slug (default: from kinds.py or the folder name)")
    init_parser.add_argument("--adopt", action="store_true", help="existing vault: add only the missing tooling files")
    init_parser.add_argument("--agents", default="claude,cursor", help="comma-separated: claude, cursor")
    init_parser.add_argument("--with", dest="with_addons", action="append", default=[], metavar="ADDON", help="add-on, e.g. gmail")
    init_parser.add_argument("--remote", help="git remote URL for `origin` (new repositories only)")
    init_parser.add_argument("--lfs", action="store_true", help="store original documents (pdf, Office) with Git LFS")
    init_parser.add_argument("--ci", choices=("github",), help="also write a CI workflow that runs `llm-wiki check`")
    init_parser.add_argument("--no-git", action="store_true", help="do not create a git repository or hook")
    init_parser.add_argument("--no-register", action="store_true", help="do not add the vault to `llm-wiki vaults`")
    init_parser.add_argument("--default", action="store_true", help="make it the default vault")
    init_parser.add_argument("--dry-run", action="store_true")
    init_parser.add_argument("--json", action="store_true")
    init_parser.set_defaults(handler=init)

    for name, handler, help_text in (
        ("setup", setup, "once per clone and machine: check the pin, enable the git hook, register, user hooks"),
        ("doctor", doctor, "diagnose the machine and the vault (✓ / ! / ✗)"),
        ("upgrade", upgrade, "after installing a newer toolbox: bump the pin, refresh skills, hooks, git files"),
    ):
        parser = groups.add_parser(name, help=help_text)
        parser.add_argument("--vault", type=Path, help="vault folder or registered name (default: walk up from cwd)")
        parser.add_argument("--json", action="store_true")
        if name == "setup":
            parser.add_argument("--no-user", action="store_true", help="skip user-level hooks and the wiki-query skill")
        if name == "upgrade":
            parser.add_argument("--dry-run", action="store_true")
        parser.set_defaults(handler=handler)
