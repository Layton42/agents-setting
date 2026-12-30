# Orca `/orchestration` & OpenCode 2 Routing (Shared Reference)

For Claude Code and Antigravity (`agy`), when delegating to Orca workers or choosing paid models.

<!-- [open-first-priority-v1] -->
<!-- long-output-routing-v3 -->
## When to Use Workers
Only when the user asks for Orca/free workers. Otherwise the main session works directly, whatever the task size or output length; do not delegate to save tokens. (Measured once on 2026-12-28, ~250-line doc in Claude Code: delegating used 20,711 output tokens in total, direct writing 5,985.) The rules below apply once work is being delegated.

## Free Tracks (sensitivity first; max 3 concurrent workers)
Only these 6 models are allowed, all through the local LiteLLM firewall (`127.0.0.1:4000`), with the `litellm-free/` prefix:

| Work | Track | Model |
| --- | --- | --- |
| Non-sensitive coding, tests, utilities, refactors | Open | `worker-open` |
| Non-sensitive UI/screenshot first-pass review | Open | `worker-open-vision` (`--file <path>`) |
| Sensitive/private code, higher-reasoning ZDR work | ZDR (OpenRouter `dc=deny` only) | `worker-glm` (`glm-5.3`, 1st choice) or `worker-flint` (`flint-v1.1`) |
| Sensitive UI/screenshot review | ZDR | `worker-vision` (falls back to `worker-vision-lite`) |
| Absolute secrets (`.env`, API keys, auth/security core) | None | Never a free worker; handle directly in `agy`/`claude` |

- Do not send non-sensitive work to `worker-glm`/`worker-flint` first: they drain the 1,000/day OpenRouter ZDR quota. Exception: large non-sensitive work (see Running Free Workers).
- Never downgrade Sensitive/ZDR work to `worker-open*`.
- Never use built-in `opencode/*`, direct `openrouter/*`, paid models without `:free`, or external paid API keys.
- `worker-open`: `worker-open` (hydrogen) → `nim-qwen4-backup` (qwen4) → `nim-nemotron-vl-backup` (nemotron-super) → `gemini-flash-backup` (gemini-3.7-flash) → `zai-47-backup` (glm-4.7-flash)
- `worker-open-vision`: `worker-open-vision` (gemini-3.7-flash) → `nim-nemotron-vl-backup` (nemotron-super) → `nim-qwen4-backup` (qwen4) → `gemini-lite-backup` (gemini-3.5-flash-lite) → `gemma4-31b-backup` (gemma-4-31b)

<!-- free-worker-scope-pack-v1 -->
## Running Free Workers
- **Command:** `python "D:\orca-tools\run-opencode-batch.py" --timeout 300` with `--tasks <file.json>` or `--model <id> --prompt "..." [--file <path>] [--verify-cmd "..."]`. It enforces the allowlist, quota check, concurrency cap, closed stdin, fast-abort on `429`/`404`, `idle_timeout_s=240`, `A2A-COMPACT` output formatting (disable with `--no-compact` or `"compact": false`), condensed `verify_cmd` failure retries, raw output offloading (`output_log_path`, `--max-inline-output 800`), `--resume` checkpointing, and `worker-open` → `worker-flint` fallback.
- **No direct launch:** never call `orca orchestration worker-start --agent opencode2` / `--agent opencode`; without `--model` it falls to the blocked `opencode/big-pickle` and fails (`provider.no-route`). If unavoidable, use an existing worktree and pass `--model litellm-free/worker-flint`.
- **Task JSON:** a top-level array; every task needs `"id"`, `"allowed_paths"` (activates the start-editing-within-3-tool-calls guard), and an isolated-worktree `"cwd"`. Add `"verify_cmd"` for code edits and optional `"context_pack": {"targets": [...], "symbols": [...], "include_snippets": true}` to inject a static symbol map automatically.
- **Context:** supply target file paths, key symbols, and line ranges.
- **Scope:** at most 3 modified files and no new crates/structures; otherwise split or handle directly.
- **Size and timeout:** small/single-feature edits → `worker-open`, 300s or higher (never 240 or lower). Large single-file algorithms or multi-feature builds → start with `worker-flint` at 360s, or split into 2 tasks. On timeout or `scope_violation`, escalate immediately.
- **Audit:** check the models actually used in `actual_models` / `actual_model_match` in the result JSON, or `D:\orca-tools\litellm-free\logs\actual-models-YYYYMMDD.jsonl`.

