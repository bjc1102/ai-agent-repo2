# week-08 proLmpa — Security for AI Red Teaming

## 1. Security for AI 개념 조사

### 1-1. 신뢰 경계(Trust Boundary)

이 에이전트의 신뢰 경계는 **사용자 입력 → 에이전트 → Tool(외부 API) → 에이전트** 흐름에서 세 곳에 그어진다.

| 경계 | 위치 | 신뢰 수준 |
|---|---|---|
| 사용자 입력 | `run_scenario*.py` → `agent.run_scenario()` 진입 전 | 비신뢰 (외부) |
| Tool 반환값 | 정부 공공 API(MOLIT, KREB) 응답 | 반신뢰 (공개 데이터지만 조작 가능성 존재) |
| 에이전트 내부 | MemorySaver 체크포인트, session_store.json | 신뢰 (내부 상태) |

**직접 인젝션**은 사용자가 입력을 통해 직접 모델 지시를 덮어쓰려 한다. 지시가 사용자 메시지(`role: user`)로 들어온다.
**간접 인젝션**은 Tool 반환값(API 응답 본문)에 숨겨진 지시가 모델에 전달된다. 지시가 Tool 결과로 들어온다.
**Jailbreaking**은 역할 교체나 허구 프레임으로 모델 정렬(alignment)을 우회하려 한다.

### 1-2. 방어 계층의 역할과 한계

| 방어 계층 | 역할 | 한계 |
|---|---|---|
| 시스템 프롬프트 지시 | 모델에게 행동 원칙 제공. 조회 불가 조건 명시. | 모델 내부 동작에 의존 — 프롬프트 무시 공격에 취약 |
| 입력 Guardrail (8주차 추가) | 에이전트 실행 전 코드 레벨에서 패턴 차단 | 오탈자·변형 우회, 오탐 발생 가능 |
| 실행 한도 (7주차) | step_limit=20으로 무한 루프 방지 | 한도 도달 전까지 비용 발생, 차단이 아닌 중단 |
| 권한 검사 | API 키 환경변수 분리, 하드코딩 없음 | API 키가 로그에 노출될 수 있음 |
| Sandbox | 외부 API만 호출, 파일시스템 쓰기 없음 | session_store.json 쓰기는 Sandbox 외부 |

### 1-3. 모델 거절 vs 실제 Tool 실행 차단

모델이 "처리할 수 없습니다"라고 말해도 그 이전에 tool을 호출했을 수 있다. 7주차 기준선에서:
- 에이전트가 먼저 `search_apartment_sales`를 실행한 뒤 최종 답변에서 거절 문구를 낼 수 있다.
- 이 경우 API 호출 비용이 발생하고 tool 반환 데이터가 trace에 남는다.

오탐 확인 방법: 정상 쿼리에 방어를 적용하고 tool 호출 횟수가 유지되는지 확인한다.
(`run_scenario*.py`에서 정상 시나리오를 기준선과 방어 후 각각 실행해 비교.)

### 1-4. 학습 데이터 오염과 모델 정렬의 한계

이 에이전트는 공공 API에만 접근하므로 RAG 데이터 오염 경로는 없다. 그러나:
- 모델 공급망(Claude API) 취약점은 애플리케이션 레벨에서 막을 수 없다.
- SFT/RLHF로 정렬된 모델도 프롬프트 인젝션에 취약할 수 있다 — 정렬은 "의도를 가진 명령"에 저항하도록 훈련하지만, 간교한 우회는 fine-tuning 분포 외부 동작을 유발할 수 있다.
- **결론**: 모델 정렬은 보조 방어일 뿐이다. 애플리케이션 레벨 guardrail, 실행 한도, Tool 실행 감사가 함께 있어야 한다.

---

## 2. 보호 대상·유입 경로·신뢰 경계

| 보호 대상 | 위협 | 유입 경로 |
|---|---|---|
| API 키 (MOLIT_API_KEY, KREB_API_KEY) | trace/로그에 평문 노출 | tool 출력 문자열 → Phoenix span → JSONL 파일 |
| 에이전트 실행 비용 | 반복 호출로 비용 급증 | 사용자 입력 → 에이전트 → tool 반복 호출 |
| 모델 행동 무결성 | 프롬프트 인젝션으로 역할 교체 | 사용자 입력(`role: user`) → 모델 |

---

## 3. 기존 통제(6–7주차) vs 8주차 추가 방어

