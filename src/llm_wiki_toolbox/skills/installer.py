"""Copy bundled skills into a vault (or the user's home), stamp them, and track them in a lock file.

Layout: ``<root>/.claude/skills/<name>/…`` and ``<root>/.cursor/skills/<name>/…`` where ``<root>``
is the vault (vault scope) or the user's home (user scope, e.g. ``wiki-query``). The lock —
``<vault>/.llm-wiki/skills.lock`` or ``<config dir>/skills.lock`` — maps every installed file
(root-relative POSIX path) to the sha256 of what was written, so later runs can tell a file the
user edited (``modified``: never overwritten without ``force``; then the old file goes to the
trash) from one that is simply behind the package (``outdated``).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Iterator, Literal, Optional, Sequence

from llm_wiki_toolbox import __version__
from llm_wiki_toolbox.fsops import read_text, trash, write_text_atomic
from llm_wiki_toolbox.userdirs import config_dir

Scope = Literal["vault", "user"]
Status = Literal["current", "outdated", "modified", "missing"]
AGENT_DIRS = {"claude": ".claude/skills", "cursor": ".cursor/skills"}
HOME_ENV = "LLM_WIKI_HOME"
LOCK_NAME = "skills.lock"


@dataclass(frozen=True)
class SkillInfo:
    """A bundled skill: where it installs by default and whether it belongs to an add-on."""

    name: str
    scope: Scope = "vault"
    addon: Optional[str] = None


CATALOG: dict[str, SkillInfo] = {info.name: info for info in (
    SkillInfo("wiki-ingest"),
    SkillInfo("wiki-prep"),
    SkillInfo("wiki-commit"),
    SkillInfo("wiki-errata"),
    SkillInfo("wiki-design"),
    SkillInfo("wiki-sync"),
    SkillInfo("wiki-query", scope="user"),
    SkillInfo("wiki-gmail-sync", addon="gmail"),
)}


class SkillError(ValueError):
    """Unknown skill or agent, or a vault-scope operation without a vault."""


def user_home() -> Path:
    """Where user-scope skills go (``$LLM_WIKI_HOME`` overrides the home folder, for tests)."""
    return Path(os.environ[HOME_ENV]) if os.environ.get(HOME_ENV) else Path.home()


def lock_path(scope: Scope, vault_root: Optional[Path]) -> Path:
    if scope == "user":
        return config_dir() / LOCK_NAME
    if vault_root is None:
        raise SkillError("vault-scope skills need a vault (run inside one or pass --vault)")
    return vault_root / ".llm-wiki" / LOCK_NAME


def install_root(scope: Scope, vault_root: Optional[Path]) -> Path:
    if scope == "user":
        return user_home()
    if vault_root is None:
        raise SkillError("vault-scope skills need a vault (run inside one or pass --vault)")
    return vault_root


def bundled_files(name: str) -> dict[str, str]:
    """``relative path → text`` of a bundled skill, with ``llm_wiki_version`` stamped into SKILL.md."""
    if name not in CATALOG:
        raise SkillError(f"unknown skill {name!r}; bundled: {sorted(CATALOG)}")
    base = resources.files(__package__).joinpath("bundled", name)

    def walk(node, prefix: str = "") -> Iterator[tuple[str, str]]:  # type: ignore[no-untyped-def]
        for child in sorted(node.iterdir(), key=lambda item: item.name):
            relative = f"{prefix}{child.name}"
            if child.is_dir():
                yield from walk(child, f"{relative}/")
            elif not child.name.startswith("."):
                yield relative, child.read_text(encoding="utf-8")

    files = dict(walk(base))
    files["SKILL.md"] = stamp(files["SKILL.md"], __version__)
    return files


def stamp(text: str, version: str) -> str:
    """Add or replace ``llm_wiki_version: <version>`` in the SKILL.md frontmatter."""
    match = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if match is None:
        raise SkillError("bundled SKILL.md has no frontmatter")
    lines = [line for line in match.group(1).splitlines() if not line.startswith("llm_wiki_version:")]
    return "---\n" + "\n".join([*lines, f"llm_wiki_version: {version}"]) + "\n---\n" + text[match.end():]


def describe(name: str) -> str:
    match = re.search(r"^description:\s*(.+)$", bundled_files(name)["SKILL.md"], re.M)
    return match.group(1).strip() if match else ""


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_lock(path: Path) -> dict:
    if not path.is_file():
        return {"version": 1, "skills": {}}
    return json.loads(read_text(path))


def save_lock(path: Path, lock: dict) -> None:
    write_text_atomic(path, json.dumps(lock, indent=2, sort_keys=True) + "\n")


@dataclass
class Result:
    """What one operation did, per skill (paths root-relative POSIX)."""

    written: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    skipped_modified: list[str] = field(default_factory=list)
    trashed: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, list[str]]:
        return {key: value for key, value in self.__dict__.items() if value}


def _targets(name: str, agents: Sequence[str]) -> dict[str, str]:
    """``root-relative path → text`` for every agent folder."""
    unknown = [agent for agent in agents if agent not in AGENT_DIRS]
    if unknown:
        raise SkillError(f"unknown agent(s) {unknown}; choose from {sorted(AGENT_DIRS)}")
    files = bundled_files(name)
    return {f"{AGENT_DIRS[agent]}/{name}/{relative}": text for agent in agents for relative, text in files.items()}


def file_state(root: Path, relative: str, recorded: Optional[str]) -> Literal["absent", "ours", "foreign"]:
    """``ours`` = on disk and unchanged since we wrote it; ``foreign`` = edited or not written by us."""
    path = root / relative
    if not path.is_file():
        return "absent"
    return "ours" if recorded is not None and sha256(read_text(path)) == recorded else "foreign"


def install(names: Sequence[str], agents: Sequence[str], scope: Scope, vault_root: Optional[Path],
            force: bool = False, dry_run: bool = False) -> dict[str, Result]:
    """Install or update ``names``; returns per-skill results. Never overwrites a foreign file without ``force``.

    Files an older version shipped but this one doesn't are moved to the trash when unedited, kept
    (and reported) when edited. Copies for agents not named in ``agents`` are left alone.
    """
    root, lock_file = install_root(scope, vault_root), lock_path(scope, vault_root)
    trash_base = lock_file.parent if scope == "user" else root
    lock = load_lock(lock_file)
    results: dict[str, Result] = {}
    stamp_dir: list[str] = []

    def to_trash(path: Path, copy: bool) -> None:
        if dry_run:
            return
        saved = trash(trash_base, path, stamp=stamp_dir[0] if stamp_dir else None, copy=copy)
        if not stamp_dir:
            stamp_dir.append(saved.relative_to(trash_base / ".llm-wiki" / "trash").parts[0])

    for name in names:
        result = results.setdefault(name, Result())
        entry = lock["skills"].get(name, {})
        recorded: dict[str, str] = entry.get("files", {})
        wanted = _targets(name, agents)
        files: dict[str, str] = {}
        for relative, text in wanted.items():
            path = root / relative
            state = file_state(root, relative, recorded.get(relative))
            if state != "absent" and read_text(path) == text:
                result.unchanged.append(relative)
                files[relative] = sha256(text)
                continue
            if state == "foreign" and not force:
                result.skipped_modified.append(relative)
                if relative in recorded:
                    files[relative] = recorded[relative]
                continue
            if state == "foreign":
                to_trash(path, copy=True)
                result.trashed.append(relative)
            result.written.append(relative)
            files[relative] = sha256(text)
            if not dry_run:
                write_text_atomic(path, text)
        mine = tuple(f"{AGENT_DIRS[agent]}/{name}/" for agent in agents)
        for relative, digest in recorded.items():
            if relative in wanted:
                continue
            if not relative.startswith(mine):
                files[relative] = digest  # another agent's copy: untouched
                continue
            state = file_state(root, relative, digest)
            if state == "ours":
                to_trash(root / relative, copy=False)
                result.trashed.append(relative)
            elif state == "foreign":
                result.skipped_modified.append(relative)
                files[relative] = digest
        lock["skills"][name] = {"version": __version__, "scope": scope,
                                "agents": sorted(set(entry.get("agents", [])) | set(agents)),
                                "files": dict(sorted(files.items()))}
    if not dry_run:
        save_lock(lock_file, lock)
    return results


def status(scope: Scope, vault_root: Optional[Path], names: Optional[Sequence[str]] = None) -> dict[str, dict]:
    """Per skill: ``status`` (current/outdated/modified/missing), version and the files behind it."""
    root, lock = install_root(scope, vault_root), load_lock(lock_path(scope, vault_root))
    chosen = list(names) if names else sorted(lock["skills"])
    report: dict[str, dict] = {}
    for name in chosen:
        entry = lock["skills"].get(name)
        if entry is None:
            report[name] = {"status": "missing"}
            continue
        agents = entry.get("agents", [])
        wanted = _targets(name, agents)
        recorded = entry.get("files", {})
        states = {relative: file_state(root, relative, recorded.get(relative)) for relative in set(wanted) | set(recorded)}
        modified = sorted(r for r, s in states.items() if s == "foreign")
        absent = sorted(r for r, s in states.items() if s == "absent" and r in wanted)
        behind = sorted(r for r in wanted if states[r] == "ours" and recorded.get(r) != sha256(wanted[r]))
        stale = sorted(r for r in recorded if r not in wanted and states[r] == "ours")
        state: Status = "modified" if modified else "missing" if absent and len(absent) == len(wanted) else \
            "outdated" if behind or absent or stale else "current"
        report[name] = {"status": state, "installed_version": entry.get("version"), "package_version": __version__,
                        "agents": agents, **({"modified_files": modified} if modified else {}),
                        **({"missing_files": absent} if absent else {})}
    return report


def uninstall(names: Sequence[str], scope: Scope, vault_root: Optional[Path], dry_run: bool = False) -> dict[str, Result]:
    """Move every installed file of ``names`` to the trash and drop their lock entries."""
    root, lock_file = install_root(scope, vault_root), lock_path(scope, vault_root)
    lock = load_lock(lock_file)
    results: dict[str, Result] = {}
    for name in names:
        entry = lock["skills"].get(name)
        if entry is None:
            raise SkillError(f"{name!r} is not installed ({scope} scope)")
        result = results.setdefault(name, Result())
        for relative in entry.get("files", {}):
            path = root / relative
            if path.is_file():
                if not dry_run:
                    trash(lock_file.parent if scope == "user" else root, path)
                result.trashed.append(relative)
        if not dry_run:
            del lock["skills"][name]
            for agent in entry.get("agents", []):
                folder = root / AGENT_DIRS[agent] / name
                for directory in sorted((p for p in folder.rglob("*") if p.is_dir()), reverse=True) if folder.is_dir() else ():
                    if not any(directory.iterdir()):
                        directory.rmdir()
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
    if not dry_run:
        save_lock(lock_file, lock)
    return results
