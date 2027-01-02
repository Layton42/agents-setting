# Extras (Optional External Integrations & Tools)

Optional modules kept separate from core `../orca-setup/`. Copy only what your environment uses into `D:\Orca\orca-tools\` (the scripts hard-code this path; edit them if you install elsewhere).

## `free-worker-batch/`
- `run-opencode-batch.py` + `orca_batch/` (`dlp_guard.py`, `compact_wire.py`, `contract.py`, `preflight.py`, `checkpoint.py`, `telemetry.py`, `worker_proc.py`, `proc_tree.py`): Modular OpenCode 2 batch runner behind local LiteLLM (`127.0.0.1:4000`) with 6-model allowlist, DLP secret scan, quota guard, `A2A-COMPACT` enforcement, contract and preflight checks, `--resume` checkpoints, and structured `timeout-incidents.jsonl` logging.
- `pack-context.py`: Static symbol-map, 1-hop import/caller, and opt-in brain/lessons context packer (skips sensitive files).
- `report-timeouts.py`: Aggregates `timeout-incidents.jsonl` by `timeout_kind`, `model`, `last_evt`, and last tool in `tool_trace`, printing fix candidates (also available via `run-opencode-batch.py --report-timeouts`).
- `lint-contract.py`: Checks one worker spec (file or stdin) against the contract grammar in `orca_batch/contract.py`.
- `check-openrouter-quota.ps1`: OpenRouter daily free-quota and paid-usage guard (`$env:LITELLM_OPENROUTER_API_KEY`).

## `temp-cleanup/` (임시파일 안전 격리 및 OS 7일 TTL 자동정리)
- `safe-trash-temp.mjs`: Fail-closed quarantine utility moving allowlisted temp files (`agent-tmp`, `chat-scratch`, `acp-temp`, `agy-sessions\*\brain\*\scratch`) into `D:\Orca\orca-tools\_trash\<YYYYMMDD>\` with JSONL audit logs. Rejects `..`, symlinks/NTFS junctions, `.git`/`.env`/`secrets`, allowlist roots, `D:\Orca\workspaces\Temp`, and >100 files / >50 MB.
  - Agent usage (single literal call, no chaining/pipes/variables/wildcards):
    `node "D:\Orca\orca-tools\safe-trash-temp.mjs" "%USERPROFILE%\AppData\Local\Temp\agent-tmp\<file>"`
- `purge-expired-temp.ps1`: OS-level 7-day TTL purge script for `D:\Orca\orca-tools\_trash\` and `%USERPROFILE%\AppData\Local\Temp\agent-tmp\` (skips reparse points and protects root directories).
- `setup-temp-ttl-cleanup.ps1`: Idempotent Windows Task Scheduler registration script (`Daily` + `AtLogOn`).

## `routing/`
- `orchestration-routing.md`: Read first. When to delegate, track and sensitivity choice, prohibitions, quota guard, and shared fan-out rules.
- `orchestration-free-workers.md`: Free workers only. `run-opencode-batch.py` usage, task JSON, report gates, `--resume`, and fallback chains.
- `orchestration-paid-workers.md`: Paid Orca workers and `/swarm`. Model table, COS-GUARD worktree registration, and the `A2A-COMPACT` protocol.
- `free-worker-routing.md`: Conditional Antigravity rule (`trigger: model_decision`).

## `cos-guard/`
- `cos-open-worker.ps1`: `cos-mesh` worktree and tier registration wrapper.
- `cos-guard-verify.md`: Conditional rule (`trigger: model_decision`) for comparing commits without unregistered worktrees.
- `cos.example.json`: Sanitized `cos.json` template.

## `visual/`
- `visual_diff.py`: Screenshot diff, contact-sheet generator, and brand-color checker.
