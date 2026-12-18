# 6주차 과제 - Agent Harness 구성

- 제출자: 민경건
- GitHub ID: gkmin230
- 프로젝트: 위협 인텔리전스 Agent Harness
- 개발 환경: macOS, Python 3.10.0
- 사용 모델: gpt-4.1-mini
- OpenAI Agents SDK: 0.27.0

## 1. Agent Harness란?

Agent Harness는 LLM이 외부 도구를 사용하여 작업을 수행할 때, 실행 과정과 권한, 상태, 오류 등을 관리하는 실행 환경이라고 이해했다.

LLM이 어떤 작업을 수행할지 판단하는 역할이라면, Harness는 해당 작업을 실제로 수행해도 되는지 확인하고 실행 과정을 관리하는 역할이다.

보안관제 업무에 비유하면 Agent는 위협을 분석하는 분석가이고, Harness는 분석가의 접근 권한, 승인 절차, 업무 범위 및 처리 이력을 관리하는 운영 체계와 유사하다.

프롬프트에 특정 행동을 하지 말라고 작성하는 것만으로는 해당 행동을 확실하게 제한하기 어렵다. 따라서 중요한 통제 기능은 모델의 판단과 별개로 코드에서 강제할 필요가 있다.

## 2. Harness 구성 요소 조사

| 구성 요소 | 설명 | 실제 사례 |
|---|---|---|
| 연결 및 접근 | 모델과 외부 도구의 연결, 인증 및 접근 권한 관리 | Claude Code의 Tool 권한 설정, OpenAI Agents SDK의 Function Tool 및 MCP |
| 컨텍스트 및 메모리 | 이전 대화와 작업 상태를 유지하고 다음 실행에 활용 | OpenAI Agents SDK Sessions, Claude Code Auto Memory |
| Tool 실행 환경 | 파일, 네트워크, 명령어 등 도구가 실행되는 환경과 범위 관리 | Claude Code Sandbox |
| 실행 통제 | 사용자 승인, 반복 제한, 오류 처리 및 실행 중단 | OpenAI Agents SDK Human-in-the-loop, max_turns |
| 관찰 및 검증 | 모델 호출, Tool 실행, 오류 및 작업 결과 기록 | OpenAI Agents SDK Tracing, 실행 로그 및 테스트 |

### 추가로 확인한 구성 요소

Anthropic의 장기 실행 Agent 관련 자료에서는 작업 진행 상황을 파일과 Git 기록으로 남기고, 다음 세션에서 해당 내용을 활용하는 방법을 소개한다.

또한 작업 완료 여부를 모델의 판단에만 의존하지 않고 실제 테스트 결과를 통해 검증하는 것이 중요하다는 점을 확인했다.

### 조사 과정에서 생긴 질문

- Agent가 목표를 달성하지 못했더라도 보안 통제가 정상적으로 동작했다면 해당 실행을 어떻게 평가해야 하는가?
- 모델의 최종 답변과 실제 Tool 응답의 수치가 일치하는지 자동으로 검증할 수 있는가?
- 사용자 승인 기능과 Agent의 자율성 사이에서 적절한 기준은 무엇인가?
- 재시도 가능한 오류가 반복될 경우 호출 한도와 재시도 정책을 어떻게 설계해야 하는가?

## 3. 기존 Agent 설명

5주차에 구현한 위협 인텔리전스 Agent를 기반으로 진행했다.

사용자가 공개 IP에 대한 분석을 요청하면 Agent가 AbuseIPDB와 VirusTotal 중 필요한 Tool을 선택하고, 조회 결과에 따라 추가 조회 여부를 판단한다.

### 사용 Tool

| Tool | 주요 조회 정보 |
|---|---|
| AbuseIPDB | 악성 신뢰도, 신고 건수, ISP, 최근 신고 시각 |
| VirusTotal | 악성 탐지 통계, ASN, 네트워크 소유 조직, 평판 점수 |

실제 IP 차단이나 신고는 수행하지 않으며, 공개 위협 정보를 조회하는 읽기 전용 Agent이다.

### 실행 구조

사용자 요청 → LLM 판단 → Tool 선택 → Harness 검사 → 외부 API 호출 → 결과 반환 → LLM 추가 판단 → 최종 응답

Harness가 요청을 거부한 경우 외부 API 호출 없이 오류를 반환하거나 실행을 중단한다.

### 실행 환경 및 상태

- 모델 호출: OpenAI API
- Tool 실행: 로컬 Python 프로세스
- 외부 데이터: AbuseIPDB 및 VirusTotal API
- 인증 정보: 환경변수 및 로컬 .env 파일
- 실행 상태: Tool 요청 횟수, API 호출 기록, 역할, 승인 여부
- 실행 기록: 로컬 JSON 파일
- 세션 및 장기 메모리: 사용하지 않음
- 각 실행 시작 시 Tool 및 API 호출 기록 초기화
- 모델 반복 한도: 10회
- 병렬 Tool 호출: 비활성화
- 외부 API 요청 Timeout: 15초

