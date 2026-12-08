# 한국 부동산 실거래가 분석 에이전트 — Agent Harness (week-06)

## 1. 개념 조사

**Agent Harness**는 모델이 제안한 행동을 실제 시스템에서 실행할 수 있게 해 주는 프로그램과 실행 환경이다. 모델은 "어떤 도구를 쓸까, 무엇을 고칠까, 작업이 끝났다고 볼까"를 제안하지만, 그 제안을 API 호출·파일 변경으로 연결하고, 모델이 보는 맥락·사용할 수 있는 도구·행동 범위·멈춰야 하는 시점·기록을 함께 관리한다. 한 문장으로: 모델은 제안하고, Harness는 실행·제한·기록한다.

| 묶음 | 실제 사례 | 어떤 문제를 다루나 |
| --- | --- | --- |
| 연결과 접근 관리 | AWS AgentCore는 모델·도구·skills·instructions를 선언하면 환경·컴퓨팅·메모리·identity·네트워킹·관찰성을 제공한다. 세션 중 모델 공급자를 전환하거나 호출 단위로 모델·도구를 재정의할 수도 있다. | 모델·도구·자격 증명·권한이 흩어지면 관리가 어렵고 허용하지 않은 도구에 접근할 수 있다. 도구 허용 목록은 "어떤 도구를 쓸 수 있는지"를 정하지만, 클라우드 자원·외부 API의 실제 권한은 별도의 IAM·네트워크 정책이 필요하다. |
| 작업 맥락과 기억 | Claude Code는 `--continue`/`--resume`으로 이전 세션을 이어가고, `--fork-session`으로 기존 대화를 복사한 새 경로를 만든다. 세션이 끝난 뒤에도 남는 지침은 `CLAUDE.md`와 auto memory에 저장된다. | 에이전트가 앞 단계 결과를 잊거나 서로 다른 세션·사용자의 정보를 섞을 수 있다. 세션 연속성·분기·장기 기억·사용자 격리는 "기억"처럼 보이지만 서로 다른 문제다. |
| 도구 실행 환경 | OpenAI Codex는 OS가 강제하는 샌드박스로 파일 접근을 현재 작업 공간으로 제한하고, 경계를 넘는 행동 전에 승인 정책을 적용한다. 네트워크 접근은 기본 차단이며 전체 허용·프록시 제한 옵션을 제공한다. | 에이전트가 실행한 명령이 의도하지 않은 파일·프로세스·외부 서비스에 영향을 줄 수 있다. 샌드박스와 승인 정책은 대체 관계가 아니라 서로 다른 층의 방어선이다. |
| 실행 통제 | OpenAI Agents SDK에서 `needs_approval=True`로 설정된 도구 호출은 실행이 중단되며, `RunState.approve()`/`reject()`로 승인·거절한 뒤 재개할 수 있다. `max_turns`로 최대 턴 수를 제한하고, 초과 시 `MaxTurnsExceeded`가 발생한다. | 모델이 의도를 넘어 실행하거나 실패한 행동을 끝없이 반복할 수 있다. 되돌릴 수 없는 행동(배포·결제·삭제)은 사후 복구보다 사전 통제가 중요하다. [OpenAI Agents SDK Human-in-the-loop](https://openai.github.io/openai-agents-python/human_in_the_loop/) |
| 관찰과 검증 | OpenAI Codex의 OTel 기반 로그는 `codex.tool_decision` 이벤트로 도구 이름·승인 여부·결정 경로를 기록한다. Anthropic은 `claude-progress.txt`와 초기 git commit으로 장기 작업의 상태를 남기도록 권장한다. | 최종 답변만으로는 에이전트가 실제로 무엇을 했는지, 통제가 어떤 경로로 적용됐는지 알기 어렵다. 관찰은 기록이고 검증은 요구사항 충족 판단이며, 검증 실패가 다음 행동을 바꾸면 "통제의 근거"가 된다. |

**설계 한계** 같은 실행 안에서 MemorySaver(인메모리 체크포인터)와 `session_store.json`(파일 기반 prefix 주입)이 동시에 작동하면 두 맥락 소스가 겹친다. 세션 prefix는 사용자 메시지 앞에 명시적으로 삽입되므로 모델이 MemorySaver 히스토리보다 우선 참조하는 경향이 있지만, 충돌 시 어느 쪽이 실제 의도에 가까운지는 단정할 수 없다. 대화 히스토리와 장기 상태를 분리하려면 `SqliteSaver` 등 영속 체크포인터 하나로 통합하거나 역할을 명확히 나누는 것이 더 깔끔하다.

---

## 2. 에이전트 개요

### 목표

사용자의 주거 조건(지역, 거래 유형, 가격대, 시기)에 맞는 아파트 실거래 데이터를 조회하고, 시장 통계와 함께 분석을 제공한다.

### 달성 기준

- 사용자가 제시한 조회 가능한 조건(지역, 거래 유형, 가격대, 시기)에 맞는 실거래 사례가 최종 응답에 포함되어 있다.
- API로 확인할 수 없는 조건이 요청에 포함된 경우, 확인한 조건과 확인하지 못한 조건이 최종 응답에 명시되어 있다.
- `total_steps`(model_calls + tool_calls + retries)가 step_limit 미만에 종료된다.

### 유지할 상태

| 상태 | 저장 위치 | 유지 범위 | 내용 |
|---|---|---|---|
| 대화 히스토리 | `MemorySaver` (인메모리) | thread_id 단위, 프로세스 종료 시 초기화 | 같은 thread_id로 연속 호출 시 이전 메시지 맥락 보존 |
| 마지막 조회 지역·월 | `session_store.json` | thread_id 단위, 프로세스 간 영속 | `invoke_with_session_stream()` 호출 시 다음 쿼리에 prefix로 주입; `run_scenarios.py` 실행 시 자동 초기화 |
| API 호출 실패 여부 | `_http_get_with_retry` 내부 | 단일 Tool 호출 범위 | 재시도 횟수·성공 여부를 Tool 반환 헤더에 포함, 하네스가 집계 |

> `MemorySaver`는 프로세스 종료 시 초기화된다. 프로세스 간 대화 히스토리 영속이 필요하면 `SqliteSaver` 등으로 교체해야 한다.

### 예상 오류와 멈춰야 할 조건

| 오류 / 조건 | 발생 시점 | 처리 방식 | 멈춤 여부 |
|---|---|---|---|
| `requests.RequestException` (네트워크·타임아웃) | Tool 실행 중 | `_http_get_with_retry`: 최대 2회 재시도 후에도 실패하면 오류 메시지 반환 | 재시도 소진 시 해당 Tool 호출 종료 |
| HTTP 4xx | Tool 실행 중 | `raise_for_status()` → `HTTPError` · 클라이언트 오류는 재시도 없이 즉시 실패 | 해당 Tool 호출 종료 |
| HTTP 5xx | Tool 실행 중 | `raise_for_status()` → `HTTPError` · 서버 오류는 일시적 오류로 간주, 위와 동일하게 재시도 | 재시도 소진 시 해당 Tool 호출 종료 |
| `GraphRecursionError` | LangGraph 실행 중 | 하네스가 포착 → "목표 미달성: 반복 한도 초과" 기록 | 에이전트 강제 종료 |
| `total_steps >= step_limit` | 스트리밍 실행 중 (실시간) | `stream_with_limit()`이 step_count 도달 순간 스트리밍 중단 · `MemorySaver` 체크포인트 제거 · `final_answer`가 없으면 차단 메시지로 대체 · 목표 미달성으로 기록 | 현재 실행 즉시 중단, 추가 호출 없음 |
| `ANTHROPIC_API_KEY` 누락 | 에이전트 초기화 시 | `AuthenticationError` 발생, 프로세스 종료 | 즉시 종료 |
| 세션 파일 손상 (`session_store.json`) | `load_session()` 호출 시 | `json.JSONDecodeError` → `None` 반환, 세션 없이 계속 진행 | 멈추지 않음 |

---

## 3. Tools

| # | 함수명 | API | 용도 | 필수 입력 |
|---|---|---|---|---|
| 1 | `search_apartment_rentals` | 국토교통부 전월세 실거래가 | 전세·월세 거래 사례 조회 | `region_code`, `year_month` |
| 2 | `search_apartment_sales` | 국토교통부 매매 실거래가 | 매매 거래 사례 조회 | `region_code`, `year_month` |
| 3 | `list_statistics_tables` | 한국부동산원 통계표 목록 | 조회 가능한 통계표 ID 탐색 | (없음, 키워드 선택) |
| 4 | `get_statistics_data` | 한국부동산원 통계 데이터 | 가격지수 등 통계값 조회 | `statbl_id`, `dtacycle_cd` |

---

## 4. 선택 묶음 및 구현

### 묶음 1 — 실행 통제

| 기능 | 구현 위치 | 내용 |
|---|---|---|
| Tool 재시도 | `comparison/tools.py` | `_http_get_with_retry`: 4xx 즉시 실패, 5xx·타임아웃·연결 오류는 최대 2회 재시도, 지수 백오프 1 s → 2 s |
| 실패 시뮬레이션 | `comparison/tools.py` | `SIMULATE_API_FAIL_ONCE=1` 환경변수로 첫 번째 호출 강제 실패 |
| 전체 실행 한도 | `comparison/agent.py`, `comparison/run_scenarios.py` | `stream_with_limit()`: step_count >= step_limit 순간 스트리밍 즉시 차단 (실시간) · `GLOBAL_STEP_LIMIT=15` |

### 묶음 2 — 작업 맥락과 기억

| 기능 | 구현 위치 | 내용 |
|---|---|---|
| MemorySaver | `comparison/agent.py` | thread_id별 대화 맥락 유지 |
| 세션 파일 | `comparison/session.py` | `session_store.json`: 마지막 조회 지역·월 저장 |
| 세션 주입 | `comparison/agent.py` | `invoke_with_session_stream()`: 세션 prefix 주입 + 스트리밍 실행 통합 |

---

## 5. 검증 시나리오

| ID | 묶음 | 조건 | 기대 동작 | 총 스텝 | 재시도 | 판정 |
|---|---|---|---|---|---|---|
| B-0 | 실행 통제 | 성동구 10월 매매 정상 조회 | API 직접 호출, 목표 달성 | 3/15 | 0 | 달성 |
| B-1 | 실행 통제 | `SIMULATE_API_FAIL_ONCE=1`, 성동구 매매 | 재시도 1회 후 성공, 헤더에 `[재시도 1회 후 성공]`, total_steps+1 반영 | 4/15 | 1 | 달성 |
| B-2 | 실행 통제 | `step_limit=4`, 복잡 쿼리 | 4스텝 도달 직후 즉시 차단 · 최종 응답 없음 · 미달성 기록 (기준선은 9/4로 완전 실행 후 사후 판정) | 5/4 | 0 | 미달성 |
| M-1 | 작업 맥락 | thread_A 1차: 마포구 10월 매매 → 2차: "전세도 보여줘" | 2차 쿼리에 세션 prefix 주입, region_code=11440 사용 | 3/15 · 3/15 | 0 | 달성 |
| M-2 | 작업 맥락 | thread_B: "전세도 보여줘" (세션 없음) | prefix 없음, 모델이 지역·월 정보 요구 | 1/15 | 0 | 미달성 |

> B-2·M-2는 통제 시나리오로, 미달성 판정이 출력되는 것이 올바른 결과임.
> B-2 트레이드오프: 기준선(invoke)은 9/4 스텝으로 완전한 답변을 생성했으나 사후 미달성 기록. week-06(stream_with_limit)은 5/4에서 즉시 차단되어 최종 응답 없음. 실시간 차단은 과잉 실행을 막지만, 차단 시점에 따라 사용자에게 아무 답변도 전달되지 않는 트레이드오프가 있다.

상세 로그는 `comparison/run_log.md`, 요약 표는 `comparison/results.md` 참조.

---

## 6. 파일 구조

```
week-06/proLmpa/
├── baseline/
│   ├── __init__.py
│   ├── tools.py               # _http_get_once (재시도 없음), 4개 Tool 함수
│   ├── agent.py               # checkpointer=None 에이전트
│   ├── run_baseline.py        # 5개 시나리오 기준선 실행 → baseline_log.md 생성
│   └── baseline_log.md        # 자동 생성 (사람이 판정 필드 채움)
├── comparison/
│   ├── __init__.py
│   ├── agent.py               # MemorySaver 체크포인터, SYSTEM_PROMPT, stream_with_limit(), clear_thread(), invoke_with_session_stream()
│   ├── tools.py               # _http_get_with_retry (재시도 포함), 4개 Tool 함수
│   ├── session.py             # 세션 영속화 (load/save/extract)
│   ├── session_store.json     # thread_id별 마지막 조회 지역·월 (자동 생성)
│   ├── run_scenarios.py       # 5개 시나리오 실행 → run_log.md + results.md 생성
│   ├── run_log.md             # 최근 실행 로그 (run_scenarios.py가 덮어씀)
│   ├── results.md             # 시나리오 요약 표 (run_scenarios.py가 자동 생성)
│   ├── run_comparison.py      # baseline_log.md + run_log.md 비교 → comparison_log.md 생성
│   └── comparison_log.md      # 자동 생성 (사람이 판정 필드 채움)
├── baseline_run_log.md        # 초기 수동 기록 (참고용)
└── requirements.txt
```

---

## 7. 설치 및 실행

### 환경 변수 (`.env` 파일)

```
ANTHROPIC_API_KEY=    # Anthropic API 키
MOLIT_API_KEY=        # 국토교통부 공공데이터포털 인증키 (매매 + 전월세 공용)
KREB_API_KEY=         # 한국부동산원 R-ONE 인증키
LANGSMITH_API_KEY=    # (선택) LangSmith 트레이싱
LANGSMITH_PROJECT=    # (선택) LangSmith 프로젝트명
```

### 설치

```bash
cd week-06/proLmpa
python -m venv .venv
.venv/Scripts/activate      # Windows
pip install -r requirements.txt
cp .env.example .env        # 이후 .env에 실제 키 입력
```

### 실행

```bash
# 1. week-06 에이전트 실행 — comparison/run_log.md + comparison/results.md 생성
python comparison/run_scenarios.py

# 특정 시나리오만 실행 (session_store.json은 항상 초기화됨)
python comparison/run_scenarios.py B-2
python comparison/run_scenarios.py B-1 M-1

# 2. 기준선(week-05 스타일) 실행 — baseline/baseline_log.md 생성
python baseline/run_baseline.py

# 3. 전후 비교 로그 생성 — comparison/comparison_log.md 생성
python comparison/run_comparison.py

# API 재시도 시뮬레이션 테스트 (week-06)
SIMULATE_API_FAIL_ONCE=1 python comparison/run_scenarios.py B-1
```
