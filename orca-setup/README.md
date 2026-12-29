# Orca / Antigravity / Claude Public Setup Kit

> Language: **English** | [한국어](./README.ko.md)

Core Windows 11 setup kit for **Orca + Antigravity + Claude Code**, combining minimal always-on rules, on-demand skill indexing, and the `A2A-COMPACT` internal wire protocol.

- Design rationale & pilot measurements: [WHY.md](./WHY.md) ([한국어](./WHY.ko.md))
- Internal wire protocol: [A2A-COMPACT.md](./A2A-COMPACT.md)
- Optional external integrations (`run-opencode-batch.py`, LiteLLM routing, `cos-guard`, `visual_diff.py`): [../extras/README.md](../extras/README.md)

## Files and Target Paths

| Kit Path | Target Install Path | Loading Mode | Purpose |
| --- | --- | --- | --- |
| `gemini/config/AGENTS.md` | `%USERPROFILE%\.gemini\config\AGENTS.md` | `always_on` | Antigravity global entry rules (12 lines) |
| `gemini/config/rules/core-windows.md` | `%USERPROFILE%\.gemini\config\rules\core-windows.md` | `always_on` | Windows 11 safety boundaries & working principles (28 lines) |
| `gemini/config/rules/swarm-routing.md` | `%USERPROFILE%\.gemini\config\rules\swarm-routing.md` | `model_decision` | `/swarm` model routing & board wire format |
| `gemini/config/rules/visual-verification.md` | `%USERPROFILE%\.gemini\config\rules\visual-verification.md` | `model_decision` | UI/diagram visual verification rules |
| `claude/CLAUDE.md` | `%USERPROFILE%\.claude\CLAUDE.md` | `always_on` | Claude Code global rules |
| `agents/skills/skill-catalog/SKILL.md` | `%USERPROFILE%\.agents\skills\skill-catalog\SKILL.md` | `on-demand` | Archived specialist skill catalog |
| `A2A-COMPACT.md` | `%USERPROFILE%\.agents\docs\A2A-COMPACT.md` | reference | Internal agent wire protocol |
| `scripts/apply-setup.ps1` | (run from repo) | script | Backs up existing files and applies the kit |

## Quick Apply (Windows PowerShell)

```powershell
# 1. Dry-run preview
pwsh -NoProfile -File ".\scripts\apply-setup.ps1" -DryRun

# 2. Apply (existing files are backed up as *.bak-YYYYMMDD-HHmmss)
pwsh -NoProfile -File ".\scripts\apply-setup.ps1"
```

Start a new session after applying so updated `AGENTS.md` and `rules/*.md` take effect.
