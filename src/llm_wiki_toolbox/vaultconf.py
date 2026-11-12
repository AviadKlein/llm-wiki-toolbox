"""``<vault>/.llm-wiki/vault.toml`` — the committed settings every collaborator shares.

```toml
id = "6f1c…"                 # set once by `llm-wiki init`; identifies the vault across clones
name = "notes"
toolbox = ">=0.4,<0.5"       # toolbox versions this vault's skills and files were made for
agents = ["claude", "cursor"]
addons = []                  # e.g. ["gmail"]
# caption_model = "…"        # optional: figure-caption model for `prep convert`

[files]                      # written into .gitignore / .gitattributes (managed blocks)
ignore = ["raw/assets/*.mp4", "raw/assets/*.zip"]
commit = []                  # exceptions to `ignore` (written as `!pattern`)
lfs = []                     # stored with Git LFS, e.g. ["raw/assets/*.pdf"]

[images]                     # `prep convert` decoration filter
min_px = 64
repeat_threshold = 3
```

Per-machine facts (where the vault lives, the default vault) are in the per-user config instead.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Optional

import tomlkit
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from llm_wiki_toolbox import __version__
from llm_wiki_toolbox.fsops import read_text, write_text_atomic

CONFIG_FILE = ".llm-wiki/vault.toml"
DEFAULT_IGNORE = ("raw/assets/*.mp4", "raw/assets/*.mov", "raw/assets/*.mp3", "raw/assets/*.zip")
DEFAULT_LFS = ("raw/assets/*.pdf", "raw/assets/*.pptx", "raw/assets/*.docx", "raw/assets/*.xlsx")
_CLAUSE = re.compile(r"^\s*(>=|<=|==|!=|>|<)\s*(\d+(?:\.\d+)*)\s*$")


class VaultConfigError(ValueError):
    """vault.toml is missing, unreadable or invalid."""


class FilesPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ignore: list[str] = Field(default_factory=lambda: list(DEFAULT_IGNORE))
    commit: list[str] = Field(default_factory=list)
    lfs: list[str] = Field(default_factory=list)


class ImagesPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_px: int = Field(default=64, ge=0)
    repeat_threshold: int = Field(default=3, ge=0)


class VaultConfig(BaseModel):
    """The parsed ``vault.toml``."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    toolbox: str = Field(default_factory=lambda: pin_for(__version__))
    agents: list[str] = Field(default_factory=lambda: ["claude", "cursor"])
    addons: list[str] = Field(default_factory=list)
    caption_model: Optional[str] = None
    files: FilesPolicy = Field(default_factory=FilesPolicy)
    images: ImagesPolicy = Field(default_factory=ImagesPolicy)


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text)[:3])


def pin_for(version: str) -> str:
    """The pin a vault gets for toolbox ``version``: same minor for 0.x, same major from 1.0."""
    major, minor = (version_tuple(version) + (0, 0))[:2]
    return f">={major}.{minor},<{major}.{minor + 1}" if major == 0 else f">={major}.{minor},<{major + 1}"


def satisfies(version: str, specifier: str) -> bool:
    """Whether ``version`` meets a comma-separated specifier like ``>=0.4,<0.5``.

    Raises:
        VaultConfigError: on a clause this checker does not understand.
    """
    current = version_tuple(version)
    for clause in filter(None, (part.strip() for part in specifier.split(","))):
        match = _CLAUSE.match(clause)
        if match is None:
            raise VaultConfigError(f"cannot read toolbox pin clause {clause!r} in {specifier!r}")
        op, bound = match.group(1), version_tuple(match.group(2))
        width = max(len(current), len(bound))
        a, b = current + (0,) * (width - len(current)), bound + (0,) * (width - len(bound))
        if not {">=": a >= b, "<=": a <= b, "==": a == b, "!=": a != b, ">": a > b, "<": a < b}[op]:
            return False
    return True


def config_path(root: Path) -> Path:
    return root / CONFIG_FILE


def load(root: Path) -> Optional[VaultConfig]:
    """The vault's settings, or None when it has no ``vault.toml`` (not set up with the toolbox yet)."""
    path = config_path(root)
    if not path.is_file():
        return None
    try:
        return VaultConfig.model_validate(tomlkit.parse(read_text(path)).unwrap())
    except ValidationError as error:
        raise VaultConfigError(f"{path} is invalid:\n{error}") from error
    except Exception as error:  # noqa: BLE001 — tomlkit parse errors
        raise VaultConfigError(f"cannot parse {path}: {error}") from error


def save(root: Path, config: VaultConfig) -> None:
    """Write ``vault.toml``, keeping comments and layout of an existing file where keys survive."""
    path = config_path(root)
    document = tomlkit.parse(read_text(path)) if path.is_file() else tomlkit.document()
    data = config.model_dump(exclude_none=True)
    for key in [k for k in list(document) if k not in data]:
        del document[key]
    for key, value in data.items():
        if isinstance(value, dict):
            table = document.get(key) if isinstance(document.get(key), dict) else tomlkit.table()
            for inner, item in value.items():
                table[inner] = item
            document[key] = table
        else:
            document[key] = value
    write_text_atomic(path, tomlkit.dumps(document))
