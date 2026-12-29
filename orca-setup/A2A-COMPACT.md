# A2A-COMPACT Wire Protocol (Internal Agent Traffic Only)

상용 API 모델(Claude, Gemini 등) 기반 Orca 오케스트레이션에서 에이전트 간 내부 통신 토큰을 줄이면서 실패 정보 누락(`fail_miss = 0`)을 막기 위한 경량 와이어 프로토콜입니다.

- **적용 범위:** 이미 위임이 필요한 작업의 내부 에이전트 트래픽(`task-create --spec`, `send`, `reply`, `worker_done`, `/swarm` 보드, 배치 워커 출력)에만 적용합니다. 단일 작업은 직접 처리(`Direct by default`)를 우선합니다.
- **언어 경계:** 내부 에이전트 패킷은 영어 전보체 ASCII로 고정하고, 최종 사용자 응답·질문·승인 창 요약(`toolSummary`)은 한국어를 유지합니다.
- **Pass-by-Reference:** 코드 본문·diff·전체 로그를 메시지에 복붙하지 않고 `SPEC:<spec.md>`, `path:L1-L2`, `branch@sha`, `ART:<로그 경로>`만 전달합니다.
- **Coordinator -> Worker (`<= 5 lines`):**
  ```text
  SPEC:<spec.md path or 1-line goal> | SCOPE:<owned paths> | BASE:<branch@sha>
  DELTA:<extra constraint or none> | VERIFY:<exact cmd>
  ```
- **Worker -> Coordinator (`<= 5 lines`; Orca `--files-modified`, `--report-path` 병행):**
  ```text
  ST:<OK|FAIL|BLOCKED|NEED_DECISION> | T:<task_id> | REF:<branch@sha or cwd>
  CHG:<path:L1-L2(brief delta); ... or none>
  TST:<exact cmd=pass/total or not-run(reason)> | ERR:<1-line root cause or none>
  ART:<log/diff/evidence path or none> | NEXT:<merge|retry|review|ask>
  ```
- **실패 보존 (`fail_miss = 0`):** 검증 명령, 통과/실패 수치, 에러 근본 원인은 절대 생략하지 않습니다.
- **TOON 제한:** 4행 이상 평탄한 균일 목록(`items[N]{col1,col2}:`)에만 선택 사용하고, 중첩 객체·툴 인자에는 금지합니다.
- **과압축 금지:** 임의의 숫자 암호화 코드를 만들지 않습니다.
