# agents-setting

> Language: **English** | [한국어](./README.ko.md)

Portable Windows 11 configuration kit for **Orca + Antigravity (`agy`) + Claude Code + OpenCode 2**, built around minimal always-on system prompts, progressive skill disclosure, and the `A2A-COMPACT` internal agent wire protocol.

## Repository Structure

- **[orca-setup/](./orca-setup/README.md)** — Core setup kit anyone can apply directly:
  - `gemini/config/`: `AGENTS.md` (12 lines, `always_on`), `rules/core-windows.md` (28 lines, `always_on`), `rules/swarm-routing.md` (`model_decision`), `rules/visual-verification.md` (`model_decision`)
  - `claude/CLAUDE.md`
  - `agents/skills/skill-catalog/SKILL.md` (on-demand index for archived specialist skills)
  - `A2A-COMPACT.md`, `WHY.md`, `scripts/apply-setup.ps1`
- **[extras/](./extras/README.md)** — Optional external integrations and guard tools:
  - `free-worker-batch/`: `run-opencode-batch.py`, `check-openrouter-quota.ps1`
  - `routing/`: `orchestration-routing.md`, `free-worker-routing.md`
  - `cos-guard/`: `cos-open-worker.ps1`, `cos-guard-verify.md`, `cos.example.json`
  - `visual/`: `visual_diff.py`
- **[WHY.md](./WHY.md)** ([한국어](./WHY.ko.md)) — Design rationale, rejected alternatives, and measured pilot data.

## Quick Start (Windows PowerShell)

```powershell
# 1. Preview target paths without writing files
pwsh -NoProfile -File ".\orca-setup\scripts\apply-setup.ps1" -DryRun

# 2. Apply core setup (backs up existing files as *.bak-YYYYMMDD-HHmmss)
pwsh -NoProfile -File ".\orca-setup\scripts\apply-setup.ps1"
```

Copy only the modules you need from `extras/` into your local tools directory (for example `D:\orca-tools\`).

## Privacy & Security
- Contains no API keys, tokens, `.env` files, personal usernames, or private project paths.
- All user home paths use `%USERPROFILE%`.
