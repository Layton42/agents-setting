---
trigger: model_decision
description: Running free OpenCode workers (opencode2 / litellm-free/*) via run-opencode-batch.py with timeout >= 300s
---

# Free OpenCode Workers

- Run them only via `python D:\Orca\orca-tools\run-opencode-batch.py` with `--timeout 300` or higher (never 240 or lower).
- Never call `orca orchestration worker-start --agent opencode2` / `--agent opencode` directly; if unavoidable, always pass `--model litellm-free/worker-flint`.
- Task JSON fields, model choice by task size, and audit logs: `%USERPROFILE%\.agents\docs\orchestration-free-workers.md` (read `orchestration-routing.md` there first).
