---
name: wiki-sync
description: Bring a shared wiki vault up to date with its git remote and resolve what `llm-wiki sync` could not merge on its own — merges both people's contributions to a page, keeping every citation — then continues the rebase and syncs again. Use when the human says "sync the wiki", "pull the wiki", or when `llm-wiki sync` reports conflicts.
---

# wiki-sync

`llm-wiki sync` does the mechanical part: refuses when there are uncommitted changes, pulls with
rebase, lets the merge drivers combine frontmatter (`sources`, `links`, `tags` become a union;
`updated` takes the later date), `index.md`, `log.md` and `queries.jsonl`, rebuilds the index,
runs `llm-wiki check` and pushes. This skill handles what is left: two people changed the **same
text** of a page.

## 1. Run sync

```bash
llm-wiki sync --json
```

| `status` | Meaning | Do |
|---|---|---|
| `synced` | done | report `changed_by_others` (pages others added or changed) to the human |
| `uncommitted_changes` | tracked files are modified | commit with `wiki-commit` first (never stash or discard the human's work) |
| `conflicts` / `rebase_in_progress` | a rebase stopped on `conflicts` | step 2 |
| `check_failed` | merged, but the vault fails `llm-wiki check` | fix the listed findings (usually a page), commit, sync again |
| `push_rejected` | someone pushed meanwhile | run sync again |
| `no_remote`, `pull_failed` | environment | report to the human |

## 2. Resolve each conflicted file

For every path in `conflicts`:

1. Read the file. Between `<<<<<<< ours` / `=======` / `>>>>>>> theirs` are the two versions. In a
   rebase, "ours" is the **upstream** (the other person's already-pushed work) and "theirs" is the
   local commit being replayed.
2. Write one version that keeps **both** contributions:
   - every fact, with its citation, from both sides; when they disagree, keep both claims with their
     sources and add a short "conflicting accounts" note rather than picking one;
   - no duplicated sentences; keep the page's section structure (`llm-wiki fm spec <kind>`).
3. Frontmatter conflicts (rare — a single-value field both sides changed, e.g. `status`): ask the
   human which value is right. Never hand-edit the `---` block otherwise.
4. Remove every conflict marker, then `llm-wiki fm check <file>` (zero errors) and `git add <file>`.

Never resolve by taking one side wholesale (`git checkout --ours/--theirs`) unless the human says so.

## 3. Continue and sync again

```bash
git -c core.editor=true rebase --continue    # keeps the commit message; repeat steps 2–3 for each commit that stops
llm-wiki sync
```

If the human wants to stop instead, `git rebase --abort` restores the state before the sync —
ask first. Never `git push --force`, `git reset --hard`, or delete commits.

## 4. Report

Pages others changed, conflicts resolved (file + one line each), and anything you left for the human.
