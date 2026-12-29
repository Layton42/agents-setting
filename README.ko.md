# agents-setting

> Language: [English](./README.md) | **한국어**

Windows 11 환경에서 **Orca + Antigravity + Claude Code + OpenCode 2**를 일관된 규칙, 프롬프트 토큰 최적화, `A2A-COMPACT` 내부 통신 프로토콜로 구성하기 위한 이식용 세팅 패키지입니다.

## 폴더 구조

- **[orca-setup/](./orca-setup/README.ko.md)** — 누구나 바로 따라 적용할 수 있는 핵심 Orca/Antigravity/Claude 세팅
  - `gemini/config/` (`AGENTS.md`, `rules/core-windows.md`, `rules/swarm-routing.md`, `rules/visual-verification.md`)
  - `claude/CLAUDE.md`
  - `agents/skills/skill-catalog/SKILL.md`
  - `A2A-COMPACT.md`, `WHY.md`, `scripts/apply-setup.ps1`
- **[extras/](./extras/README.ko.md)** — 선택형 외부 연동·확장 도구
  - `free-worker-batch/`: `run-opencode-batch.py`, `check-openrouter-quota.ps1`
  - `routing/`: `orchestration-routing.md`, `free-worker-routing.md`
  - `cos-guard/`: `cos-open-worker.ps1`, `cos-guard-verify.md`, `cos.example.json`
  - `visual/`: `visual_diff.py`
- **[WHY.ko.md](./WHY.ko.md)** ([English](./WHY.md)) — 설계 의도, 버린 대안, 2026-12-28/29 실측 근거

## 빠른 시작

```powershell
# 1. 핵심 세팅 사전 확인 (-DryRun)
pwsh -NoProfile -File ".\orca-setup\scripts\apply-setup.ps1" -DryRun

# 2. 핵심 세팅 적용 (기존 파일 자동 백업)
pwsh -NoProfile -File ".\orca-setup\scripts\apply-setup.ps1"
```

외부 확장 도구(`extras/`)는 필요한 폴더만 골라 `D:\orca-tools\` 또는 원하는 도구 폴더로 복사해 사용하면 됩니다.

## 보안 및 개인정보
- API 키, 토큰, `.env`, 개인 사용자명, 개인 프로젝트 경로는 포함되어 있지 않습니다.
- 모든 사용자 홈 경로는 `%USERPROFILE%`를 사용합니다.
