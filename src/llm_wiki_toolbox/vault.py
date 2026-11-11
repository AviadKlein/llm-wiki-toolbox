"""Locate a vault and load its local ``kinds.py`` into a validated kind registry."""
from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
import typing
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any, Iterator, Mapping, Optional

from llm_wiki_toolbox.frontmatter.base import BaseFrontmatter, KindInfo
from llm_wiki_toolbox.frontmatter.types import RefTo

KINDS_FILE = "kinds.py"
SCHEMA_FILE = "SCHEMA.md"
VAULT_ENV = "LLM_WIKI_VAULT"


class VaultError(ValueError):
    """The vault or its ``kinds.py`` is missing or inconsistent."""


@dataclass(frozen=True)
class Vault:
    """A wiki vault: its root folder plus the kinds declared in its ``kinds.py``.

    Attributes:
        root: Absolute path of the vault folder (holds ``SCHEMA.md`` and ``kinds.py``).
        name: The vault name (``VAULT`` in ``kinds.py``); written into every page.
        guide: Cross-kind selection rules (``GUIDE`` in ``kinds.py``).
        kinds: The declared kinds, in ``KINDS`` order.
    """

    root: Path
    name: str
    guide: str
    kinds: tuple[type[BaseFrontmatter], ...] = field(repr=False)

    @classmethod
    def from_root(cls, root: Path) -> Vault:
        """Load the vault at ``root`` (a folder or registered name); raises ``VaultError`` when ``kinds.py`` is missing or invalid."""
        root = expand_vault_arg(root).resolve()
        kinds_path = root / KINDS_FILE
        if not kinds_path.is_file():
            raise VaultError(
                f"no {KINDS_FILE} in {root}; this vault's kinds are not ported yet "
                f"(declare them in {kinds_path} — see _template/{KINDS_FILE})"
            )
        module = _import_kinds(kinds_path)
        name = getattr(module, "VAULT", None)
        if not isinstance(name, str) or not name:
            raise VaultError(f"{kinds_path}: VAULT must be a non-empty str, got {name!r}")
        guide = getattr(module, "GUIDE", "")
        if not isinstance(guide, str):
            raise VaultError(f"{kinds_path}: GUIDE must be a str, got {type(guide).__name__}")
        kinds = getattr(module, "KINDS", None)
        if not isinstance(kinds, (tuple, list)) or not kinds:
            raise VaultError(f"{kinds_path}: KINDS must be a non-empty tuple of BaseFrontmatter subclasses, got {kinds!r}")
        vault = cls(root=root, name=name, guide=guide.strip(), kinds=tuple(kinds))
        vault._check_kinds(kinds_path)
        return vault

    @classmethod
    def discover(cls, start: Path) -> Vault:
        """Walk up from ``start`` to the first folder holding both ``kinds.py`` and ``SCHEMA.md``."""
        start = start.resolve()
        for folder in (start, *start.parents):
            if (folder / KINDS_FILE).is_file() and (folder / SCHEMA_FILE).is_file():
                return cls.from_root(folder)
        raise VaultError(f"no vault (a folder with {KINDS_FILE} and {SCHEMA_FILE}) at or above {start}; pass --vault")

    # ---------------------------------------------------------------------------------------
    # Registry
    # ---------------------------------------------------------------------------------------

    @cached_property
    def by_kind(self) -> Mapping[str, type[BaseFrontmatter]]:
        """Map kind name → model class."""
        return {kind.kind_name(): kind for kind in self.kinds}

    @cached_property
    def folders(self) -> Mapping[str, str]:
        """Map kind name → vault-relative folder."""
        return {name: kind.info.folder for name, kind in self.by_kind.items()}

    @cached_property
    def by_folder(self) -> Mapping[str, type[BaseFrontmatter]]:
        """Map vault-relative folder → model class."""
        return {kind.info.folder: kind for kind in self.kinds}

    def kind_for_path(self, relative: str) -> Optional[type[BaseFrontmatter]]:
        """Return the kind whose folder holds ``relative``, or ``None``."""
        return self.by_folder.get(PurePosixPath(relative).parent.as_posix())

    def children_of(self, kind: str) -> tuple[type[BaseFrontmatter], ...]:
        """Return the kinds that declare ``kind`` as their parent."""
        return tuple(model for model in self.kinds if model.info.parent is not None and model.info.parent.kind == kind)

    def context(self, relative: Optional[str] = None) -> dict[str, Any]:
        """Build the Pydantic validation context for a page at ``relative``."""
        return {"root": self.root, "vault_name": self.name, "folders": dict(self.folders), "path": relative}

    def relative(self, path: Path) -> str:
        """Return ``path`` relative to the vault root (posix); raises ``VaultError`` if outside."""
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise VaultError(f"{path} is outside the vault {self.root}")
        return resolved.relative_to(self.root).as_posix()

    def page_paths(self) -> list[str]:
        """Every ``.md`` file under the top-level folders that hold kinds (sorted, vault-relative)."""
        tops = sorted({PurePosixPath(folder).parts[0] for folder in self.folders.values()})
        return sorted(
            path.relative_to(self.root).as_posix()
            for top in tops
            for path in (self.root / top).rglob("*.md")
            if not any(part.startswith(".") for part in path.relative_to(self.root).parts)
        )

    # ---------------------------------------------------------------------------------------
    # Load-time checks
    # ---------------------------------------------------------------------------------------

    def _check_kinds(self, kinds_path: Path) -> None:
        for kind in self.kinds:
            if not (isinstance(kind, type) and issubclass(kind, BaseFrontmatter)):
                raise VaultError(f"{kinds_path}: KINDS entries must subclass BaseFrontmatter, got {kind!r}")
            if not isinstance(getattr(kind, "info", None), KindInfo):
                raise VaultError(f"{kinds_path}: {kind.__name__}.info must be a KindInfo")
            try:
                kind.kind_name()
            except TypeError as error:
                raise VaultError(f"{kinds_path}: {error}") from error
        names = [kind.kind_name() for kind in self.kinds]
        folders = [kind.info.folder for kind in self.kinds]
        for label, values in (("kind", names), ("folder", folders)):
            if duplicates := sorted({value for value in values if values.count(value) > 1}):
                raise VaultError(f"{kinds_path}: duplicate {label}(s): {', '.join(duplicates)}")
        for kind in self.kinds:
            for field_name, referenced in _referenced_kinds(kind):
                if unknown := sorted(set(referenced) - set(names)):
                    raise VaultError(
                        f"{kinds_path}: {kind.__name__}.{field_name} references undeclared kind(s) {unknown}; declared: {names}"
                    )
            self._check_parent(kind, kinds_path)
            if unknown := [name for name in kind.info.index_fields if name not in kind.model_fields]:
                raise VaultError(f"{kinds_path}: {kind.__name__}.info.index_fields names unknown field(s) {unknown}")

    def _check_parent(self, kind: type[BaseFrontmatter], kinds_path: Path) -> None:
        parent = kind.info.parent
        if parent is None:
            return
        if parent.kind not in self.by_kind:
            raise VaultError(f"{kinds_path}: {kind.__name__}.info.parent.kind {parent.kind!r} is not a declared kind")
        refs = dict(_referenced_kinds(kind))
        if parent.kind not in refs.get(parent.field, ()):
            raise VaultError(
                f"{kinds_path}: {kind.__name__}.info.parent.field {parent.field!r} must be a Ref({parent.kind!r}) field"
            )
        if kind.model_fields[parent.field].is_required() is False:
            raise VaultError(f"{kinds_path}: {kind.__name__}.{parent.field} (parent reference) must be required")
        seen = [kind.kind_name()]
        current = parent
        while current is not None:
            if current.kind in seen:
                raise VaultError(f"{kinds_path}: parent cycle: {' → '.join([*seen, current.kind])}")
            seen.append(current.kind)
            current = self.by_kind[current.kind].info.parent


