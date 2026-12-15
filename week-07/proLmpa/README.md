# Week-07 LLM Observability & 비용 최적화

## 1. Observability와 비용 구조 조사

Observability는 요청 하나의 실행 흐름과 내부 흐름을 연결해 기록하고, 그 근거로 시스템 안에서 무슨 일이 일어났는지 파악하는 능력이다. 비용 최적화는 실제 비용을 줄이면서도 같은 작업을 달성하고 목적에 맞는 품질과 속도를 유지하는 작업이다.

### Trace · Span · Session

| 단위 | 의미 | 핵심 |
|------|------|------|
| **Span (Run)** | "무엇을 했나" — 작업 하나의 단위. 입력·출력·시작·종료 시간을 기록하며, retriever·tool 호출·LLM 단계 같은 개별 동작을 추적한다. | 가장 작은 계측 단위 |
| **Trace** | "요청 한 번 안에서 그 일들이 어떻게 이어졌나" — 요청 하나의 처음부터 끝까지. Span들이 `trace_id`와 `parent_run_id`로 트리를 이룬다. | 단일 요청의 전체 흐름 |
| **Session (Thread)** | "여러 요청에 걸쳐 무엇이 진행됐나" — 여러 Trace를 하나의 대화나 작업으로 묶은 단위. 필터링·토큰 집계가 thread 전체에서 유효하려면 `session_id` / `thread_id` / `conversation_id` 중 하나를 모든 run에 넣어야 한다. | 멀티턴 대화 전체 |

### 관측 기록(사실) vs. 평가(판정)

**관측**은 사실을 기록하는 일이다. 어떤 도구를 어떤 요소가 호출했는지, 결과값·지연·토큰·에러가 얼마였는지 남긴다.

**평가**는 기준을 놓고 판정하는 일이다. 평가 프롬프트마다 검증 가능한 답을 짝지어 두고, 기준 달성 여부를 판정한다.

> 평가는 실패했다는 사실을 알려주고, 관측(trace)은 실패가 어디서 발생했는지 알려준다.

두 경우가 엇갈릴 수 있다:
- **관측 정상 / 평가 실패** — 모든 span이 에러 없이 끝났는데 엉뚱한 계정을 비활성화한 경우
- **관측 이상 / 평가 성공** — 도구 호출 에러가 세 번 난 뒤 복구해서 목표 상태에 도달한 경우

"작업당 비용"을 계산하려면 평가가 정한 성공 건수가 분모로 필요하므로, 관측과 평가 둘 다 필요하다.

### 관측 도구 비교 및 선택

LLM 관측 도구의 공통 데이터 구조: **span → trace → session**.

| 항목 | Langfuse | LangSmith | Arize Phoenix |
|------|----------|-----------|---------------|
| 용어 | Observation / Trace / Session | Run / Trace / Thread | Span / Trace / Session |
| 셀프 호스팅 | 무료 | Enterprise 계약 필요 | 무료 |
| 계측 표준 | 전용 SDK + OpenTelemetry 동시 전송 가능 | 자체 SDK (`@traceable` 권장) | OpenInference (OTel 확장) |
| 세션 연결 | `session_id` 추가 | 모든 run에 `session_id` / `thread_id` 중 하나 | `using_session` 컨텍스트 매니저 |
| 비용 계산 | 사용량을 직접 제출해야 계산 | 주요 provider 자동 기록 | 토큰 × 단가 자동 합산 |
| 평가 | LLM-as-judge, 어노테이션 큐 (MIT, 셀프 호스팅 무료) | 온라인 평가, 규칙 기반 자동 평가기 | 데이터셋 평가기, 플레이그라운드 실험 |

**선택: Arize Phoenix**
로컬 서버에서 외부 데이터 전송 없이 운영 가능하고, LangChain/LangGraph 자동 계측(`LangChainInstrumentor`)을 지원한다. 셀프 호스팅 규모를 가장 작게 가져가고 싶은 실험 환경에 적합하다.

