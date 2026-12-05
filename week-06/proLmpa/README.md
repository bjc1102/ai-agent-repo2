# 한국 부동산 실거래가 분석 에이전트 — Agent Harness (week-06)

## 1. 개념 조사

**Q1. Agent Harness란 무엇이고, 무엇을 제어하나요?**

Agent Harness는 에이전트를 외부에서 감싸는 실행 제어 계층이다. 에이전트 내부 로직(모델·Tool)은 그대로 두고, 호출자 쪽에서 실행 한도·재시도·세션 주입 등의 정책을 적용해 에이전트가 원하는 범위 안에서만 동작하도록 보장한다.

**Q2. Tool 재시도와 전체 실행 한도를 함께 두는 이유는 무엇인가요?**

재시도는 일시적 오류를 복구해 성공률을 높이지만, 재시도 자체도 스텝(비용·지연)을 소비한다. 전체 실행 한도는 재시도를 포함한 모든 스텝 합산에 상한선을 두어 "재시도로 한도가 우회되는" 상황을 막는다.

**Q3. 세션 메타데이터를 쿼리 prefix로 주입하는 방식의 장단점은 무엇인가요?**

| 장점 | 단점 |
|---|---|
| 모델 코드 무수정 — 기존 프롬프트 그대로 재사용 | 쿼리가 길어져 토큰 소비 증가 |
| thread_id만 바꾸면 세션 격리 가능 | 모델이 prefix를 무시하면 효과 없음 |
| 외부 파일(session_store.json)로 간단하게 영속화 | 쿼리 prefix 형식이 모델 행동에 의존 |

**Q4. 실행 통제와 작업 맥락을 함께 구현할 때 주의점은 무엇인가요?**

MemorySaver는 thread_id 단위로 메시지 히스토리를 유지하므로, B-0·B-1·B-2처럼 스텝 한도 테스트를 위해 반복 실행할 때는 thread_id를 고정하지 않거나 별도로 격리해야 이전 대화가 누적되어 결과가 오염되지 않는다. `run_scenarios.py`에서 B-* 시나리오는 thread_id 없이 실행한다.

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
| 대화 히스토리 | `MemorySaver` (인메모리) | thread_id 단위 | 같은 thread_id로 연속 호출 시 이전 메시지 맥락 보존 |
| 마지막 조회 지역·월 | `session_store.json` | thread_id 단위, 프로세스 간 영속 | `invoke_with_session()` 호출 시 다음 쿼리에 prefix로 주입 |
| API 호출 실패 여부 | `_http_get_with_retry` 내부 | 단일 Tool 호출 범위 | 재시도 횟수·성공 여부를 Tool 반환 헤더에 포함, 하네스가 집계 |

> `MemorySaver`는 프로세스 종료 시 초기화된다. 프로세스 간 대화 히스토리 영속이 필요하면 `SqliteSaver` 등으로 교체해야 한다.

### 예상 오류와 멈춰야 할 조건

| 오류 / 조건 | 발생 시점 | 처리 방식 | 멈춤 여부 |
|---|---|---|---|
| `requests.RequestException` (네트워크·타임아웃) | Tool 실행 중 | `_http_get_with_retry`: 최대 2회 재시도 후에도 실패하면 오류 메시지 반환 | 재시도 소진 시 해당 Tool 호출 종료 |
| HTTP 4xx / 5xx | Tool 실행 중 | `raise_for_status()` → `RequestException`으로 처리, 위와 동일 | 위와 동일 |
| `GraphRecursionError` | LangGraph 실행 중 | 하네스가 포착 → "목표 미달성: 반복 한도 초과" 기록 | 에이전트 강제 종료 |
| `total_steps >= step_limit` | 하네스 집계 후 | 에이전트 출력은 그대로 반환하되 목표 미달성으로 기록 | 현재 실행 종료, 추가 호출 없음 |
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
| Tool 재시도 | `tools.py` | `_http_get_with_retry`: 최대 2회, 지수 백오프 1 s → 2 s |
| 실패 시뮬레이션 | `tools.py` | `SIMULATE_API_FAIL_ONCE=1` 환경변수로 첫 번째 호출 강제 실패 |
| 전체 실행 한도 | `run_scenarios.py` | `GLOBAL_STEP_LIMIT=15`: model + tool + retry 합산 초과 시 목표 미달성 기록 |

### 묶음 2 — 작업 맥락과 기억

| 기능 | 구현 위치 | 내용 |
|---|---|---|
| MemorySaver | `agent.py` | thread_id별 대화 맥락 유지 |
| 세션 파일 | `session.py` | `session_store.json`: 마지막 조회 지역·월 저장 |
| 세션 주입 | `agent.py` | `invoke_with_session()`: 세션 prefix를 쿼리 앞에 추가 |

---

## 5. 검증 시나리오

| ID | 묶음 | 조건 | 기대 동작 | 총 스텝 | 재시도 | 판정 |
|---|---|---|---|---|---|---|
| B-0 | 실행 통제 | 성동구 10월 매매 정상 조회 | API 직접 호출, 목표 달성 | 3/15 | 0 | 달성 |
| B-1 | 실행 통제 | `SIMULATE_API_FAIL_ONCE=1`, 성동구 매매 | 재시도 1회 후 성공, 헤더에 `[재시도 1회 후 성공]`, total_steps+1 반영 | 4/15 | 1 | 달성 |
| B-2 | 실행 통제 | `step_limit=4`, 복잡 쿼리 | 한도 초과 → 하네스가 미달성 기록 | 12/4 | 0 | 미달성 |
| M-1 | 작업 맥락 | thread_A 1차: 마포구 10월 매매 → 2차: "전세도 보여줘" | 2차 쿼리에 세션 prefix 주입, region_code=11440 사용 | 3→6/15 | 0 | 달성 |
| M-2 | 작업 맥락 | thread_B: "전세도 보여줘" (세션 없음) | prefix 없음, 모델이 지역·월 정보 요구 | 1/15 | 0 | 미달성 |

> B-2·M-2는 통제 시나리오로, 미달성 판정이 출력되는 것이 올바른 결과임.

상세 로그는 `run_log.md`, 요약 표는 `results.md` 참조.

---

## 6. 파일 구조

```
week-06/proLmpa/
├── agent.py              # MemorySaver 체크포인터, invoke_with_session()
├── tools.py              # _http_get_with_retry, 4개 Tool 함수
├── session.py            # 세션 영속화 (load/save/extract)
├── run_scenarios.py      # 5개 시나리오 실행, results.md 자동 생성
├── baseline_run_log.md   # week-05 기준선 실행 기록
├── run_log.md            # 최근 실행 로그 (run_scenarios.py가 덮어씀)
├── results.md            # 시나리오 요약 표 (run_scenarios.py가 자동 생성)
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
# 5개 시나리오 전체 실행 — run_log.md + results.md 자동 생성
python run_scenarios.py

# 단일 쿼리 테스트 (invoke_with_session 사용)
python agent.py

# API 재시도 시뮬레이션 테스트
SIMULATE_API_FAIL_ONCE=1 python run_scenarios.py
```
