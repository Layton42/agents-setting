# A2A-COMPACT Wire Protocol (Internal Agent Traffic Only)

Compact text/file/cache wire format for commercial-API multi-agent orchestration (Claude, Gemini, OpenCode 2) where raw hidden states or KV caches cannot be shared across models.

- **Scope:** Apply only after work is delegated to Orca workers, `/swarm` workers, or batch workers (`run-opencode-batch.py`). Do not delegate extra work just to use this protocol (`Direct by default` still governs).
- **Language boundary:** Use English telegraphic ASCII for `task-create --spec`, `send`, `reply`, `worker_done`, `/swarm` board posts, and batch worker reports. Keep final user-facing responses, questions, and approval summaries (`toolSummary`) in the user's language.
- **Pass-by-Reference:** Never paste source code, diffs, or full logs into inbox messages. Pass `SPEC:<path/to/spec.md>`, `path:L1-L2`, `branch@sha`, or artifact paths (`verify.log`, `.orca/artifacts/<task_id>.*`). When a frozen `spec.md` exists, pass its path instead of re-summarizing it.
- **Coordinator -> Worker (`<= 5 lines`):**
  ```text
  SPEC:<spec.md path or 1-line goal> | SCOPE:<owned paths> | BASE:<branch@sha>
  DELTA:<extra constraint or none> | VERIFY:<exact cmd>
  ```
- **Worker -> Coordinator (`<= 5 lines`; pair with Orca `--files-modified` and `--report-path`):**
  ```text
  ST:<OK|FAIL|BLOCKED|NEED_DECISION> | T:<task_id> | REF:<branch@sha or cwd>
  CHG:<path:L1-L2(brief delta); ... or none>
  TST:<exact cmd=pass/total or not-run(reason)> | ERR:<1-line root cause or none>
  ART:<log/diff/evidence path or none> | NEXT:<merge|retry|review|ask>
  ```
- **Failure preservation (`fail_miss = 0`):** Never omit the verification command, pass/fail counts, or failure root cause to save tokens. Link full failure logs in `ART`.
- **Lists (`> 3` uniform rows):** Compact tabular `items[N]{col1,col2}:` (TOON) is allowed only for flat uniform lists. Never use TOON for nested objects or tool-call arguments.
- **No over-compression:** Never invent opaque numeric codes or custom ciphers. Reuse existing worker sessions for sequential work on the same context and wait with `orca orchestration check --wait` instead of polling.
