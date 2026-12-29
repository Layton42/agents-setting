# Orca / Antigravity / Claude Public Setup Kit

누구나 Windows 11 환경에서 그대로 따라 적용할 수 있는 **Orca + Antigravity + Claude Code** 핵심 규칙·프롬프트 최적화·`A2A-COMPACT` 프로토콜 패키지입니다.

- 설계 의도와 실측 근거: [WHY.md](./WHY.md)
- 내부 에이전트 압축 프로토콜: [A2A-COMPACT.md](./A2A-COMPACT.md)
- 선택형 외부 연동 도구(`run-opencode-batch.py`, LiteLLM 라우팅, `cos-guard`, `visual_diff.py`)는 상위 폴더의 `../extras/`에 분리되어 있습니다.

## 구성 파일과 설치 경로

| 패키지 경로 | 대상 PC 설치 경로 | 로드 방식 | 역할 |
| --- | --- | --- | --- |
| `gemini/config/AGENTS.md` | `%USERPROFILE%\.gemini\config\AGENTS.md` | `always_on` | Antigravity 전역 진입 규칙 (12줄 경량화) |
| `gemini/config/rules/core-windows.md` | `%USERPROFILE%\.gemini\config\rules\core-windows.md` | `always_on` | Windows 11 안전 경계 및 작업 원칙 (28줄) |
| `gemini/config/rules/swarm-routing.md` | `%USERPROFILE%\.gemini\config\rules\swarm-routing.md` | `model_decision` | `/swarm` 모델 라우팅 및 보드 포맷 |
| `gemini/config/rules/visual-verification.md` | `%USERPROFILE%\.gemini\config\rules\visual-verification.md` | `model_decision` | UI·다이어그램 시각 검증 절차 |
| `claude/CLAUDE.md` | `%USERPROFILE%\.claude\CLAUDE.md` | `always_on` | Claude Code 전역 규칙 |
| `agents/skills/skill-catalog/SKILL.md` | `%USERPROFILE%\.agents\skills\skill-catalog\SKILL.md` | `on-demand` | 아카이브 전문 스킬 카탈로그 |
| `A2A-COMPACT.md` | `%USERPROFILE%\.agents\docs\A2A-COMPACT.md` | 참조 문서 | 내부 에이전트 통신 압축 프로토콜 |
| `scripts/apply-setup.ps1` | (저장소 내 실행) | 스크립트 | 자동 백업 후 위 경로에 일괄 적용 |

## 빠른 적용 방법 (Windows PowerShell)

1. **사전 확인 (`-DryRun`)**
   ```powershell
   pwsh -NoProfile -File ".\scripts\apply-setup.ps1" -DryRun
   ```
2. **실제 적용** (기존 파일은 `.bak-YYYYMMDD-HHmmss`로 자동 백업)
   ```powershell
   pwsh -NoProfile -File ".\scripts\apply-setup.ps1"
   ```
3. **적용 후 새 세션 시작:** `AGENTS.md`와 `rules/*.md` 변경 사항은 다음 새 세션부터 시스템 프롬프트에 반영됩니다.

## 개인정보 및 보안 확인
- API 키, 토큰, `.env`, 개인 사용자명, 개인 프로젝트 경로는 포함되어 있지 않습니다.
- 모든 사용자 홈 경로는 `%USERPROFILE%`를 사용합니다.
