# Free Workers: `run-opencode-batch.py` (Shared Reference)

Read `%USERPROFILE%\.agents\docs\orchestration-routing.md` first: track and sensitivity choice, prohibitions, and the quota guard are there and still apply.

<!-- [open-first-priority-v1] -->
<!-- free-worker-scope-pack-v1 -->
## Running Free Workers
- **Command:** `python "D:\Orca\orca-tools\run-opencode-batch.py" --timeout 300` with `--tasks <file.json>` or `--model <id> --prompt "..." [--file <path>] [--verify-cmd "..."]`. It enforces the allowlist, quota check, concurrency cap, closed stdin, fast-abort on `429`/`404`, idle timeout, `A2A-COMPACT` output formatting (disable with `--no-compact` or `"compact": false`), and `worker-open` → `worker-flint` fallback. Context-pack, output-log, and `--resume` details are below; for retries see "Parallel Fan-out" item 2 in `orchestration-routing.md`.
- **No direct launch:** never call `orca orchestration worker-start --agent opencode2` / `--agent opencode`; without `--model` it falls to the blocked `opencode/big-pickle` and fails (`provider.no-route`). If unavoidable, use an existing worktree and pass `--model litellm-free/worker-flint`.
- **Task JSON:** a top-level array; every task needs `"id"`, `"allowed_paths"` (activates the start-editing-within-3-tool-calls guard), and an isolated-worktree `"cwd"`. Add `"verify_cmd"` for code edits and optional `"context_pack": {"targets": [...], "symbols": [...], "include_snippets": true}`.
- **Contract fields (optional):** `"rule"` (each `condition => effect`), `"inv"`, `"deny"`, `"post"`; string or list of strings. The runner renders them as `RULE:`/`INV:`/`DENY:`/`POST:` lines. Using any of them requires `"post"` and `"allowed_paths"`. Bare `!edit`, single `|`, or Unicode math in `rule`/`inv`/`deny` stops the whole batch as `invalid_contract` before launch; wrap code in backticks.
- **Report gate:** an invalid A2A-COMPACT report is re-requested once (format only, no verify retry used), then ends as `report_malformed`; `ERR` may be omitted on `ST:OK`. `ST:FAIL` without `verify_cmd` ends as `worker_failed`.
- **Gates:** with `allowed_paths` set, an `ST:OK` report whose `CHG` still differs from `git status` after one correction ends as `chg_mismatch` (opt out with `"strict_chg_verify": false`). Optional `"preflight_cmd"` runs once per worktree, sequentially, before any worker starts; on failure the task ends as `preflight_failed` without launching. Use it for git-ignored setup a new worktree lacks (e.g. dependency install).
- **Context:** supply target file paths, key symbols, and line ranges.
- **Scope:** at most 3 modified files and no new crates/structures; otherwise split or handle directly.
- **Size and timeout:** small/single-feature edits → `worker-open`, 300s or higher (never 240 or lower). Large single-file algorithms or multi-feature builds → start with `worker-flint` at 360s, or split into 2 tasks. On timeout or `scope_violation`, escalate immediately.
- **Audit:** check the models actually used in `actual_models` / `actual_model_match` in the result JSON, or `D:\Orca\orca-tools\litellm-free\logs\actual-models-YYYYMMDD.jsonl`.

## Context Packs & Batch Output
- **Lightweight context packing:** Before dispatching free workers, slice target symbols and 1-hop local imports or callers with `python "D:\Orca\orca-tools\pack-context.py" --cwd <repo> --target <path> [--symbol <name>] [--include-snippets]`, or set `"context_pack"` (see Task JSON). `pack-context.py` skips sensitive files and emits signatures only for related files.
- **Output offloading & batch `--resume`:** `run-opencode-batch.py` parses `A2A-COMPACT` on the full output, saves raw output to `output_log_path` under `D:\Orca\orca-tools\litellm-free\logs\batch-outputs\YYYYMMDD\`, caps inline JSON output to `--max-inline-output` (default `800`, `0` disables), records `changed_files`, and writes checkpoints to `<tasks>.state.json` (override with `--state-file`). Re-run partially failed batches with `--resume` to skip succeeded tasks whose inputs and file states still match.

<!-- ORCA-FALLBACK-CHAINS:START -->
### 실제 LiteLLM Open 트랙 폴백 체인 (`config.yaml` 별칭 기준)
- `worker-open`: `worker-open` (hydrogen) → `nim-qwen4-backup` (qwen4) → `nim-nemotron-vl-backup` (nemotron-super) → `gemini-flash-backup` (gemini-3.7-flash) → `zai-47-backup` (glm-4.7-flash)
- `worker-open-vision`: `worker-open-vision` (gemini-3.7-flash) → `nim-nemotron-vl-backup` (nemotron-super) → `nim-qwen4-backup` (qwen4) → `gemini-lite-backup` (gemini-3.5-flash-lite) → `gemma4-31b-backup` (gemma-4-31b)
- 무응답 제한(`idle_timeout_s`): 기본 `240`초 (태스크 JSON `"idle_timeout_s"` 또는 CLI `--idle-timeout`으로 개별 조정 가능)
<!-- ORCA-FALLBACK-CHAINS:END -->