def expand_vault_arg(value: Path) -> Path:
    """``--vault`` accepts a folder or a registered vault name (``llm-wiki vaults add``)."""
    if value.exists() or len(value.parts) != 1:
        return value
    from llm_wiki_toolbox.config import lookup  # local: keep `trace hook` imports minimal

    return lookup(str(value)) or value


def find_root(start: Path) -> Path:
    """Walk up from ``start`` to the first folder holding ``SCHEMA.md``; no ``kinds.py`` needed.

    Used by commands that only need the vault's folders (``prep``, ``assets``, ``gmail``), so
    they work in vaults whose kinds are not declared yet.
    """
    start = start.resolve()
    for folder in (start if start.is_dir() else start.parent, *start.parents):
        if (folder / SCHEMA_FILE).is_file():
            return folder
    raise VaultError(f"no vault (a folder with {SCHEMA_FILE}) at or above {start}; pass --vault")


def resolve_root(vault: Optional[Path], start: Optional[Path] = None) -> Path:
    """The vault root for a command: ``--vault`` (folder or registered name), then ``$LLM_WIKI_VAULT``, then walk up from ``start``/cwd.

    Raises:
        VaultError: when the chosen folder holds no ``SCHEMA.md``, or none is found walking up.
    """
    chosen = vault or (Path(os.environ[VAULT_ENV]) if os.environ.get(VAULT_ENV) else None)
    if chosen is not None:
        root = expand_vault_arg(chosen.expanduser()).resolve()
        if not (root / SCHEMA_FILE).is_file():
            raise VaultError(f"{root} is not a vault (no {SCHEMA_FILE})")
        return root
    return find_root(start or Path.cwd())


def _import_kinds(path: Path) -> ModuleType:
    digest = hashlib.sha1(str(path).encode()).hexdigest()[:10]
    module_name = f"llm_wiki_kinds_{digest}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise VaultError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module  # Pydantic resolves postponed annotations through sys.modules.
    spec.loader.exec_module(module)
    return module


def _walk_annotation(annotation: Any) -> Iterator[Any]:
    """Yield every metadata object found anywhere inside ``annotation``."""
    for item in getattr(annotation, "__metadata__", ()):
        yield item
    for argument in typing.get_args(annotation):
        yield from _walk_annotation(argument)


def _referenced_kinds(kind: type[BaseFrontmatter]) -> list[tuple[str, tuple[str, ...]]]:
    """Return ``(field, kinds)`` for every field that holds a kind-restricted reference."""
    found = []
    for name, info in kind.model_fields.items():
        markers = [*info.metadata, *_walk_annotation(info.annotation)]
        kinds = tuple(dict.fromkeys(k for marker in markers if isinstance(marker, RefTo) for k in marker.kinds))
        if kinds:
            found.append((name, kinds))
    return found
