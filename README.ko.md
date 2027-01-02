# agents-setting

언어: [English](./README.md) | **한국어**

Windows 11에서 Orca, Antigravity(`agy`), Claude Code, OpenCode 2를 일관된 안전 경계와 최소 상시 프롬프트로 구성하기 위한 이식용 세팅 저장소입니다.

## 저장소 구성

| 저장소 경로 | 적용 대상 경로 | 로드 방식 | 역할 |
| --- | --- | --- | --- |
| `orca-setup/gemini/config/AGENTS.md` | `%USERPROFILE%\.gemini\config\AGENTS.md` | `always_on` | Antigravity 전역 진입 규칙 (12줄) |
| `orca-setup/gemini/config/rules/core-windows.md` | `%USERPROFILE%\.gemini\config\rules\core-windows.md` | `always_on` | Windows 11 안전 경계 및 작업 원칙 (28줄) |
| `orca-setup/gemini/config/rules/swarm-routing.md` | `%USERPROFILE%\.gemini\config\rules\swarm-routing.md` | `model_decision` | `/swarm` 모델 라우팅 및 통신 형식 |
| `orca-setup/gemini/config/rules/visual-verification.md` | `%USERPROFILE%\.gemini\config\rules\visual-verification.md` | `model_decision` | UI·다이어그램 시각 검증 규칙 |
| `orca-setup/claude/CLAUDE.md` | `%USERPROFILE%\.claude\CLAUDE.md` | `always_on` | Claude Code 전역 진입 규칙 |
| `orca-setup/agents/skills/skill-catalog/SKILL.md` | `%USERPROFILE%\.agents\skills\skill-catalog\SKILL.md` | `on-demand` | 보관된 전문 스킬 온디맨드 인덱스 |
| `orca-setup/A2A-COMPACT.md` | `%USERPROFILE%\.agents\docs\A2A-COMPACT.md` | reference | 내부 에이전트 통신 프로토콜 |
| `orca-setup/scripts/apply-setup.ps1` | 저장소에서 실행 | script | 기존 파일 자동 백업 후 `orca-setup/` 적용 |
| `scripts/export-from-local.ps1` | 저장소에서 실행 | script | 로컬 설정·도구 비식별 내보내기 및 PII/시크릿 자동 감사 |
| `extras/` | 필요 시 `D:\Orca\orca-tools\` 복사 | optional | 배치 러너, `pack-context.py`, 타임아웃 리포트, 라우팅, `cos-guard`, 임시파일 안전 격리, `visual_diff.py` |

설계 근거와 실측 수치는 [WHY.ko.md](./WHY.ko.md)([English](./WHY.md)), 선택형 도구는 [extras/README.md](./extras/README.md)에 정리되어 있습니다.

## 빠른 시작 (Windows PowerShell)

```powershell
# 1. 변경 대상 경로 미리보기 (-DryRun)
pwsh -NoProfile -File ".\orca-setup\scripts\apply-setup.ps1" -DryRun

# 2. 핵심 세팅 적용 (기존 파일은 *.bak-YYYYMMDD-HHmmss로 백업)
pwsh -NoProfile -File ".\orca-setup\scripts\apply-setup.ps1"

# 3. 로컬 라이브 설정/도구를 비식별 동기화하고 PII/시크릿 0건 검증
pwsh -NoProfile -File ".\scripts\export-from-local.ps1"
```

적용 후 새 세션을 시작해야 변경된 `AGENTS.md`와 `rules/*.md`가 반영됩니다.

## 보안 및 개인정보

- API 키, 토큰, `.env`, 개인 사용자명, 개인 프로젝트 경로를 포함하지 않습니다.
- 모든 사용자 홈 경로는 `%USERPROFILE%`로 치환하며 `scripts/export-from-local.ps1`이 0건 감사를 수행합니다.
