# Paid Orca Workers & A2A-COMPACT (Shared Reference)

Read `%USERPROFILE%\.agents\docs\orchestration-routing.md` first: when to delegate, sensitivity limits, and the shared fan-out rules are there and still apply. `/swarm` also uses the A2A-COMPACT section below.

<!-- [open-first-priority-v1] -->
## Paid Models
Use only for fallback, sensitive core code, or user-requested high-stakes work. Keep coordination, diff review, and final merges in the main session.

| Work | Launch flags |
| --- | --- |
| Everyday Antigravity coding, parallel edits, 512K first-pass scan, fast fallback from `opencode2` | `--agent antigravity --model gemini-helium-high` (`gemini-helium-medium` for simple tasks; or Antigravity `Orchestrator (Neon)`) |
| Pixel-level UI fixes, thorough document/spec audits, mid-tier coding | `--agent claude --model claude-sonnet-5-6 --effort medium` (`low` for simple edits) |
| Architecture, workflow orchestration, independent cross-family verification | `--agent antigravity --model gemini-4-neon-high` (`fable` on Claude for long unattended team leadership) |
| Default Opus and hardest builds (3D/CAD, drawings/screenshots-to-app, robotics/physics simulation, GUI mouse control, hard bugs/perf) | `--agent claude --model claude-opus-5-6 --effort medium` (`high` for `cos-mesh` `reviewer` passes and high-stakes/hardest builds; `xhigh` only when needed) |

- Always pass `--effort` via `orca orchestration worker-start`; do not set `CLAUDE_CODE_EFFORT_LEVEL` in `.claude/settings.local.json`, so `/effort` overrides stay usable.
- Antigravity `agy models` currently exposes `claude-opus-5-5-*` only; use `--agent claude` for Opus 5.6 until it lists 5.6 slugs.
- Reserve Antigravity's `run_workflow` for large fan-outs that specifically require subscription models.

<!-- cos-worker-open-protocol-v1 -->
## COS-GUARD Worktree Registration
1. Never switch agents (e.g., to `antigravity`) without user approval just because COS-GUARD blocked an unregistered worktree edit.
2. Before spawning `--agent claude`, the lead session registers the worktree itself; never ask the user to do it:
   - Write `D:\Orca\orca-tools\cos-guard\.cos\tasks\<task-id>\spec.md` first. It needs non-empty `## 완료 기준` and `## Verification` sections (keep these headings verbatim; template in the cos-mesh `plan` skill).
   - Run `pwsh -NoProfile -ExecutionPolicy Bypass -File "D:\Orca\orca-tools\cos-open-worker.ps1" -Task "<task-id>" -Worktree "<worktree-path>" -Owned "<owned-paths>" -Tier opus`. Tiers: `opus`, `sonnet`, `neon`, `free` (`medium` maps to `sonnet`).
3. Report the raw error to the user only if the wrapper is blocked by a hook or exits non-zero.

<!-- a2a-compact-protocol-v2 -->
## A2A-COMPACT Wire Protocol (ASCII Contract + Pointers, Internal Agent Traffic Only)
Applies only after work is delegated to Orca workers, `/swarm` workers, or `run-opencode-batch.py`. Do not delegate extra tasks just to apply this protocol (`Direct by default` still governs).

- **Language boundary:** Use English telegraphic ASCII for `task-create --spec`, `send`, `reply`, `worker_done`, `/swarm` board posts, and batch worker reports. Keep final user responses, questions, and approval summaries (`toolSummary`) in Korean.
- **Reasoning & scope boundary:** Apply `A2A-COMPACT` ONLY to final reports on closed code/test/patch tasks (never restrict mid-task reasoning or tool calls). Set `"compact": false` / `--no-compact` for open-ended research, architecture exploration, long-form docs, or qualitative UI reviews.
- **Operators (Zero-Legend ASCII; no Unicode math):** Use `=>` (if-then), `->` (flow), `&&`/`||` (and/or), `!=`/`<=`, `:=` (assign), `ALL`/`ANY x in S`, `L10..20`. Never use Unicode math symbols (`∀`, `∃`, `⇒`, `¬`, `∈`, `≠`).
- **Explicit negation:** Never use bare `!` for prohibitions; write explicit `DENY:` or `MUST_NOT:`.
- **Pass-by-Reference:** Never paste source code, diffs, or full logs into inbox messages. Pass `SPEC:<path/to/spec.md>`, `path:L10-25`, `[note_id#section]`, `branch@sha`, or artifact paths (`verify.log`, `.orca/artifacts/<task_id>.*`). When a frozen `cos-mesh` `spec.md` exists, pass its path instead of re-summarizing it (keep `cos-mesh` required headings `## 완료 기준` and `## Verification` intact).
- **Coordinator -> Worker contract keys (omit empty):**
  ```text
  SPEC:<spec.md path or 1-line task> | OWN:[write paths] | RO:[read paths] | DENY:[off-limits]
  USER_CONSTRAINT: "<verbatim user rule>"
  RULE: <cond => effect> | INV: <invariants> | REJECT: [opt :: reason]
  POST: <exact verify cmd & expected result>
  ```
- **Lossless Zone (never abbreviate or paraphrase):** `USER_CONSTRAINT:` (verbatim), file paths, line ranges, code markers, CLI flags, numbers/units, and raw errors (`ERR:<1-2 lines> @ <log_path>`).
- **Gap handling (no fabrication):** If required facts or files are missing, stop and return `ST:NEED_CTX` with `ERR:[item :: why]`.
- **Worker -> Coordinator (`<= 5 lines`; pair with Orca `--files-modified` and `--report-path`):**
  ```text
  ST:<OK|FAIL|BLOCKED|NEED_DECISION|NEED_CTX> | T:<task_id> | REF:<branch@sha or cwd>
  CHG:<path:L1-L2(brief delta); ... or none>
  TST:<exact cmd=pass/total or not-run(reason)> | ERR:<1-2 lines @ log_path or [item :: why] or none>
  ART:<log/diff/evidence path or none> | NEXT:<merge|retry|review|ask>
  ```
- **Where the contract applies:** code-edit specs for Orca workers and `/swarm` need at least `OWN:` and `POST:`. Research and review specs need neither; state that they are read-only. A Claude Code hook (`contract-lint.mjs`) checks these specs and only warns; check one by hand with `python "D:\Orca\orca-tools\lint-contract.py" <spec-file>`.
- **Orca `worker_done` for code edits:** pass `--files-modified` and put `TST:` in the body; the other keys are optional.
- **`/swarm` reports:** list every issue with evidence. The 5-line limit does not apply.
- **Failure preservation (`fail_miss = 0`):** Never omit the verification command, pass/fail counts, or failure root cause to save tokens. Link the full failure log in `ART`.
- **Reviewer handoff:** For `cos-mesh`, pass `SPEC:<spec.md>`, `BASE:<base_commit>`, `ART:<verify.log>`, and the compact `worker_done` block; the reviewer inspects `git diff <base>..HEAD` directly and writes `review.json`. For non-`cos-mesh` Orca reviews, return `VERDICT: PASS | FAIL`, `ISSUE: [file:line :: counterexample]`, and optional `NOTE:` for non-blocking style.
- **Lists (`> 3` uniform items):** Compact tabular `items[N]{col1,col2}:` (TOON) is allowed only for flat uniform lists. Never use TOON for nested objects or tool-call arguments.
- **No over-compression:** Never invent opaque numeric codes or custom ciphers. Reuse existing worker sessions for sequential work on the same context and wait with `orca orchestration check --wait` instead of polling.

