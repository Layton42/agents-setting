# A2A-COMPACT Wire Protocol v2 (ASCII Contract + Pointers, Internal Agent Traffic Only)

Compact text/file/cache wire format for commercial-API multi-agent orchestration (Claude, Gemini, OpenCode 2) where raw hidden states or KV caches cannot be shared across models.

- **Scope:** Apply only after work is delegated to Orca workers, `/swarm` workers, or batch workers (`run-opencode-batch.py`). Do not delegate extra work just to use this protocol (`Direct by default` still governs).
- **Language boundary:** Use English telegraphic ASCII for `task-create --spec`, `send`, `reply`, `worker_done`, `/swarm` board posts, and batch worker reports. Keep final user-facing responses, questions, and approval summaries (`toolSummary`) in the user's language.
- **Reasoning & scope boundary:** Apply `A2A-COMPACT` ONLY to final reports on closed code/test/patch tasks (never restrict mid-task reasoning or tool calls). Set `"compact": false` / `--no-compact` for open-ended research, architecture exploration, long-form docs, or qualitative UI reviews.
- **Operators (Zero-Legend ASCII; no Unicode math):** Use `=>` (if-then), `->` (flow), `&&`/`||` (and/or), `!=`/`<=`, `:=` (assign), `ALL`/`ANY x in S`, `L10..20`. Avoid Unicode math symbols (`∀`, `∃`, `⇒`, `¬`, `∈`, `≠`) that split into multi-token sequences or confuse lightweight backup models.
- **Explicit negation:** Never use bare `!` for prohibitions; write explicit `DENY:` or `MUST_NOT:`.
- **Pass-by-Reference:** Never paste source code, diffs, or full logs into inbox messages. Pass `SPEC:<path/to/spec.md>`, `path:L10-25`, `[note_id#section]`, `branch@sha`, or artifact paths (`verify.log`, `.orca/artifacts/<task_id>.*`). When a frozen `spec.md` exists, pass its path instead of re-summarizing it.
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
- **Failure preservation (`fail_miss = 0`):** Never omit the verification command, pass/fail counts, or failure root cause to save tokens. Link full failure logs in `ART`.
- **Reviewer handoff:** Return `VERDICT: PASS | FAIL`, `ISSUE: [file:line :: counterexample]`, and optional `NOTE:` for non-blocking style (or structured `review.json` when using `cos-mesh`).
- **Lists (`> 3` uniform rows):** Compact tabular `items[N]{col1,col2}:` (TOON) is allowed only for flat uniform lists. Never use TOON for nested objects or tool-call arguments.
- **No over-compression:** Never invent opaque numeric codes or custom ciphers. Reuse existing worker sessions for sequential work on the same context and wait with `orca orchestration check --wait` instead of polling.
