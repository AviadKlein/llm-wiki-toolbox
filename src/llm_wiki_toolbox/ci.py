"""``llm-wiki ci github`` — a GitHub Actions workflow that runs ``llm-wiki check`` on every vault.

Written to ``<repo>/.github/workflows/llm-wiki-check.yml``; runs on pull requests and on pushes
to ``main``. The toolbox repository is private, so the job installs it with a **read-only deploy
key**:

1. On the toolbox repository: Settings → Deploy keys → add a new read-only public key.
2. On the wiki repository: Settings → Secrets and variables → Actions:
   - secret ``LLM_WIKI_TOOLBOX_DEPLOY_KEY`` = the matching private key;
   - variable ``LLM_WIKI_TOOLBOX_SOURCE`` = the install source, e.g.
     ``git+ssh://git@github.com/<owner>/llm-wiki-toolbox.git@v0.5.0`` (``github.com``, not a local SSH alias).

A workflow file not written by llm-wiki is never overwritten unless ``--force`` (the old file goes
to the trash).
"""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

from llm_wiki_toolbox.cliutil import EXIT_ENVIRONMENT, EXIT_FINDINGS, EXIT_OK, emit, warn
from llm_wiki_toolbox.fsops import read_text, trash, write_text_atomic
from llm_wiki_toolbox.vault import VaultError, resolve_root

WORKFLOW = ".github/workflows/llm-wiki-check.yml"
MARKER = "# llm-wiki managed workflow"
SETUP_HINT = __doc__.split("key**:\n\n", 1)[1].split("\n\nA workflow", 1)[0]


def render(vault_paths: list[str]) -> str:
    checks = "\n".join(f"      - run: llm-wiki check --vault {path or '.'}" for path in vault_paths)
    return f"""{MARKER} (`llm-wiki ci github`); edit the vault list by re-running it.
name: llm-wiki check
on:
  pull_request:
  push:
    branches: [main]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 2
      - uses: astral-sh/setup-uv@v6
      - name: Deploy key for the private toolbox repository
        env:
          KEY: ${{{{ secrets.LLM_WIKI_TOOLBOX_DEPLOY_KEY }}}}
        run: |
          mkdir -p ~/.ssh
          printf '%s\\n' "$KEY" > ~/.ssh/id_ed25519
          chmod 600 ~/.ssh/id_ed25519
          ssh-keyscan github.com >> ~/.ssh/known_hosts
      - run: uv tool install "llm-wiki-toolbox @ ${{{{ vars.LLM_WIKI_TOOLBOX_SOURCE }}}}"
{checks}
"""


def write_workflow(start: Path, force: bool = False, dry_run: bool = False) -> dict[str, object]:
    from llm_wiki_toolbox.sync import vaults_in

    top_out = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if top_out.returncode != 0:
        raise VaultError(f"{start} is not inside a git repository")
    top = Path(top_out.stdout.strip())
    vaults = [path.relative_to(top).as_posix() if path != top else "" for path in vaults_in(top)]
    if not vaults:
        raise VaultError(f"no vault (SCHEMA.md + kinds.py) in {top}")
    path = top / WORKFLOW
    text = render(vaults)
    current = read_text(path) if path.is_file() else ""
    if current == text:
        return {"action": "unchanged", "path": str(path), "vaults": vaults}
    if current and MARKER not in current and not force:
        return {"action": "skipped_foreign", "path": str(path), "note": "a workflow not written by llm-wiki is there; --force replaces it"}
    if not dry_run:
        if current and MARKER not in current:
            trash(top, path, copy=True)
        write_text_atomic(path, text)
    return {"action": "written", "path": str(path), "vaults": vaults, "setup": SETUP_HINT}


def command(args: argparse.Namespace) -> int:
    try:
        result = write_workflow(resolve_root(args.vault) if args.vault else Path.cwd(), args.force, args.dry_run)
    except VaultError as error:
        warn(f"ERROR: {error}")
        return EXIT_ENVIRONMENT
    if args.json:
        emit(result)
    else:
        print(f"{result['action']}: {result['path']}")
        if result.get("note"):
            print(f"  {result['note']}")
        if result.get("setup"):
            print("\nOne-time setup for the private toolbox repository:\n" + str(result["setup"]))
    return EXIT_FINDINGS if result["action"] == "skipped_foreign" else EXIT_OK


def register(groups: argparse._SubParsersAction) -> None:
    ci = groups.add_parser("ci", help="CI workflows that run `llm-wiki check`", description=__doc__,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = ci.add_subparsers(dest="command", required=True)
    github = commands.add_parser("github", help="write .github/workflows/llm-wiki-check.yml")
    github.add_argument("--vault", type=Path, help="a vault inside the repository (default: cwd)")
    github.add_argument("--force", action="store_true")
    github.add_argument("--dry-run", action="store_true")
    github.add_argument("--json", action="store_true")
    github.set_defaults(handler=command)