## Quota Guard & Escalation
Before launching a new `opencode2` worker, run `powershell -NoProfile -ExecutionPolicy Bypass -File "D:\orca-tools\check-openrouter-quota.ps1" -Threshold 50` and inspect both the JSON output and exit code:
- `exit 3` (`paid_usage_detected`) or `key_usage_usd > 0`: stop **all tracks** immediately and report to the user.
- `exit 1` (`error`): do not launch; report the verification error.
- `exit 2` (`fallback_required`), `404 (data policy)`, daily `429`, or 2 consecutive unresolved code errors:
  - **ZDR track:** stop retrying, preserve worktree changes, and hand off to `agy`/`claude`.
  - **Open track:** the runner bypasses OpenRouter `exit 2` and continues on the open chain; escalate to `agy`/`claude` only after 2 consecutive unresolved code errors or chain exhaustion.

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
   - Write `D:\orca-tools\cos-guard\.cos\tasks\<task-id>\spec.md` first. It needs non-empty `## 완료 기준` and `## Verification` sections (keep these headings verbatim; template in the cos-mesh `plan` skill).
   - Run `pwsh -NoProfile -ExecutionPolicy Bypass -File "D:\orca-tools\cos-open-worker.ps1" -Task "<task-id>" -Worktree "<worktree-path>" -Owned "<owned-paths>" -Tier opus`. Tiers: `opus`, `sonnet`, `neon`, `free` (`medium` maps to `sonnet`).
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
- **Failure preservation (`fail_miss = 0`):** Never omit the verification command, pass/fail counts, or failure root cause to save tokens. Link the full failure log in `ART`.
- **Reviewer handoff:** For `cos-mesh`, pass `SPEC:<spec.md>`, `BASE:<base_commit>`, `ART:<verify.log>`, and the compact `worker_done` block; the reviewer inspects `git diff <base>..HEAD` directly and writes `review.json`. For non-`cos-mesh` Orca reviews, return `VERDICT: PASS | FAIL`, `ISSUE: [file:line :: counterexample]`, and optional `NOTE:` for non-blocking style.
- **Lists (`> 3` uniform items):** Compact tabular `items[N]{col1,col2}:` (TOON) is allowed only for flat uniform lists. Never use TOON for nested objects or tool-call arguments.
- **No over-compression:** Never invent opaque numeric codes or custom ciphers. Reuse existing worker sessions for sequential work on the same context and wait with `orca orchestration check --wait` instead of polling.

<!-- orchestration-opt-v1 -->
## Parallel Fan-out & Verification Gates
Apply these four rules when delegating parallel or multi-step work to Orca workers or `run-opencode-batch.py`.

1. **Header-First contract commit:** Before spawning parallel workers that share types, schemas, or interfaces, commit the contract files (`.d.ts`, Python `Protocol`, Pydantic or Zod models, Rust traits) on the base branch first. Branch each worker worktree from that commit so workers implement against the contract without reading each other's implementations.
2. **Short-Circuit 0-token gate:** Run deterministic static checks or unit tests before coordinator diff review (`verify_cmd` in `run-opencode-batch.py`, `## Verification` in `cos-guard` `spec.md`). Keep mechanical failures inside the worker retry loop (max 2 retries); `run-opencode-batch.py` condenses failure excerpts for retries and writes full raw output to `verify_log_path`.
3. **Lightweight context packing:** Before dispatching free workers, slice target symbols and 1-hop local imports or callers with `python "D:\orca-tools\pack-context.py" --cwd <repo> --target <path> [--symbol <name>] [--include-snippets]`, or set `"context_pack"` in the task JSON. `pack-context.py` skips sensitive files and emits signatures only for related files.
4. **Output offloading & batch `--resume`:** `run-opencode-batch.py` parses `A2A-COMPACT` on the full output, saves raw output to `output_log_path` under `D:\orca-tools\litellm-free\logs\batch-outputs\YYYYMMDD\`, caps inline JSON output to `--max-inline-output` (default `800`, `0` disables), records `changed_files`, and writes checkpoints to `<tasks>.state.json` (override with `--state-file`). Re-run partially failed batches with `--resume` to skip succeeded tasks whose inputs and file states still match.

<!-- ORCA-FALLBACK-CHAINS:START -->
### 실제 LiteLLM Open 트랙 폴백 체인 (`config.yaml` 별칭 기준)
- `worker-open`: `worker-open` (hydrogen) → `nim-qwen4-backup` (qwen4) → `nim-nemotron-vl-backup` (nemotron-super) → `gemini-flash-backup` (gemini-3.7-flash) → `zai-47-backup` (glm-4.7-flash)
- `worker-open-vision`: `worker-open-vision` (gemini-3.7-flash) → `nim-nemotron-vl-backup` (nemotron-super) → `nim-qwen4-backup` (qwen4) → `gemini-lite-backup` (gemini-3.5-flash-lite) → `gemma4-31b-backup` (gemma-4-31b)
- 무응답 제한(`idle_timeout_s`): 기본 `240`초 (태스크 JSON `"idle_timeout_s"` 또는 CLI `--idle-timeout`으로 개별 조정 가능)
<!-- ORCA-FALLBACK-CHAINS:END -->
