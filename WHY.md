# 왜 이렇게 세팅했는가 (설계 의도와 실측 근거)

이 문서는 이 저장소에 담긴 Orca, Antigravity, Claude Code, OpenCode 2, `cos-mesh` 설정을 왜 현재 구조로 만들었는지, 어떤 대안을 버렸는지, 무엇을 실측해 확정했는지 정리합니다.

---

## 1. 단일 출처(Single Source of Truth)와 규칙 중복 제거

- **문제:** Antigravity(`AGENTS.md`)와 Claude Code(`CLAUDE.md`) 양쪽에 같은 라우팅·프로토콜 규칙을 복붙하면, 한쪽만 고쳤을 때 규칙이 어긋나고 워커를 쓰지 않는 일반 대화에서도 매 턴 시스템 프롬프트 토큰을 낭비합니다.
- **결정:** 오케스트레이션·무료 워커·유료 모델 티어·`A2A-COMPACT` 규칙 전체를 `agents/docs/orchestration-routing.md` 한 곳에만 두고, `AGENTS.md`, `CLAUDE.md`, `swarm-routing.md`에는 1줄 포인터만 남겼습니다.
- **버린 대안:** `GEMINI.md`와 `CLAUDE.md` 양쪽에 10줄짜리 `A2A-COMPACT` 블록을 복붙하는 방식은 기존 `cos-mesh` 검토(`ses-20261225-cos_mesh-9211`)의 중복 금지 원칙에 어긋나 기각했습니다.

---

## 2. 상시 로드(`always_on`) 최소화 + 조건부 로드(`model_decision`) 전환

- **배경:** Antigravity는 `~/.gemini/config/AGENTS.md`와 `trigger: always_on` 규칙을 세션 시작 시 로드해 매 턴 시스템 프롬프트에 유지합니다. 반면 `trigger: model_decision` 규칙은 평소 1줄 설명만 들어가고 해당 작업일 때만 본문이 로드됩니다.
- **적용 결과:**
  - `always_on` 규칙을 **4개 파일 74줄 → 2개 파일 40줄(-45.9%)**로 줄였습니다(`AGENTS.md` 12줄 + `core-windows.md` 28줄).
  - 안전 경계(`.env` 열람 금지, 파괴적 명령 승인, 실패 은폐 금지, 한국어 승인 보고)는 한 줄도 삭제하지 않고 `core-windows.md`에 유지했습니다.
  - 특정 상황에서만 필요한 3개 규칙(`cos-guard-verify.md`, `free-worker-routing.md`, `visual-verification.md`)은 `trigger: model_decision`으로 전환/분리했습니다.
  - `obsidian` 플러그인 7개 스킬(`obsidian-markdown`, `obsidian-bases`, `json-canvas`, `obsidian-cli`, `obsidian-headless`, `defuddle`, `knap`)도 일상 조회는 `cos` MCP가 처리하므로 자동 스캔 플러그인 폴더에서 빼서 `skill-catalog/SKILL.md` 온디맨드 인덱스로 옮겼습니다.

---

## 3. Direct by Default + 위임 시에만 `A2A-COMPACT` 적용

- **실측 근거 (2026-12-28):** Claude Code에서 약 250줄 문서 작업을 비교했을 때, 워커 위임은 총 **20,711 출력 토큰**, 메인 세션 직접 작성은 **5,985 출력 토큰**을 사용했습니다.
- **결정:** 토큰을 아끼려고 단일 작업을 억지로 워커에 넘기지 않습니다(`Direct by default`). 대신 병렬 작업, 이기종 교차검증, 격리 워크트리, 무료 워커 배치처럼 **원래 위임이 필요한 경우에만** 내부 통신 오버헤드를 줄이기 위해 `A2A-COMPACT`를 적용합니다.

---

## 4. `A2A-COMPACT` 와이어 프로토콜과 코드 강제 (`run-opencode-batch.py`)

상용 API 모델(Claude, Gemini)은 내부 히든 스테이트나 KV 캐시를 직접 주고받을 수 없으므로, 텍스트·파일·캐시 계층에서 같은 효과를 내는 4가지 원칙을 적용했습니다.

1. **Pass-by-Reference:** 코드·diff·전체 로그를 인박스 메시지에 복붙하지 않고 `SPEC:<spec.md 경로>`, `path:L1-L2`, `branch@sha`, `ART:<로그 경로>`만 전달합니다. `cos-mesh`의 확정 `spec.md`를 말로 재요약하면 의도가 빠지므로 경로 포인터를 직접 읽게 합니다.
2. **영어 전보체 ASCII 5줄 패킷 + 한국어 경계 분리:**
   - 내부 에이전트 트래픽(`task-create --spec`, `send`, `reply`, `worker_done`, `/swarm` 보드, `run-opencode-batch.py`)은 영어 ASCII(`ST|T|REF`, `CHG`, `TST|ERR`, `ART|NEXT`)로 고정합니다.
   - 사용자 최종 응답·질문·승인 창 요약(`toolSummary`)은 기존 `core-windows.md` 규칙대로 한국어를 유지합니다.
   - TOON 표 형식(`items[N]{col1,col2}:`)은 4행 이상 평탄한 균일 목록에만 선택 허용하고, 중첩 객체·툴 인자에는 금지해 파싱 오류를 막습니다.