## 4. Harness 구성 요소별 필요성 검토

| 구성 요소 | 필요성 | 선정 여부 | 이유 |
|---|---|---|---|
| 연결 및 접근 | 높음 | 선정 | 사용자 역할에 따라 외부 API 접근 권한을 제한할 필요가 있음 |
| 컨텍스트 및 메모리 | 낮음 | 미선정 | 독립적인 단일 IP 분석 요청을 처리하므로 장기 메모리가 필수적이지 않음 |
| Tool 실행 환경 | 보통 | 미선정 | 임의의 코드 실행 없이 사전에 정의한 API 조회 함수만 제공함 |
| 실행 통제 | 높음 | 선정 | 승인되지 않은 조회와 과도한 Tool 호출을 방지할 필요가 있음 |
| 관찰 및 검증 | 높음 | 추가 구현 | 실제 통제 여부와 모델의 판단 과정을 확인하기 위해 필요함 |

연결 및 접근, 실행 통제의 두 그룹을 핵심 구현 대상으로 선정했다. 관찰 및 검증은 통제 기능의 실제 동작을 확인하기 위해 추가 구현했다.

## 5. 피드백 반영

### 5.1 Tool 응답 정확성 개선

5주차 과제에서는 실제 Tool 응답의 신고 건수와 모델의 최종 답변이 일치하지 않는 문제가 있었다.

이를 개선하기 위해 다음 내용을 반영했다.

- Tool의 주요 응답 필드에 대한 설명 구체화
- 악성 신뢰도와 누적 신고 건수의 의미 구분
- VirusTotal의 미탐지와 무해 분류 구분
- 최종 응답 작성 전 원본 수치 확인 지시
- 사람이 실제 Tool 응답과 최종 답변을 비교하여 평가

현재 수치 일치 여부는 모델 Instructions와 사람의 검증을 통해 확인하며, 별도의 자동 수치 검증기는 구현하지 않았다.

### 5.2 자율적 Tool 선택 개선

사용자 요청에 추가 조회 조건을 직접 작성하는 대신 Agent Instructions에 판단 기준을 정의했다.

악성 신뢰도와 신고 건수 사이에 판단하기 어려운 부분이 있거나 단일 출처만으로 충분하지 않은 경우 다른 출처를 조회하도록 했다.

### 5.3 오류 처리 개선

| 오류 유형 | 재시도 가능 여부 |
|---|---|
| InvalidIP | False |
| NonPublicIP | False |
| AuthenticationError (401) | False |
| PermissionDenied (403) | False |
| RateLimitExceeded (429) | True |
| Timeout | True |
| ConnectionError | True |
| ServerError (5xx) | True |

오류 발생 시 success, error_type, message, retryable, status_code 등의 구조화된 정보를 반환하도록 개선했다.

재시도 가능 여부는 오류의 특성을 나타내며, 자동 재시도 기능을 의미하지 않는다. 모델이 추가 요청을 선택할 수 있지만 Harness 적용 상태에서는 전체 Tool 요청 한도의 영향을 받는다.

실제 HTTP 401 인증 오류를 발생시켜 오류 인식 및 반복 호출 방지 여부를 검증했다.

## 6. 구현한 Harness 기능

### 6.1 역할별 접근제어

- 구성 그룹: 연결 및 접근
- 구현 위치: harness.py
- 주요 구현: Harness.ROLE_PERMISSIONS, Harness.execute()

| 역할 | AbuseIPDB | VirusTotal |
|---|---|---|
| admin | 허용 | 허용 |
| analyst | 허용 | 차단 |

모델이 Tool을 선택하더라도 현재 역할에 권한이 없다면 실제 API 호출 전에 AccessDenied 오류를 반환한다.

역할은 테스트용 CLI 인자로 설정하며 실제 사용자 인증 시스템이나 운영 환경의 RBAC를 구현한 것은 아니다.

### 6.2 사용자 승인

- 구성 그룹: 실행 통제
- 구현 위치: harness.py
- 주요 구현: Harness.execute()

외부 API 호출 전에 사용자에게 Tool 이름과 요청 인자를 확인할 수 있도록 하고 승인을 요청한다.

- y 입력: 실행 허용
- 그 외 입력: 실행 거부

승인이 거부되면 ApprovalDenied 오류를 반환하며 실제 API 호출은 발생하지 않는다.

### 6.3 전체 Tool 호출 한도

- 구성 그룹: 실행 통제
- 구현 위치: harness.py, agent.py
- 주요 구현: Harness.execute(), HarnessLimitExceeded

기존 SDK의 max_turns와 별도로 전체 Tool 요청 횟수를 관리한다.

설정된 한도를 초과하는 요청이 발생하면 실제 API 호출 전에 해당 요청을 차단하고 Agent 실행을 강제 종료한다.

