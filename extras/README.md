# Extras (Optional External Integrations & Tools)

> Language: **English** | [한국어](./README.ko.md)

Optional modules kept separate from the core `../orca-setup/` kit. Pick only what your environment uses.

- `free-worker-batch/`
  - `run-opencode-batch.py`: Safe batch runner for OpenCode 2 behind a local LiteLLM proxy (`127.0.0.1:4000`) with model allowlist, DLP secret scan, quota guard, default `A2A-COMPACT` injection/validation, and multi-step token accumulation.
  - `check-openrouter-quota.ps1`: OpenRouter daily free-quota and paid-usage guard (reads `$env:LITELLM_OPENROUTER_API_KEY`).
- `routing/`
  - `orchestration-routing.md`: Unified free/paid model routing, quota guard, and `A2A-COMPACT` protocol reference.
  - `free-worker-routing.md`: Conditional Antigravity rule (`trigger: model_decision`).
- `cos-guard/`
  - `cos-open-worker.ps1`: `cos-mesh` worktree/tier registration wrapper.
  - `cos-guard-verify.md`: Conditional rule (`trigger: model_decision`) for comparing past commits without unregistered worktrees.
  - `cos.example.json`: Sanitized `cos.json` template.
- `visual/`
  - `visual_diff.py`: Screenshot diff, contact-sheet generator, and brand-color checker.
