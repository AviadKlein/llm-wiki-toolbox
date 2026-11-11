"""Fixture vaults for tests: a small kinds.py plus a few pages, optionally under git."""
from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path
from typing import Optional

KINDS_SOURCE = '''
from __future__ import annotations

from typing import ClassVar, Literal, Optional

from pydantic import Field

from llm_wiki_toolbox.frontmatter import BaseFrontmatter, KindInfo, NameOrRef, Parent, PartialDate, Ref, SourceEntry, Synthesis

VAULT = "demo"
GUIDE = "Projects contain tasks."


class Project(BaseFrontmatter):
    kind: Literal["project"]
    info: ClassVar[KindInfo] = KindInfo(
        folder="pages/project", purpose="An initiative.", index_heading="Projects", body_sections=("## Tasks",),
    )
    status: Literal["active", "done"]
    owner: Optional[NameOrRef("person")] = None
    started: Optional[PartialDate] = None


class Task(BaseFrontmatter):
    kind: Literal["task"]
    info: ClassVar[KindInfo] = KindInfo(
        folder="pages/task", purpose="A task inside one project.", index_heading="Tasks",
        parent=Parent(kind="project", field="project", listed_in="## Tasks"),
    )
    project: Ref("project") = Field(description="Parent project.")


class Person(BaseFrontmatter):
    kind: Literal["person"]
    info: ClassVar[KindInfo] = KindInfo(folder="pages/person", purpose="A person.", index_heading="People")
    sources: tuple[SourceEntry, ...] = ()
    external: bool = False


KINDS = (Project, Task, Person, Synthesis)
'''

PROJECT_PAGE = """---
id: a000000001
vault: demo
kind: project
title: Alpha
summary: First project.
created: 2026-01-01
updated: 2026-01-02
status: active
sources:
  - raw/notes.md
---

# Alpha

## Tasks

- [Build](pages/task/build.md)
"""

TASK_PAGE = """---
id: a000000002
vault: demo
kind: task
title: Build
summary: Build the thing.
created: 2026-01-01
updated: 2026-01-01
project: pages/project/alpha.md
sources:
  - raw/notes.md
---

Body of build.
"""

PERSON_PAGE = """---
id: a000000003
vault: demo
kind: person
title: Jane Doe
summary: Engineer.
created: 2026-01-01
updated: 2026-01-01
---

Jane.
"""


def make_vault(root: Path, kinds_source: Optional[str] = KINDS_SOURCE, with_git: bool = False) -> Path:
    """Create a fixture vault under ``root``/demo and return its path."""
    vault = root / "demo"
    for folder in ("pages/project", "pages/task", "pages/person", "syntheses", "raw"):
        (vault / folder).mkdir(parents=True, exist_ok=True)
    (vault / "SCHEMA.md").write_text("# demo schema\n", encoding="utf-8")
    if kinds_source is not None:
        (vault / "kinds.py").write_text(textwrap.dedent(kinds_source), encoding="utf-8")
    (vault / "raw/notes.md").write_text("raw notes\n", encoding="utf-8")
    (vault / "pages/project/alpha.md").write_text(PROJECT_PAGE, encoding="utf-8")
    (vault / "pages/task/build.md").write_text(TASK_PAGE, encoding="utf-8")
    (vault / "pages/person/jane-doe.md").write_text(PERSON_PAGE, encoding="utf-8")
    if with_git:
        git(vault, "init", "-q")
        git(vault, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
        git(vault, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    return vault


def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd`` and return stdout (raises on failure)."""
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout
