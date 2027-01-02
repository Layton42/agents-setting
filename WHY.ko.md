# 왜 이렇게 세팅했는가 (설계 의도와 실측 근거)

언어: [English](./WHY.md) | **한국어**

이 문서는 `agents-setting`의 규칙·스크립트·프로토콜에 대한 설계 근거, 버린 대안, 실측 수치를 정리합니다.

## 1. 단일 출처와 최소 상시 프롬프트

`AGENTS.md`와 `CLAUDE.md` 양쪽에 라우팅 규칙을 복붙하면 불일치가 생기고 매 턴 토큰을 낭비합니다. 전체 규칙은 공용 참조 문서에 두고 진입 문서에는 짧은 포인터만 남겼습니다. `orchestration-routing.md`에는 모든 위임에 필요한 내용(위임 기준, 민감도 제한, 금지 사항, 쿼터)을 두고, 여기서 `orchestration-free-workers.md`나 `orchestration-paid-workers.md`(COS-GUARD, `A2A-COMPACT`)로 안내합니다. `A2A-COMPACT.md`는 프로토콜만 따로 정리한 참조 문서입니다.

라우팅 문서는 2027-01-02에 용도별로 나눴습니다. 전에는 어떤 위임이든 14,939자를 모두 읽었지만, 이제 무료 워커는 9,088자(-39%), 유료 워커는 11,156자(-25%)만 읽습니다. 문장을 더 압축하는 방법은 절감이 적고 금지 사항과 예외가 흐려질 위험이 있어 택하지 않았습니다. 이런 안전 규칙은 가장 먼저 읽는 문서에 남겨 두었습니다.

Antigravity 상시 로드(`always_on`) 규칙은 4개 파일 74줄에서 2개 파일 40줄(-45.9%)로 줄였습니다(`AGENTS.md` 12줄, `core-windows.md` 28줄). 상황별 규칙(`cos-guard-verify.md`, `free-worker-routing.md`, `visual-verification.md`)은 `trigger: model_decision`으로, 전문 스킬은 `skill-catalog/SKILL.md` 온디맨드 인덱스로 분리했습니다.

## 2. Direct by default와 위임 시 A2A-COMPACT

2026-12-28 Claude Code 250줄 문서 작업 실측에서 워커 위임은 총 20,711 출력 토큰, 메인 세션 직접 작성은 5,985 출력 토큰을 사용했습니다. 단일 작업은 메인 세션에서 직접 처리합니다.

병렬 작업, 격리 워크트리, 이기종 교차검증, 무료 워커 배치처럼 위임이 필요한 경우에만 `A2A-COMPACT`를 적용합니다. 코드·로그 복붙 대신 참조 포인터(`SPEC:`, `path:L1-L2`, `branch@sha`, `ART:`)와 5줄 이하 영어 ASCII 패킷(`ST|T|REF`, `CHG`, `TST|ERR`, `ART|NEXT`)을 사용하며, 실패 누락 0건(`fail_miss = 0`)과 사용자 응답 한국어 경계를 유지합니다.

## 3. 2026-12-29 미니 A/B 파일럿 실측

의도적 버그 1건(`ZeroDivisionError`, `calc.py:7`)을 포함한 읽기 전용 5건 결과입니다.

| 케이스 | 경로 | 형식 | 실측 출력 | `compact_ok` | `fail_miss` |
| --- | --- | --- | --- | --- | --- |
| `pilot_free_baseline` | `litellm-free/worker-open` | 한국어 산문 (`compact: false`) | 444 출력 토큰 / 777자 | 비활성 | 0 |
| `pilot_free_compact` | `litellm-free/worker-open` | `A2A-COMPACT` 4줄 (`compact: true`) | 184 출력 토큰 / 308자 (토큰 -58.6%, 문자 -60.4%) | true | 0 |
| `task_a5067b161db4` | `claude-sonnet-5-6` (`low`) | 한국어 산문 (`worker_done`) | 348자 (UTF-8 680바이트 이상) | 비활성 | 0 |
| `task_27c5a665b473` | `claude-sonnet-5-6` (`low`) | `A2A-COMPACT` 4줄 (`worker_done`) | 359바이트 영어 ASCII | true | 0 |
| `task_4fdad4c86bdb` | `gemini-helium-medium` | `A2A-COMPACT` 1줄 (`worker_done`) | 305바이트 영어 ASCII | true | 0 |

## 4. 배치 러너 모듈화와 타임아웃 관측성

`run-opencode-batch.py`는 로컬 LiteLLM 허용 모델 6종, DLP 시크릿 차단, OpenRouter 유료 과금 차단(`key_usage_usd > 0` 시 `exit 3`), `verify_cmd` 우선 검증을 코드로 강제합니다.

Stage 2에서 1,904줄 단일 파일을 450줄 이하 진입점과 `orca_batch/` 모듈(`dlp_guard.py`, `compact_wire.py`, `checkpoint.py`, `telemetry.py`, `worker_proc.py`)로 분리하고 3개 런타임 몽키패치를 제거했습니다. 이후 `contract.py`(계약 문법 검사), `preflight.py`(실행 전 점검), `proc_tree.py`(프로세스 트리 정리)를 추가했습니다. `wall`/`idle`/`provider` 타임아웃 중단 시 `timeout-incidents.jsonl`에 구조화 기록을 남기고 `report-timeouts.py` 또는 `--report-timeouts`로 원인 집계를 출력합니다.

## 5. AI 영구 삭제 권한 없는 임시파일 안전 격리

AI 셸의 모든 영구 삭제 금지(`rm`, `Remove-Item`, `git rm`, 코드 내 삭제)는 100% 유지합니다. 제어된 임시 출력은 `%USERPROFILE%\AppData\Local\Temp\agent-tmp\`로 모으고, AI는 `node "D:\Orca\orca-tools\safe-trash-temp.mjs" "<path>"` 단일 리터럴 호출로만 격리할 수 있습니다. 스크립트는 하드코딩된 `os.homedir()` 허용 루트만 인정하며 심볼릭 링크·NTFS 정션·`.git`·`.env`·`secrets`·루트 삭제·상한 초과(>100개, >50MB)를 차단하고 `D:\Orca\orca-tools\_trash\<YYYYMMDD>\`로 이동 후 감사 로그를 남깁니다. 7일 경과 파일 정리는 OS 작업 스케줄러(`purge-expired-temp.ps1`)가 수행합니다.