| 계측 항목 | 수집 방식 |
|-----------|-----------|
| LLM 호출 (입출력 토큰, 모델명, 지연시간) | `LangChainInstrumentor` 자동 |
| Tool 호출 (이름, 인자, 결과) | `LangChainInstrumentor` 자동 |
| 세션 주입 / 시나리오 실행 / 스트림 종료 / 세션 저장 | `agent.py` 커스텀 Span 직접 계측 |

### 비용 기법별 효과 조건과 한계

#### Prompt Caching
- **조건**: 같은 prefix가 TTL 안에 반복될 때. 캐시 읽기 비용은 표준 입력의 10%이므로, 5분 캐시는 1회 읽기만으로도 이득.
- **길이 하한**: 최신 모델 512 토큰, 구형 모델 1,024 토큰 미만은 에러 없이 캐시 없이 처리됨.
- **한계**: prefix 순서(`tools → system → messages`)에서 앞 단계가 바뀌면 이후 단계가 전부 무효화됨. 병렬 요청은 서로의 캐시를 쓰지 못함. 출력 비용은 절감 없음.

#### 결과 캐시
- **조건**: 질의가 동일하거나 의미상 비슷하고, 여러 사용자에게 똑같이 맞는 답일 때. 캐시 키에 사용자 ID·모델 버전·프롬프트 버전을 포함해야 함.
- **한계**: 사용자별 응답을 전체 캐시로 쓰면 데이터 유출·프라이버시 침해 위험. 부작용이 있는 Agent 작업(계정 비활성화 등)은 캐시 대상이 아님. 의미 유사도 캐시의 오적중은 틀린 답과 재작업 비용으로 이어짐.

#### 입력·Tool 결과 축소
- **조건**: 페이지네이션·필터링·잘라내기를 tool에 기본값으로 적용. 큰 데이터는 프롬프트에 붙이지 않고 파일로 넘김.
- **한계**: 응답 축소 시 다음 호출에 필요한 ID가 빠져 재조회 호출이 늘 수 있음. context editing은 캐시 prefix를 무효화하므로, 짧은 실행에서는 비용이 오히려 증가함.

#### 모델 교체·라우팅
- **조건**: 토큰 단가가 아니라 **완료 작업 1건당 비용**으로 비교. 꼬리 구간(소수의 고비용 케이스)까지 합산해야 함.
- **한계**: Haiku 서브에이전트는 비용을 32% 줄였지만 코딩 통과율이 약 4점 하락. advisor 패턴은 executor가 자주 자문할 때만 이득.

#### 토큰은 줄었는데 실제 작업 비용은 줄지 않는 경우

| 원인 | 설명 |
|------|------|
| 캐시 생성 비용 | tool 결과를 줄여 prefix가 바뀌면 캐시 쓰기 비용이 발생. 토큰 40% 감소 → 비용 7.5배 증가 사례 존재 |
| 실패와 재시도 | 성공 1건당 비용 = 시도당 비용 ÷ 성공률. 시도당 $0.04, 성공률 30%인 모델의 성공당 비용($0.133)이 시도당 $0.10, 성공률 90%인 모델($0.111)보다 비쌈 |
| 출력 토큰 | 출력 토큰은 입력의 5배 가격이고, 이후 모든 턴에 입력으로 다시 누적됨 |
| 측정 기준 | Anthropic 권고: 캐시 안 된 입력·캐시 쓰기·캐시 읽기·출력 5가지로 계산 후 "성공 1건당 비용"으로 비교 |

---

## 2. 관측 연결과 비용 최적화

### Agent 개요

한국 부동산 실거래가 조회 에이전트. 국토교통부 실거래가 공개시스템 API를 직접 호출해 아파트 매매·전세 거래 사례를 반환하고, 멀티스텝 대화에서 이전 지역·월 맥락을 세션으로 유지한다.

week-06 Agent(Harness 포함)를 기반으로 관측 연결과 비용 최적화를 추가했다.