3. **실패 누락 0건 (`fail_miss = 0`) 및 과압축 금지:**
   - 기존 RTK 파일럿 제약(`cos_mesh.rtk_pilot_fail_miss = 0`)과 동일하게, 토큰을 줄이려고 검증 명령·통과/실패 수·에러 근본 원인을 생략하지 못하게 했습니다(`cos_mesh.a2a_compact_fail_miss = 0`).
   - 임의의 숫자 암호화 코드는 모델의 추론 토큰과 오해 재시도를 늘리므로 금지했습니다.
4. **문서에만 기대지 않고 코드에 내장 (`run-opencode-batch.py`):**
   - 무료 워커(`opencode2`)에는 Claude 훅이 적용되지 않으므로, `run-opencode-batch.py`에 정적 `A2A_COMPACT_PREFIX` 자동 주입(프롬프트 캐시 친화적 최상단 배치), 순수 함수 `parse_a2a_compact()` 검증, 다중 스텝 `tokens` 누적 합산을 기본 활성(`--no-compact` / `"compact": false`로 해제)으로 내장했습니다.
   - `compact_ok`는 계측용으로 분리해 경미한 포맷 위반으로 정상 코드 수정이 폐기되지 않게 하고, 실제 테스트 실패는 `verify_cmd`가 `ST:OK`보다 우선해 차단하도록 설계했습니다.

---

## 5. 2026-12-29 미니 A/B 파일럿 실측 요약

의도적 버그 1건(`ZeroDivisionError`, `calc.py:7`)을 포함한 읽기 전용 진단 5건으로 검증했습니다.

| 케이스 | 모델 / 경로 | 형식 | 출력 크기 (실측) | `compact_ok` | `fail_miss` | 재시도/질문 |
| --- | --- | --- | --- | --- | --- | --- |
| `pilot_free_baseline` | `litellm-free/worker-open` | 한국어 산문 (`compact: false`) | 444 출력 토큰 / 777자 | 비활성 | 0 | 0 |
| `pilot_free_compact` | `litellm-free/worker-open` | `A2A-COMPACT` 4줄 (`compact: true`) | 184 출력 토큰 / 308자 (**출력 토큰 -58.6%, 문자 -60.4%**) | true | 0 | 0 |
| `task_a5067b161db4` | `claude-sonnet-5-6` (`effort=low`) | 한국어 산문 (`worker_done`) | 348자 (UTF-8 680바이트 이상) | 비활성 | 0 | 0 |
| `task_27c5a665b473` | `claude-sonnet-5-6` (`effort=low`) | `A2A-COMPACT` 4줄 (`worker_done`) | 359바이트 영어 ASCII | true | 0 | 0 |
| `task_4fdad4c86bdb` | `gemini-helium-medium` | `A2A-COMPACT` 1줄 (`worker_done`) | 305바이트 영어 ASCII | true | 0 | 0 |

이 실측 결과는 `cos-mesh` 세컨드 브레인 결정 노트 `decisions/2026-12-29-a2a-compact-프로토콜.md` (`cos_mesh.a2a_compact_fail_miss = 0`)로 승인 반영되었습니다.

---

## 6. 무료 워커 안전 경계 (`Free-First`, ZDR, DLP, Quota Guard)

- **Allowlist + 로컬 게이트웨이:** `run-opencode-batch.py`는 `127.0.0.1:4000` 로컬 LiteLLM 방화벽 뒤의 허용 모델 6종(`litellm-free/worker-*`)만 허용해 의도치 않은 유료 API 호출이나 `opencode/big-pickle` 폴백을 차단합니다.
- **민감도 분리:** 비민감 작업은 `worker-open*`, 민감/프라이빗 코드는 ZDR(`dc=deny`) 트랙(`worker-glm`/`worker-flint`), 절대 비밀값(`.env`, 키, 인증 코어)은 DLP 스캔으로 무료 워커 전송 자체를 차단하고 메인 세션에서만 처리합니다.
- **과금 차단:** 실행 전 `check-openrouter-quota.ps1 -Threshold 50`으로 `key_usage_usd > 0` (`exit 3`) 감지 시 전 트랙을 즉시 중단합니다.
