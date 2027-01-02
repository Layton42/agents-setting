# agents-setting

Language: **English** | [한국어](./README.ko.md)

Portable Windows 11 configuration kit for Orca, Antigravity (`agy`), Claude Code, and OpenCode 2. It keeps always-on prompts minimal, loads specialist rules on demand, enforces `A2A-COMPACT` on delegated traffic, and isolates temp cleanup behind a fail-closed quarantine script.

## Repository layout

| Path | Target install path | Mode | Purpose |
| --- | --- | --- | --- |
| `orca-setup/gemini/config/AGENTS.md` | `%USERPROFILE%\.gemini\config\AGENTS.md` | `always_on` | Antigravity global entry rules (12 lines) |
| `orca-setup/gemini/config/rules/core-windows.md` | `%USERPROFILE%\.gemini\config\rules\core-windows.md` | `always_on` | Windows 11 safety boundaries and working rules (28 lines) |
| `orca-setup/gemini/config/rules/swarm-routing.md` | `%USERPROFILE%\.gemini\config\rules\swarm-routing.md` | `model_decision` | `/swarm` model routing and wire format |
| `orca-setup/gemini/config/rules/visual-verification.md` | `%USERPROFILE%\.gemini\config\rules\visual-verification.md` | `model_decision` | UI and diagram visual verification rules |
| `orca-setup/claude/CLAUDE.md` | `%USERPROFILE%\.claude\CLAUDE.md` | `always_on` | Claude Code global entry rules |
| `orca-setup/agents/skills/skill-catalog/SKILL.md` | `%USERPROFILE%\.agents\skills\skill-catalog\SKILL.md` | `on-demand` | Index for archived specialist skills |
| `orca-setup/A2A-COMPACT.md` | `%USERPROFILE%\.agents\docs\A2A-COMPACT.md` | reference | Internal agent wire protocol |
| `orca-setup/scripts/apply-setup.ps1` | run from repo | script | Backs up existing files and applies `orca-setup/` |
| `scripts/export-from-local.ps1` | run from repo | script | Exports sanitized live configs/tools and audits for PII/secrets |
| `extras/` | copy as needed to `D:\Orca\orca-tools\` | optional | Batch runner, `pack-context.py`, timeout report, routing, `cos-guard`, temp cleanup, `visual_diff.py` |

See [WHY.md](./WHY.md) ([한국어](./WHY.ko.md)) for design rationale and measured results, and [extras/README.md](./extras/README.md) for optional tool modules.

## Quick start (Windows PowerShell)

```powershell
# Preview target paths without writing files
pwsh -NoProfile -File ".\orca-setup\scripts\apply-setup.ps1" -DryRun

# Apply core setup (backs up existing files as *.bak-YYYYMMDD-HHmmss)
pwsh -NoProfile -File ".\orca-setup\scripts\apply-setup.ps1"

# Refresh sanitized export from local configs/tools and verify zero PII/secrets
pwsh -NoProfile -File ".\scripts\export-from-local.ps1"
```

Start a new session after applying so updated `AGENTS.md` and `rules/*.md` take effect.

## Privacy and security

- No API keys, tokens, `.env` files, personal usernames, or private project paths are stored here.
- All user home paths use `%USERPROFILE%`, verified automatically by `scripts/export-from-local.ps1`.