### Agent 목적 및 목표 달성 기준

| 항목 | 내용 |
|------|------|
| 목적 | 사용자 쿼리에서 지역·월을 파악해 실거래 API를 호출하고, 매매·전세 거래 사례를 표 형식으로 제공 |
| 목표 달성 기준 | `step_limit` 미도달 + 요청한 지역·거래유형의 실거래 데이터 조회 성공 (사람 판정) |
| 품질 측정 | 아파트명·전용면적·거래금액·계약일·층수·준공년도 포함 여부 |
| 비용 측정 | 입력·출력 토큰 수, 추정 USD (단가 기준 명시, 추정치로 구분) |
| 속도 측정 | 전체 실행 시간(s) |
| 허용 범위 | 기준선 대비 품질·목표 달성 유지 + 비용 감소. 목표 미달성(step_limit 도달) 또는 출력 손상 시 절감 불인정 |

### 관측 도구: Arize Phoenix

**선택 이유**: 로컬 서버로 외부 데이터 전송 없이 운영 가능. LangChain/LangGraph 자동 계측 지원.

**계측 범위**

| 항목 | 수집 방식 |
|------|-----------|
| LLM 호출 (입출력 토큰, 모델명, 지연시간) | `LangChainInstrumentor` 자동 수집 |
| Tool 호출 (이름, 인자, 결과) | `LangChainInstrumentor` 자동 수집 |
| 세션 주입 (`session_injection` Span) | `agent.py` 커스텀 Span |
| 시나리오 실행 단위 (`run_scenario` Span) | `agent.py` 커스텀 Span (`openinference.span.kind`, `input.value`, `output.value`, `llm.model_name`, `user.id`, span status 포함) |
| 스트림 종료 판정 (`stream_with_limit`) | `agent.py` 커스텀 Span |
| 세션 저장 (`session_save`) | `agent.py` 커스텀 Span |

**연결 코드 위치**: `tracing.py` — `setup_tracing(project_name)` 호출 시 Phoenix OTLP 엔드포인트(`http://localhost:6006/v1/traces`)에 `LangChainInstrumentor`를 등록하고 `(tracer, tracer_provider)` 튜플을 반환한다.

> **주의**: `TRIM_TOOL_HISTORY=1` 사용 시 `create_react_agent`(LangGraph)가 그래프를 컴파일하므로, `setup_tracing()`을 반드시 `from agent import ...` 보다 먼저 호출해야 LLM 노드에 hook이 걸린다. `run_optimized2.py`에서 이 순서를 적용했다.

### 적용한 비용 최적화 기법

총 4가지 기법을 `run_optimized2.py`에서 활성화한다. 각 기법은 환경변수로 개별 제어 가능하다.

#### 기법 1 — 시스템 프롬프트 압축 (무조건 적용)

- **코드 위치**: `agent.py` `SYSTEM_PROMPT` 상수
- **내용**: 25개 항목 지역코드 테이블(약 400 토큰) 제거
- **근거**: Tool docstring에 `region_code` 사용 예시가 이미 포함되어 있어 품질 영향 없음

#### 기법 2 — Tool 출력 필드 축소 (`TRIM_FIELDS=1`)

- **코드 위치**: `tools.py` `_TRIM_FIELDS` 플래그
- **내용**: 매매 조회 결과에서 `거래유형`·`매도→매수 당사자` 필드 제거, 전세 조회 결과에서 `거래유형` 제거
- **근거**: 거래 당사자 정보는 모델의 가격 분석에 사용되지 않음

#### 기법 3 — Tool 정의 캐싱 (`USE_TOOL_CACHE=1`)

