---
trigger: model_decision
description: Antigravity native /swarm worker routing (Neon, Helium, Opus 5.5). Load only when paid subscription models are required for Antigravity-internal /swarm (after checking Free-First worker-open in orchestration-routing.md).
---

# Native `/swarm` Worker Routing (Antigravity-Internal Only)

<!-- [open-first-priority-v1] -->
> **Free-First Gate:** Before entering `/swarm`, route non-sensitive scoped coding, refactoring, unit tests, or boilerplate to `python "D:\Orca\orca-tools\run-opencode-batch.py" --model litellm-free/worker-open` (per `%USERPROFILE%\.agents\docs\orchestration-routing.md`). Use `/swarm` only when subscription models (`Neon`/`Helium`/`Opus`) are genuinely required (absolute secrets, complex cross-family verification, or exhausted free tracks).

Use `workspace: "share"` when multiple workers edit concurrently. (`/swarm` cannot invoke free OpenCode workers; run them separately via `python "D:\Orca\orca-tools\run-opencode-batch.py"` with `--timeout 300` or higher.)

- **Orchestrator / Coordinator (main session)**: `gemini-4-neon-high` — specs, decomposition, final merge decisions.
- **Fast Executor**: `gemini-helium-high` (or `gemini-helium-medium` for simple edits) — scoped coding, refactoring, unit tests, boilerplate, 512K exploration.
- **Builder / Complex Implementation**: `claude-opus-5-5-high` *(switch to `claude-opus-5-6` once enabled in `agy models`; use Orca `--agent claude --model claude-opus-5-6` when Opus 5.6 is needed today)*.
- **Cross-Family Verifier**: `gemini-4-neon-high` — independently verifies Claude outputs with real tests/simulations; for high-stakes algorithms/math, compare parallel `claude-opus-5-5-high` and `gemini-4-neon-high` runs before merging.
- **Board Wire Format**: Use the `A2A-COMPACT` English ASCII format in `%USERPROFILE%\.agents\docs\orchestration-paid-workers.md` for `/swarm` briefs and worker status posts; keep final user-facing reports in Korean.
