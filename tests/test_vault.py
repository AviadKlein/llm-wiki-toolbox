"""Tests for llm_wiki_toolbox.vault: loading kinds.py and its load-time checks."""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from llm_wiki_toolbox.vault import Vault, VaultError
from tests.helpers import KINDS_SOURCE, make_vault


class TestVaultLoad(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_loads_kinds_in_declared_order(self) -> None:
        vault = Vault.from_root(make_vault(self.root))
        self.assertEqual(vault.name, "demo")
        self.assertEqual(list(vault.by_kind), ["project", "task", "person", "synthesis"])
        self.assertEqual(vault.folders["task"], "pages/task")
        self.assertEqual(vault.guide, "Projects contain tasks.")

    def test_children_of_follows_parent_declarations(self) -> None:
        vault = Vault.from_root(make_vault(self.root))
        self.assertEqual([kind.kind_name() for kind in vault.children_of("project")], ["task"])

    def test_discover_walks_up_from_a_page(self) -> None:
        path = make_vault(self.root) / "pages" / "task" / "build.md"
        self.assertEqual(Vault.discover(path).name, "demo")

    def test_missing_kinds_file_raises(self) -> None:
        vault_path = make_vault(self.root, kinds_source=None)
        with self.assertRaisesRegex(VaultError, r"no kinds\.py in .*demo; this vault's kinds are not ported yet"):
            Vault.from_root(vault_path)

    def test_missing_vault_name_raises(self) -> None:
        source = KINDS_SOURCE.replace('VAULT = "demo"', "")
        with self.assertRaisesRegex(VaultError, r"VAULT must be a non-empty str, got None"):
            Vault.from_root(make_vault(self.root, kinds_source=source))

    def test_duplicate_kind_raises(self) -> None:
        source = KINDS_SOURCE.replace("KINDS = (Project, Task, Person, Synthesis)", "KINDS = (Project, Task, Person, Person)")
        with self.assertRaisesRegex(VaultError, r"duplicate kind\(s\): person"):
            Vault.from_root(make_vault(self.root, kinds_source=source))

    def test_ref_to_undeclared_kind_raises(self) -> None:
        source = KINDS_SOURCE.replace('NameOrRef("person")', 'NameOrRef("ghost")')
        with self.assertRaisesRegex(VaultError, r"Project\.owner references undeclared kind\(s\) \['ghost'\]"):
            Vault.from_root(make_vault(self.root, kinds_source=source))

    def test_parent_field_must_be_a_ref_to_the_parent(self) -> None:
        source = KINDS_SOURCE.replace('field="project", listed_in', 'field="title", listed_in')
        with self.assertRaisesRegex(VaultError, r"Task\.info\.parent\.field 'title' must be a Ref\('project'\) field"):
            Vault.from_root(make_vault(self.root, kinds_source=source))

    def test_parent_cycle_raises(self) -> None:
        source = KINDS_SOURCE.replace(
            'folder="pages/project", purpose="An initiative.",',
            'folder="pages/project", purpose="An initiative.", parent=Parent(kind="task", field="owner_task"),',
        ).replace("    status: Literal[\"active\", \"done\"]", "    status: Literal[\"active\", \"done\"]\n    owner_task: Ref(\"task\")")
        with self.assertRaisesRegex(VaultError, r"parent cycle: project → task → project"):
            Vault.from_root(make_vault(self.root, kinds_source=source))

    def test_page_outside_vault_raises(self) -> None:
        vault = Vault.from_root(make_vault(self.root))
        with self.assertRaisesRegex(VaultError, r"is outside the vault"):
            vault.relative(self.root / "elsewhere.md")