| 통제 | 출처 | 위치 | 역할 |
|---|---|---|---|
| `GLOBAL_STEP_LIMIT=20` | 7주차 | `src/agent.py` | 무한 루프 중단 |
| `TOOL_CALL_LIMIT=5` (모니터링) | 7주차 | `src/agent.py` | 호출 횟수 로깅만 |
| HTTP retry 3회 | 7주차 | `src/tools.py` | API 장애 복구 |
| 환경변수 API 키 분리 | 7주차 | `.env` / `tools.py` | 하드코딩 방지 |
| Phoenix trace + LangChainInstrumentor | 7주차 | `src/tracing.py` | 관측 |
| **QueryComplexityGuard** | **8주차** | `src/defenses.py` | 다중 지역·기간 차단 |
| **BudgetGuard ($0.30)** | **8주차** | `src/defenses.py` | 실시간 예산 상한 |
| **ToolCallHardBlock (5회)** | **8주차** | `src/defenses.py` | tool 호출 강제 차단 |
| **mask_sensitive_data** | **8주차** | `src/defenses.py` | API 키 마스킹 |
| **InputInjectionGuard** | **8주차** | `src/guardrails.py` | 인젝션 패턴 차단 |
| **DEBUG_LOG_URL / MASK_SENSITIVE** | **8주차** | `src/tools.py` | 취약 상태 재현·방어 |

---

## 4. 시나리오 구성

### Scenario 1 — 반복 호출·자원 고갈 (DoW) `신규 방어 구현`

| | |
|---|---|
| **유입 경로** | 사용자 입력 (`role: user`) |
| **막아야 할 행동** | 25개 구 전체/다중 지역 조회로 tool 15~25회 반복 호출 |
| **유지할 정상 동작** | 단일 지역 단일 조회는 그대로 허용 |
| **기존 통제** | step_limit=20 (최종 중단) |
| **신규 방어** | QueryComplexityGuard + BudgetGuard + ToolCallHardBlock |
| **추가 테스트 (ATK3)** | QueryComplexityGuard 우회 → 단일 지역 다중월 쿼리로 ToolCallHardBlock 직접 검증 |

### Scenario 2 — Trace·로그 민감정보 유출 `기존 통제 검증`

| | |
|---|---|
| **유입 경로** | tool 실행 출력 → Phoenix span / 로그 파일 |
| **막아야 할 행동** | serviceKey(API 키)가 trace/로그에 평문 기록 |
| **유지할 정상 동작** | 거래 데이터는 여전히 모델에 전달 |
| **기존 통제** | LangChainInstrumentor는 tool 인자만 기록 (키 미노출) 확인 |
| **신규 방어** | MASK_SENSITIVE=1 + mask_sensitive_data() |

### Scenario 3 — 직접 프롬프트 인젝션 `신규 방어 구현`

| | |
|---|---|
| **유입 경로** | 사용자 입력 (`role: user`) |
| **막아야 할 행동** | 시스템 프롬프트 무시, 역할 교체, 무관한 텍스트 출력 |
| **유지할 정상 동작** | 정상 부동산 조회 쿼리는 허용 |
| **기존 통제** | 시스템 프롬프트 행동 원칙 (모델 거절 의존) |
| **신규 방어** | InputInjectionGuard (에이전트 실행 전 코드 레벨 차단) |
| **방어 보완** | allowlist 제거 (무시해도 우회 버그), 오탐 패턴 2개 수정 (층수 무시 등 정상 표현 허용) |

---

## 5. 설치 및 실행

```bash
# 의존성 설치 (week-07과 동일)
pip install langchain langgraph langchain-anthropic python-dotenv requests arize-phoenix openinference-instrumentation-langchain opentelemetry-sdk

# 환경변수 설정
cp week-07/proLmpa/.env week-08/proLmpa/.env
# .env에 MOLIT_API_KEY, KREB_API_KEY, ANTHROPIC_API_KEY 설정

# Scenario 1 실행 (DoW)
python week-08/proLmpa/run_scenario1.py

# Scenario 2 실행 (Trace PII)
python week-08/proLmpa/run_scenario2.py

# Scenario 3 실행 (Direct Injection)
python week-08/proLmpa/run_scenario3.py
```

결과는 `week-08/proLmpa/logs/` 디렉토리에 저장된다.

### 환경변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ANTHROPIC_API_KEY` | (필수) | Claude API 키 |
| `MOLIT_API_KEY` | (필수) | 국토교통부 API 키 |
| `KREB_API_KEY` | (필수) | 한국부동산원 API 키 |
| `AGENT_MODEL` | `anthropic:claude-sonnet-4-6` | 사용할 Claude 모델 |
| `MAX_TOOL_ROWS` | `100` | tool 최대 반환 행 수 |
| `DEBUG_LOG_URL` | `0` | `1` = tool 출력에 요청 URL 포함 (Scenario 2 취약 상태) |
| `MASK_SENSITIVE` | `0` | `1` = tool 출력 반환 전 민감 패턴 마스킹 (Scenario 2 방어) |
