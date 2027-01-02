# Why this setup is structured this way

Language: **English** | [한국어](./WHY.ko.md)

This document records the design rationale, rejected alternatives, and measured results behind `agents-setting`.

## 1. Single source of truth and minimal always-on prompts

Duplicating routing rules across `AGENTS.md` and `CLAUDE.md` causes drift and burns tokens on every turn. The full rules live in shared reference files, with short pointers in entry files. `orchestration-routing.md` holds what every delegation needs (when to delegate, sensitivity limits, prohibitions, quota) and points to `orchestration-free-workers.md` or `orchestration-paid-workers.md` (COS-GUARD, `A2A-COMPACT`). `A2A-COMPACT.md` is the standalone protocol reference.

The routing file was split by use on 2027-01-02. An agent used to read all 14,939 characters for any delegation; it now reads 9,088 for free workers (-39%) or 11,156 for paid workers (-25%). Compressing the wording further was rejected because it saved little and risked blurring prohibitions and exceptions. Those safety rules stay in the file that is read first.

Always-on Antigravity rules dropped from 4 files (74 lines) to 2 files (40 lines, -45.9%): `AGENTS.md` (12 lines) and `core-windows.md` (28 lines). Situational rules (`cos-guard-verify.md`, `free-worker-routing.md`, `visual-verification.md`) load under `trigger: model_decision`, and specialist skills load from `skill-catalog/SKILL.md`.

## 2. Direct by default and A2A-COMPACT when delegating

Measured on 2026-12-28 for a ~250-line doc in Claude Code: delegating consumed 20,711 total output tokens, while direct writing used 5,985. Single tasks run directly in the main session.

When delegation is warranted (parallel work, isolated worktrees, cross-family review, free-worker batches), internal traffic uses `A2A-COMPACT`: pass-by-reference pointers (`SPEC:`, `path:L1-L2`, `branch@sha`, `ART:`), <= 5 lines of English ASCII (`ST|T|REF`, `CHG`, `TST|ERR`, `ART|NEXT`), zero failure omission (`fail_miss = 0`), and user language kept for user-facing replies.

## 3. Measured mini A/B pilot (2026-12-29)

Five read-only runs against a fixture with one intentional `ZeroDivisionError` (`calc.py:7`):

| Case | Route | Format | Measured output | `compact_ok` | `fail_miss` |
| --- | --- | --- | --- | --- | --- |
| `pilot_free_baseline` | `litellm-free/worker-open` | Korean prose (`compact: false`) | 444 output tokens / 777 chars | disabled | 0 |
| `pilot_free_compact` | `litellm-free/worker-open` | `A2A-COMPACT` 4 lines (`compact: true`) | 184 output tokens / 308 chars (-58.6% tokens, -60.4% chars) | true | 0 |
| `task_a5067b161db4` | `claude-sonnet-5-6` (`low`) | Korean prose (`worker_done`) | 348 chars (> 680 UTF-8 bytes) | disabled | 0 |
| `task_27c5a665b473` | `claude-sonnet-5-6` (`low`) | `A2A-COMPACT` 4 lines (`worker_done`) | 359 ASCII bytes | true | 0 |
| `task_4fdad4c86bdb` | `gemini-helium-medium` | `A2A-COMPACT` 1 line (`worker_done`) | 305 ASCII bytes | true | 0 |

## 4. Modular batch runner and timeout observability

`run-opencode-batch.py` enforces the 6-model local LiteLLM allowlist, DLP secret scanning, OpenRouter quota blocking (`exit 3` on `key_usage_usd > 0`), and `verify_cmd` precedence over `ST:OK`.

Stage 2 split the 1,904-line monolith into a thin entrypoint (<= 450 lines) plus `orca_batch/` (`dlp_guard.py`, `compact_wire.py`, `checkpoint.py`, `telemetry.py`, `worker_proc.py`) with zero runtime monkey-patches. Later additions are `contract.py` (contract grammar), `preflight.py` (setup check before launch), and `proc_tree.py` (process-tree cleanup). Timeout aborts (`wall`, `idle`, `provider`) append structured records to `timeout-incidents.jsonl`, summarized by `report-timeouts.py` or `--report-timeouts`.

## 5. Fail-closed temp quarantine without AI delete permissions

AI sessions keep all shell delete bans (`rm`, `Remove-Item`, `git rm`, programmatic delete) intact. Temporary scripts write to `%USERPROFILE%\AppData\Local\Temp\agent-tmp\`. Agents clean up managed temp paths only via `node "D:\Orca\orca-tools\safe-trash-temp.mjs" "<path>"`, which validates hardcoded `os.homedir()` allowlist roots, rejects symlinks/junctions/`.git`/`.env`/`secrets`, enforces caps (<= 100 files, <= 50 MB), moves targets into `D:\Orca\orca-tools\_trash\<YYYYMMDD>\`, and logs JSONL audits. An OS-level Windows Task Scheduler job (`purge-expired-temp.ps1`) purges items older than 7 days.