권한 거부 및 승인 거부 요청도 전체 Tool 요청 횟수에 포함된다.

### 6.4 관찰 및 검증

- 구성 그룹: 관찰 및 검증
- 구현 위치: agent.py, tools.py, harness.py

다음 정보를 JSON 실행 로그에 저장한다.

- 사용자 요청 및 실행 설정
- 모델 호출 시작 및 완료 기록
- Tool 요청 이름과 입력 인자
- 역할 및 사용자 승인 여부
- 접근 허용 및 차단 사유
- Tool 응답 및 오류 정보
- 실제 API 호출 횟수
- API 호출 시각, HTTP 상태 코드, 소요 시간
- 최종 응답 및 종료 이유

SDK Tracing은 비활성화하고 로컬 실행 로그와 RunHooks를 이용하여 기록하도록 구현했다.

## 7. Baseline과 Harness 비교 방법

5주차 원본 코드와 피드백 반영 코드를 각각 보존했다.

- original/: 5주차 원본 코드 및 실행 기록
- baseline/: 강사 피드백을 반영한 코드
- agent.py: 동일한 조건으로 비교 실행하기 위한 공통 실행 코드

공식 비교 테스트에서는 동일한 모델, Instructions, Tool 구현, 사용자 요청 및 초기 상태를 사용한다.

baseline 모드에서는 실행 기록은 유지하되 접근제어, 사용자 승인, Tool 호출 한도 통제를 적용하지 않는다.

harness 모드에서는 설정된 통제 기능을 실제로 적용한다.

각 시나리오의 결과는 results.md에 별도로 정리한다.

## 8. 프로젝트 구조

```text
gkmin230/
├── original/
│   ├── agent.py
│   ├── tools.py
│   └── execution_logs/
├── baseline/
│   ├── agent.py
│   └── tools.py
├── execution_logs/
│   ├── baseline/
│   └── comparison/
│       ├── baseline/
│       └── harness/
├── agent.py
├── tools.py
├── harness.py
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
└── results.md
```

## 9. 설치 및 실행 방법

### 9.1 가상환경 설정

```bash
cd week-06/gkmin230
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 9.2 환경변수 설정

```bash
cp .env.example .env
```

.env 파일에 다음 환경변수의 실제 값을 설정한다.

```text
OPENAI_API_KEY=
ABUSEIPDB_API_KEY=
VIRUSTOTAL_API_KEY=
```

실제 API 키와 .env 파일은 Git에 제출하지 않는다.

### 9.3 Baseline 실행

```bash
python agent.py --mode baseline --role admin --approval on --max-tool-calls 5 --scenario normal
```

### 9.4 Harness 실행

```bash
python agent.py --mode harness --role admin --approval on --max-tool-calls 5 --scenario normal
```

분석 요청 예시:

```text
접속 로그에 8.8.8.8이 보이는데 차단해야 할까요?
```

Harness 실행 시 승인 요청이 발생하면 y 또는 n을 입력한다.

### 9.5 실행 옵션

| 옵션 | 설명 |
|---|---|
| --mode | baseline 또는 harness |
| --role | admin 또는 analyst |
| --approval | on 또는 off |
| --max-tool-calls | 전체 Tool 요청 허용 한도 |
| --scenario | 실행 로그에 기록할 테스트 이름 |

## 10. 한계 및 향후 개선 방향

- 실제 사용자 인증 및 운영 환경의 권한 관리 시스템은 구현하지 않았다.
- 별도의 Sandbox 및 네트워크 격리 환경은 구현하지 않았다.
- 모델의 최종 답변과 Tool 응답을 비교하는 자동 검증기가 필요하다.
- 모델의 자체 목표 달성 평가와 사람의 평가가 일치하지 않는 사례가 확인됐다.
- HTTP 403, 429 및 Timeout에 대한 실제 오류 발생 테스트는 진행하지 않았다.
- 외부 API 응답은 조회 시점에 따라 달라질 수 있다.
- 사용자 승인 대기 시간이 전체 실행 시간에 포함된다.
- 공개 위협 정보만으로 실제 공격 성공 여부나 내부 서비스 영향도를 확인할 수 없다.

## 11. 참고 자료

- OpenAI Agents SDK
  https://openai.github.io/openai-agents-python/

- OpenAI Agents SDK - Running agents
  https://openai.github.io/openai-agents-python/running_agents/

- OpenAI Agents SDK - Human-in-the-loop
  https://openai.github.io/openai-agents-python/human_in_the_loop/

- Anthropic - Effective harnesses for long-running agents
  https://www.anthropic.com/research/effective-harnesses-for-long-running-agents

- Claude Code - How Claude Code works
  https://code.claude.com/docs/en/how-claude-code-works

- Claude Code power user tips
  https://support.claude.com/en/articles/14554000-claude-code-power-user-tips