- **코드 위치**: `agent.py` `_USE_TOOL_CACHE` 플래그 → `_ToolCachingChatAnthropic.bind_tools()` 오버라이드 — Anthropic API 포맷으로 변환된 tool 목록의 마지막 항목에 `cache_control: {"type": "ephemeral"}` 삽입
- **내용**: `ChatAnthropic`을 서브클래싱해 `create_react_agent` 내부에서 호출되는 `bind_tools()`를 가로챈다. Tool 정의 블록은 압축과 무관하게 고정 크기를 유지하므로 기법 1과 충돌 없음. 시스템 프롬프트는 일반 문자열로 직접 전달 (`SystemMessage` cache_control 블록 불필요)
- **모델 변경**: `claude-haiku-4-5`의 캐싱 최소 임계값은 4,096 토큰이나 tool 정의 합계가 약 3,772 토큰으로 미달 → `claude-haiku-5-5`(최소 512 토큰)로 교체
- **실제 효과**: B-0 1번째 호출 `캐시쓰기=1887`, 2번째 호출 `캐시읽기=1887`. 이후 B-1·M-1 모든 LLM 호출(10회)에서 `캐시읽기=1887`씩 적중, 추가 캐시 쓰기 비용 없음
- **단가**: claude-haiku-5-5 캐시쓰기(5분) $0.125/MTok, 캐시읽기 $0.01/MTok (출처: https://www.anthropic.com/pricing, 100K 토큰 이하)

#### 기법 4 — ToolMessage 히스토리 트리밍 (`TRIM_TOOL_HISTORY=1`)

- **코드 위치**: `agent.py` `_trim_tool_history_hook` → `create_react_agent(pre_model_hook=...)`
- **내용**: 멀티스텝 대화에서 이전 턴의 ToolMessage(대형 API 응답)와 그 ToolMessage를 요청한 AIMessage를 LLM 입력에서 제거. `MemorySaver` 상태(전체 이력)는 그대로 유지하고 LLM에 보내는 `llm_input_messages`만 축소
- **안전 조건**: 현재 턴 이후의 ToolMessage는 절대 제거하지 않음. step1 최종 AIMessage(분석 요약)는 보존되어 맥락 유지

---

## 3. 검증

### 테스트 시나리오

| ID | 분류 | 설명 |
|----|------|------|
| B-0 | 실행 통제 | 마포구 2024년 10월 매매 정상 조회 (API 직접 호출) |
| B-1 | 실행 통제 | `SIMULATE_API_FAIL_ONCE=1` — 첫 번째 HTTP 호출 강제 실패 → `_http_get_with_retry` 재시도 1회 후 성공 |
| M-1 | 작업 맥락 | step1: 마포구 매매 조회 + 세션 저장 → step2: "전세도 보여줘" (세션 주입으로 지역·월 자동 적용) |

### 환경 설정 (3-way 비교)

| 구분 | 모델 | MAX_TOOL_ROWS | 추가 기법 |
|------|------|--------------|-----------|
| 기준선 | claude-sonnet-4-6 | 100 | 없음 |
| 최적화1 | claude-haiku-4-5 | 20 | 없음 |
| 최적화2 | claude-haiku-5-5 | 20 | 기법 1~4 모두 적용 |

단가 (공식 단가, 출처: https://www.anthropic.com/pricing, 100K 토큰 이하):
- Sonnet 4.6: 입력 $3.0/MTok, 출력 $15.0/MTok
- Haiku 4.5 (최적화1): 입력 $1.0/MTok, 출력 $5.0/MTok
- Haiku 5.5 (최적화2): 입력 $0.10/MTok, 출력 $0.50/MTok, 캐시쓰기(5분) $0.125/MTok, 캐시읽기 $0.01/MTok

### 목표 달성 여부 (2026-12-15 실행)

| 시나리오 | 기준선 | 최적화1 | 최적화2 |
|---------|--------|--------|--------|
| B-0 | Y | **N** | Y |
| B-1 | Y | **N** | Y |
| M-1 | Y | Y | Y |

**최적화1 품질 문제 — 거래금액 단위 오독**: Haiku-4-5가 API 응답의 금액 단위(만원)를 비결정적으로 잘못 해석하는 현상이 2회 실행 모두에서 확인됨.

| 시나리오 | 오류 내용 |
|---------|---------|
| B-0 | "1억 6,870만원"으로 표기 → 실제 168,700만원 (1/10 오류) |
| B-1 | 건영월드컵 80,000만원→"80만원", 마포래미안 168,700만원→"168.7만원", 해모로 153,000만원→"153만원" 등 (×1/1,000 오류) |
| M-1 | 168,700만원·153,000만원 등 금액 단위 정확 (동일 모델, 시나리오마다 상이) |

이전 실행(2026-12-13)에서는 B-0 정상·B-1 오류였으나 이번 실행(2026-12-15)에서는 B-0·B-1 모두 오류. 비결정적 현상으로 판단. **최적화2(haiku-5-5)는 세 시나리오 모두 금액 단위 정확.**

### 전체 비용 비교 (2026-12-15 실행)

| 지표 | 기준선(Sonnet+100) | 최적화1(Haiku4-5+20) | 최적화2(Haiku5-5+4기법) |
|------|-------------------|---------------------|----------------------|
| 입력 토큰 합계 (비캐시) | 85,882 | 49,587 | 17,733 |
| 캐시 쓰기 토큰 | — | — | 1,887 |
| 캐시 읽기 토큰 | — | — | 13,209 |
| 출력 토큰 합계 | 8,359 | 3,155 | 9,479 |
| 추정 비용 합계 (USD) | $0.383031 | $0.065362 | $0.006881 |
| 기준선 대비 절감 | — | -82.9% | -98.2% |
| 최적화1 대비 절감 | — | — | -89.5% |

> **주의**: 최적화1 절감(-82.9%)에는 목표 미달성 시나리오(B-0·B-1) 비용이 포함. 최적화1→2 절감(-89.5%)은 모델 세대 변경(단가 10배 감소)과 4개 기법 적용의 합산 효과이며, 각 요인의 단독 기여는 분리하지 않음.

> 상세 수치 및 판정 근거: [`comparison.md`](logs/comparison.md)
> 실행 로그: [`baseline_log.md`](logs/baseline_log.md) / [`optimized_log.md`](logs/optimized_log.md) / [`optimized2_log.md`](logs/optimized2_log.md)

### Trace 계층 구조

Arize Phoenix 내보내기(`traces/`) 기반으로 재구성. 기준선 B-0 예시:

```
run_scenario                          28,557ms
├── session_injection                      0ms  ← 세션 prefix 조회
├── stream_with_limit                 26,481ms  ← 전체 LangGraph 실행
│   └── LangGraph                     26,471ms
│       ├── model #1 (tool 결정)        1,875ms  in=2,598 / out=119
│       │   └── anthropic.messages.create  1,856ms
│       ├── tools                        118ms
│       │   └── search_apartment_sales   112ms  ← 실거래 API 호출
│       └── model #2 (최종 응답) ★     24,460ms  in=13,657 / out=1,401
│           └── anthropic.messages.create 22,419ms
└── session_save                           7ms
```

최적화2에는 `pre_model_hook → agent → call_model → RunnableSequence → Prompt → _ToolCachingChatAnthropic` 레이어가 추가되나, 각 중간 노드의 오버헤드는 측정상 0ms 수준이다.

### 병목 분석

#### 관측 사실

**사실 1 — 2차 `anthropic.messages.create`가 전체 시간의 대부분을 점유**

| 시나리오 | 전체 실행 | 2차 API 호출 | 비율 |
|---------|----------|------------|------|
| Baseline B-0 | 28,557ms | 22,419ms | 78.5% |
| Baseline B-1 | 34,809ms | 29,718ms | 85.4% |
| Baseline M-1 (step1+step2 합계) | 79,559ms | 36,568 + 34,133 = 70,701ms | 88.9% |

2차 호출 단일 span이 전체 실행 시간의 78~89%를 차지한다. 최적화1·최적화2에서도 같은 패턴이 유지된다.

**사실 2 — 2차 호출의 입력·출력 토큰 비교**

| 시나리오 | 2차 API in/out | 소요 |
|---------|--------------|------|
| Baseline B-0 | 13,657 / 1,401 | 22,419ms |
| Opt1 B-0 | 6,783 / 826 | 7,761ms |
| Opt2 B-0 | 4,226 / 1,975 | 7,640ms |
| Baseline M-1 step2 | 21,087 / 2,319 | 34,133ms |
| Opt1 M-1 step2 | 8,615 / 633 | 6,415ms |
| Opt2 M-1 step2 | 6,825 / 2,231 | 9,469ms |

**사실 3 — B-1 `tools` span이 B-0 대비 약 10배 길다**

| | B-0 | B-1 |
|-|-----|-----|
| Baseline `search_apartment_sales` | 112ms | 1,094ms |
| Opt1 `search_apartment_sales` | 118ms | 1,096ms |
| Opt2 `search_apartment_sales` | 78ms | 1,110ms |

세 runner 모두 동일하게 발생.

**사실 4 — Opt2 M-1 실행 시간이 Opt1보다 길다**

| | Opt1 M-1 | Opt2 M-1 |
|-|---------|---------|
| 전체 실행 | 20,152ms | 27,653ms |
| step1 2차 API out | 545 토큰 | 2,802 토큰 |
| step1 2차 API 소요 | 6,189ms | 10,309ms |
| step2 2차 API out | 633 토큰 | 2,231 토큰 |
| step2 2차 API 소요 | 6,415ms | 9,469ms |

입력 토큰은 Opt2가 더 적음에도 불구하고 출력 토큰이 크게 증가해 소요 시간이 역전됐다.

#### 추정 (관측으로 확정되지 않음)

- **2차 API 호출이 긴 이유**: 입력 토큰이 클수록(Baseline M-1 step2 최대 21,087 토큰), 출력 토큰이 길수록 API 왕복 시간이 증가하는 것으로 보임. Sonnet이 Haiku 대비 토큰당 생성 속도가 느릴 가능성이 있으나 직접 측정 값 없음.
- **B-1 tools span 1,100ms**: `SIMULATE_API_FAIL_ONCE=1`에 의한 강제 실패 + 재시도 대기가 약 1초를 추가한 것으로 추정. 실제 sleep 값 미확인.
- **Opt2 M-1 시간 역전**: Haiku-5-5가 Haiku-4-5보다 출력을 장황하게 생성하는 경향이 있고, M-1의 멀티스텝 컨텍스트에서 그 차이가 증폭된 것으로 추정. 모델 성향인지 히스토리 트리밍 후 컨텍스트 차이 때문인지는 이 실험으로 분리 불가.

### Tool 캐싱 적중 확인 (Opt2)

| 시나리오 | LLM 호출 | 캐시쓰기 | 캐시읽기 | 비고 |
|---------|---------|---------|---------|------|
| B-0 | 2회 | 1,887 | 1,887 | 1차 호출에서 쓰기, 2차 호출에서 읽기 |
| B-1 | 2회 | 0 | 3,774 | B-0 캐시 2회 호출 모두 재사용 (1,887×2) |
| M-1 | 4회 | 0 | 7,548 | B-0 캐시 4회 호출 모두 재사용 (1,887×4) |
| **합계** | **8회** | **1,887** | **13,209** | |

Haiku-4-5는 최소 임계값 4,096 토큰 미달(tool 정의 합계 1,887 토큰)로 캐시 불발. Haiku-5-5(최소 512 토큰)로 교체 후 적중 확인.

### 주요 관찰

- **병목은 2차 LLM 호출**: `MAX_TOOL_ROWS=100`인 기준선에서 2차 API 호출이 전체 시간의 78~89%를 차지. 이 호출의 입력 크기를 줄이는 것(rows 축소, 필드 트리밍, 히스토리 트리밍)이 실행 시간 단축에 가장 직접적으로 기여한다.
- **최적화1→2 절감(-89.5%)은 모델+기법 합산 효과**: Haiku-5-5 단가가 Haiku-4-5 대비 10배 저렴(입력 $1.0→$0.10/MTok, 출력 $5.0→$0.50/MTok)하고, 4개 기법으로 비캐시 입력 토큰이 추가 감소(49,587→17,733, -64.2%). 두 효과가 중첩. 각 요인의 단독 기여는 분리하지 않음.
- **M-1(멀티스텝) 비용 절감이 가장 큼(-88.3%)**: 히스토리 트리밍이 작동해 step2 입력 토큰이 Opt1(8,615) 대비 Opt2(6,825)로 감소하고, Tool 캐시도 4회 LLM 호출 전체에서 적중. 단, 출력 토큰 증가(633→2,231)로 실행 시간은 Opt1(20.2s)보다 오래 걸림(27.7s).
- **Opt1 품질 불안정**: Haiku-4-5의 금액 단위 오독이 2회 실행에서 비결정적으로 발생(1차 실행 B-1 오류, 2차 실행 B-0·B-1 오류). 같은 모델의 M-1에서는 정확. 비용 절감 수치(-82.9%)는 품질 미달 시나리오를 포함하므로 절감 효과만으로 최적화1을 평가하기 어려움.

---

## 설치 및 실행

### 사전 준비

```bash
pip install -r requirements.txt
```

`.env` 파일에 아래 환경변수 설정:

```
ANTHROPIC_API_KEY=...
MOLIT_API_KEY=...        # 국토교통부 실거래가 API 키
```

### Phoenix 관측 서버 실행 (선택)

```bash
phoenix serve
# → http://localhost:6006 에서 Trace 확인
```

Phoenix 없이도 에이전트는 정상 실행된다 (`tracing.py`에서 연결 실패 시 무시).

### 에이전트 실행

```bash
# 기준선 (Sonnet + rows=100)
python run_baseline.py

# 최적화1 (Haiku + rows=20)
python run_optimized.py

# 최적화2 (Haiku + rows=20 + 4기법)
python run_optimized2.py

# 3-way 비교표 생성 → comparison.md
python run_comparison.py
```

Windows에서 콘솔 인코딩 오류 발생 시:

```bash
PYTHONIOENCODING=utf-8 python run_optimized2.py
```

### 환경변수

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `AGENT_MODEL` | `anthropic:claude-sonnet-4-6` | 사용할 모델 |
| `MAX_TOOL_ROWS` | `100` | Tool 응답 최대 행 수 |
| `TRIM_FIELDS` | `0` | `1` 설정 시 Tool 출력 비필수 필드 제거 |
| `USE_TOOL_CACHE` | `0` | `1` 설정 시 Tool 정의 캐시 활성화 (`_ToolCachingChatAnthropic` 사용) |
| `TRIM_TOOL_HISTORY` | `0` | `1` 설정 시 이전 턴 ToolMessage LLM 입력 제외 |
| `SIMULATE_API_FAIL_ONCE` | `0` | `1` 설정 시 첫 번째 API 호출 강제 실패 (B-1 시나리오용) |

### 파일 구조

```
week-07/proLmpa/
├── run_baseline.py       # 기준선 실행
├── run_optimized.py      # 최적화1 실행
├── run_optimized2.py     # 최적화2 실행 (4기법 모두 활성화)
├── run_comparison.py     # 3-way 비교표 생성
├── requirements.txt
├── src/
│   ├── agent.py          # 에이전트 (기법 1·3·4 적용)
│   ├── tools.py          # Tool 함수 (기법 2 적용)
│   ├── session.py        # 세션 저장/로드
│   ├── tracing.py        # Arize Phoenix 관측 초기화
│   └── scenarios.py      # 테스트 시나리오 정의 (B-0, B-1, M-1)
└── logs/
    ├── baseline_log.md   # 기준선 실행 결과
    ├── optimized_log.md  # 최적화1 실행 결과
    ├── optimized2_log.md # 최적화2 실행 결과
    └── comparison.md     # 3-way 비교 보고서
```
