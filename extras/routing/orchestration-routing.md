# Orca `/orchestration` & OpenCode 2 Routing (Shared Reference)

For Claude Code and Antigravity (`agy`), when delegating to Orca workers or choosing paid models.

Read this file first, then only the one you need:
- **Free workers** (`run-opencode-batch.py`, `opencode2`): `%USERPROFILE%\.agents\docs\orchestration-free-workers.md`
- **Paid Orca workers, COS-GUARD registration, or the A2A-COMPACT protocol** (also for `/swarm`): `%USERPROFILE%\.agents\docs\orchestration-paid-workers.md`

<!-- [open-first-priority-v1] -->
<!-- long-output-routing-v3 -->
## When to Use Workers
- **Free workers:** use them without asking when that saves main-session (paid) tokens (standing user request, 2027-01-02): writing the brief and checking the result clearly cost less than doing the work. Good fits: bulk or repetitive non-sensitive edits with a `verify_cmd`, and reading much material for a short answer. All limits below still apply.
- **Work directly** when the edit is small, the brief would be about as long as the work, or the whole output must be reread. (Measured once on 2026-12-28, ~250-line doc in Claude Code: delegating used 20,711 output tokens in total, direct writing 5,985.)
- **Paid Orca workers:** only when the user asks.

The rules below apply once work is being delegated.

## Free Tracks (sensitivity first; max 3 concurrent workers)
Only these 6 models are allowed, all through the local LiteLLM firewall (`127.0.0.1:4000`), with the `litellm-free/` prefix:

| Work | Track | Model |
| --- | --- | --- |
| Non-sensitive coding, tests, utilities, refactors | Open | `worker-open` |
| Non-sensitive UI/screenshot first-pass review | Open | `worker-open-vision` (`--file <path>`) |
| Sensitive/private code, higher-reasoning ZDR work | ZDR (OpenRouter `dc=deny` only) | `worker-glm` (`glm-5.3`, 1st choice) or `worker-flint` (`flint-v1.1`) |
| Sensitive UI/screenshot review | ZDR | `worker-vision` (falls back to `worker-vision-lite`) |
| Absolute secrets (`.env`, API keys, auth/security core) | None | Never a free worker; handle directly in `agy`/`claude` |

- Do not send non-sensitive work to `worker-glm`/`worker-flint` first: they drain the 1,000/day OpenRouter ZDR quota. Exception: large non-sensitive work (see "Size and timeout" in `orchestration-free-workers.md`).
- Never downgrade Sensitive/ZDR work to `worker-open*`.
- Never use built-in `opencode/*`, direct `openrouter/*`, paid models without `:free`, or external paid API keys.
- Open-track fallback chains: see the `ORCA-FALLBACK-CHAINS` block in `orchestration-free-workers.md`.

## Quota Guard & Escalation
Before launching a new `opencode2` worker, run `powershell -NoProfile -ExecutionPolicy Bypass -File "D:\Orca\orca-tools\check-openrouter-quota.ps1" -Threshold 50` and inspect both the JSON output and exit code:
- `exit 3` (`paid_usage_detected`) or `key_usage_usd > 0`: stop **all tracks** immediately and report to the user.
- `exit 1` (`error`): do not launch; report the verification error.
- `exit 2` (`fallback_required`), `404 (data policy)`, daily `429`, or 2 consecutive unresolved code errors:
  - **ZDR track:** stop retrying, preserve worktree changes, and hand off to `agy`/`claude`.
  - **Open track:** the runner bypasses OpenRouter `exit 2` and continues on the open chain; escalate to `agy`/`claude` only after 2 consecutive unresolved code errors or chain exhaustion.

<!-- orchestration-opt-v1 -->
## Parallel Fan-out & Verification Gates
Apply these rules when delegating parallel or multi-step work to Orca workers or `run-opencode-batch.py`.

1. **Header-First contract commit:** Before spawning parallel workers that share types, schemas, or interfaces, commit the contract files (`.d.ts`, Python `Protocol`, Pydantic or Zod models, Rust traits) on the base branch first. Branch each worker worktree from that commit so workers implement against the contract without reading each other's implementations.
2. **Short-Circuit 0-token gate:** Run deterministic static checks or unit tests before coordinator diff review (`verify_cmd` in `run-opencode-batch.py`, `## Verification` in `cos-guard` `spec.md`). Keep mechanical failures inside the worker retry loop (max 2 retries); `run-opencode-batch.py` condenses failure excerpts for retries and writes full raw output to `verify_log_path`.
