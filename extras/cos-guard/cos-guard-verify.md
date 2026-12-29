---
trigger: model_decision
description: Comparing or verifying past commits in registered projects, or when cos-guard blocks an unregistered git worktree; use git show/diff/archive instead of git worktree add
---

# Comparing or Verifying Past Commits: No Unregistered Worktrees

An unregistered `git worktree add` inside a registered project (e.g., `.verify-worktree/`) is blocked by the `cos-guard` `Unassigned worktree` policy, which then also blocks `git worktree remove`. Use, in order:

1. **Read-only Git (no worktree or temp files):** compare files, functions, or settings with `git show <rev>:<path>`, `git diff <revA>..<revB> -- <path>`, or `git log -p -n <N> -- <path>`.
2. **Full build/test of a past commit, only if needed:** extract with `git archive` (no `.git` metadata) to an OS temp directory outside the registered project (`%TEMP%\verify-<rev>` or `/tmp/verify-<rev>`), in two steps to avoid shell-pipe limits. Delete the folder and `.tar` afterwards.
   ```bash
   git archive --format=tar -o "/tmp/verify-<rev>.tar" <rev>
   mkdir -p "/tmp/verify-<rev>" && tar -xf "/tmp/verify-<rev>.tar" -C "/tmp/verify-<rev>"
   ```
3. **Edits or commits:** use only a worktree registered with `cos open worker --task <id> --worktree <path> --owned <paths> --tier <tier>`.

**If blocked by `Unassigned worktree`:** do not retry deletion or workarounds. Report the path and ask the user to run `git worktree remove --force <path>` and `git worktree prune` in an external terminal.
