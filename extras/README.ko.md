# Extras (외부 연동 및 선택형 확장 도구)

핵심 Orca 세팅(`../orca-setup/`)과 분리해 둔 선택형 외부 도구 모음입니다. 필요한 모듈만 골라 사용할 수 있습니다.

- `free-worker-batch/`
  - `run-opencode-batch.py`: 로컬 LiteLLM(`127.0.0.1:4000`) 기반 무료 OpenCode 2 배치 러너 (Allowlist, DLP, Quota Guard, `A2A-COMPACT` 자동 주입·파서, 다중 스텝 토큰 누적)
  - `check-openrouter-quota.ps1`: OpenRouter 무료 잔여량·유료 과금 차단 가드 (`$env:LITELLM_OPENROUTER_API_KEY` 사용)
- `routing/`
  - `orchestration-routing.md`: 무료/유료 모델 계층화, 쿼터 가드, `A2A-COMPACT` 통합 라우팅 기준
  - `free-worker-routing.md`: Antigravity 조건부 규칙 (`trigger: model_decision`)
- `cos-guard/`
  - `cos-open-worker.ps1`: `cos-mesh` 워크트리·티어 등록 래퍼
  - `cos-guard-verify.md`: 과거 커밋 비교 시 미등록 worktree 금지 규칙 (`trigger: model_decision`)
  - `cos.example.json`: `cos.json` 경로·티어·프로젝트 설정 템플릿
- `visual/`
  - `visual_diff.py`: UI·다이어그램 시각 비교 및 브랜드 색상 측정 도구
