# Antigravity Hybrid Configuration

## Delegation & Orca/OpenCode 2 Routing
<!-- [open-first-priority-v1] -->
- **Direct by default:** do the work and write the output yourself, whatever the length; verify long output with one script. Exception (standing user request): use free workers without asking when that saves main-session tokens, i.e. writing the brief and checking the result clearly cost less than doing the work. Use paid Orca workers only when the user asks.
- **Large research (exception):** filter with `grep` or a script first. Only if much material (long logs, many files) still needs reading for meaning and the answer is short, delegate the reading to one `Gemini Hydrogen (Medium)` subagent (standing user request). It reports conclusions with `file:line` evidence in 20 lines or fewer; check the key evidence in the source. Do small research directly.
- Before launching `opencode2` or `/orchestration`, or choosing paid worker models (`gemini-helium-*`, `gemini-4-neon-*`, `claude-sonnet-5-6`, `claude-opus-5-6`), read `%USERPROFILE%\.agents\docs\orchestration-routing.md` first; it points to the free-worker and paid-worker (`A2A-COMPACT`, COS-GUARD) files.
- For Antigravity-internal `/swarm` (without `opencode2`), load `~/.gemini/config/rules/swarm-routing.md`.
- **Hard boundaries when using workers:** Never send absolute secrets (`.env`, keys, auth/security core) to any subagent or free worker, and keep coordination and final merges in the main session. Enforce the Free-First allowlist (`litellm-free/*`), ZDR boundary, and `check-openrouter-quota.ps1` guard defined in `orchestration-routing.md`.

## Web Fetching Fallback
- If default web fetching fails (HTTP 403, Cloudflare/anti-bot block, empty JS-rendered content), immediately use the `ScraplingServer` MCP tools.
