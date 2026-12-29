# Why This Setup Is Structured This Way

> Language: **English** | [한국어](./WHY.ko.md)

This document records the design rationale, rejected alternatives, and measured results behind the rules, scripts, and protocols in `agents-setting`.

---

## 1. Single Source of Truth (No Rule Duplication)

- **Problem:** Duplicating routing and protocol rules across both Antigravity (`AGENTS.md`) and Claude Code (`CLAUDE.md`) causes drift and wastes system-prompt tokens on every turn, even when no workers are used.
- **Decision:** Keep full orchestration, model-routing, quota-guard, and `A2A-COMPACT` rules in one shared reference (`orchestration-routing.md` / `A2A-COMPACT.md`), and leave only one-line pointers in `AGENTS.md`, `CLAUDE.md`, and `swarm-routing.md`.
- **Rejected alternative:** Copying a 10-line `A2A-COMPACT` block into both `AGENTS.md` and `CLAUDE.md`.

---

## 2. Minimal `always_on` Rules + Progressive `model_decision` Loading

- **Mechanism:** Antigravity loads `~/.gemini/config/AGENTS.md` and `trigger: always_on` rules into every turn of a session. Rules with `trigger: model_decision` contribute only a short description until relevant.
- **Result:**
  - Reduced `always_on` rules from **4 files (74 lines) to 2 files (40 lines, -45.9%)**: `AGENTS.md` (12 lines) and `core-windows.md` (28 lines).
  - Kept every safety boundary (no `.env`/secrets reads, approval for destructive commands, no hidden test failures) intact in `core-windows.md`.
  - Moved situational procedures (`cos-guard-verify.md`, `free-worker-routing.md`, `visual-verification.md`) to `trigger: model_decision`.
  - Moved the 7-skill Obsidian plugin bundle out of auto-scan into the on-demand `skill-catalog/SKILL.md` index.

---

## 3. Direct by Default + `A2A-COMPACT` Only When Delegating

- **Measured baseline (2026-12-28):** For a ~250-line documentation task in Claude Code, delegating to a worker consumed **20,711 total output tokens**, while writing directly in the main session used **5,985 output tokens**.
- **Decision:** Never delegate single tasks just to "save tokens" (`Direct by default`). Apply `A2A-COMPACT` only when delegation is already warranted (parallel work, isolated worktrees, cross-family review, or free-worker batches).

---

## 4. `A2A-COMPACT` Wire Protocol & Structural Enforcement

Commercial APIs do not expose model hidden states or KV caches across sessions or vendors. `A2A-COMPACT` translates the same compression ideas to the text, file, and cache layer:

1. **Pass-by-Reference:** Pass `SPEC:<spec.md>`, `path:L1-L2`, `branch@sha`, and `ART:<log path>` instead of pasting code blocks, diffs, or full logs into inbox messages.
2. **English Telegraphic ASCII Inside, User Language Outside:** Use <= 5 lines of English ASCII (`ST|T|REF`, `CHG`, `TST|ERR`, `ART|NEXT`) for internal agent traffic, while keeping final user responses and approval summaries (`toolSummary`) in the user's language. Allow compact tabular TOON (`items[N]{col1,col2}:`) only for flat uniform lists (> 3 rows), never for nested objects or tool arguments.
3. **Zero Failure Omission (`fail_miss = 0`) & No Over-Compression:** Never strip failing test commands, pass/fail counts, or error root causes to save tokens, and never invent opaque numeric ciphers that inflate reasoning tokens and retries.
4. **Enforced in Code (`extras/free-worker-batch/run-opencode-batch.py`):** Free OpenCode workers do not run Claude hooks, so `run-opencode-batch.py` injects a static cache-friendly `A2A_COMPACT_PREFIX` by default (`--no-compact` or `"compact": false` to disable), validates output via pure `parse_a2a_compact()`, and accumulates multi-step `tokens` in the result JSON. `compact_ok` is telemetry-only; real `verify_cmd` failures always take precedence over `ST:OK`.

---

## 5. Measured Mini A/B Pilot (2026-12-29)

Five read-only diagnostic runs against a fixture containing one intentional `ZeroDivisionError` (`calc.py:7`):

| Case | Model / Route | Format | Measured Output | `compact_ok` | `fail_miss` | Retries / Questions |
| --- | --- | --- | --- | --- | --- | --- |
| `pilot_free_baseline` | `litellm-free/worker-open` | Korean prose (`compact: false`) | 444 output tokens / 777 chars | disabled | 0 | 0 |
| `pilot_free_compact` | `litellm-free/worker-open` | `A2A-COMPACT` 4 lines (`compact: true`) | 184 output tokens / 308 chars (**-58.6% tokens, -60.4% chars**) | true | 0 | 0 |
| `task_a5067b161db4` | `claude-sonnet-5-6` (`effort=low`) | Korean prose (`worker_done`) | 348 chars (> 680 UTF-8 bytes) | disabled | 0 | 0 |
| `task_27c5a665b473` | `claude-sonnet-5-6` (`effort=low`) | `A2A-COMPACT` 4 lines (`worker_done`) | 359 ASCII bytes | true | 0 | 0 |
| `task_4fdad4c86bdb` | `gemini-helium-medium` | `A2A-COMPACT` 1 line (`worker_done`) | 305 ASCII bytes | true | 0 | 0 |

---

## 6. Free-Worker Safety Boundaries (`extras/`)

- **Local LiteLLM allowlist:** `run-opencode-batch.py` restricts free workers to 6 allowlisted `litellm-free/worker-*` aliases behind `127.0.0.1:4000`, blocking accidental paid calls or fallback to unapproved models.
- **Sensitivity split & DLP:** Non-sensitive work uses `worker-open*`, sensitive/private code uses ZDR (`dc=deny`) aliases, and prompts/files matching secret patterns (`.env`, API keys, private keys) are blocked before dispatch.
- **Quota guard:** `check-openrouter-quota.ps1 -Threshold 50` halts all tracks immediately (`exit 3`) if `key_usage_usd > 0` is ever detected.
