# Week 07 - LLM Observability와 비용 최적화

## 1. 프로젝트 개요

6주차에 구현한 Threat Intelligence Agent에 Observability를
연동하고 모델 변경을 통한 비용 최적화를 수행하였다.

Agent는 AbuseIPDB와 VirusTotal API를 활용하여 IP 평판,
악성 탐지 정보 및 종합 위험도를 분석한다.

## 2. Observability 조사

### Trace, Span, Session

- Trace: 하나의 사용자 요청에 대한 전체 실행 흐름
- Span: 모델 호출, Tool 호출 등 개별 실행 단위
- Session: 관련된 여러 요청과 Trace를 연결하는 논리적 단위

Observability는 실행 과정에서 발생한 호출, 지연 시간,
토큰 사용량 및 오류 등의 사실을 확인하는 것이다.

Evaluation은 수집된 결과를 바탕으로 Agent가 사용자 요청을
정확하게 수행했는지 판단하는 과정이다.

### 관측 도구 비교

| 도구 | 특징 |
|---|---|
| OpenAI Traces | Agents SDK 연동 및 모델, Tool 호출 추적 |
| Langfuse | Trace, 비용 분석, 프롬프트 관리 및 평가 |
| LangSmith | Agent 실행 추적, 데이터셋 기반 평가 |
| Phoenix | OpenTelemetry 기반 추적 및 LLM 평가 |

기존 Agent가 OpenAI Agents SDK를 사용하고 있으므로
별도 관측 인프라 구축 부담이 적은 OpenAI Traces를 선택하였다.

## 3. Observability 구현

- OpenAI Agents SDK Tracing 활성화
- 모델 호출과 Tool 호출의 계층 구조 확인
- RunHooks를 활용한 모델 호출 횟수 기록
- 입력, 출력, 캐시 및 전체 토큰 사용량 기록
- 외부 API 응답 코드, 처리 시간 및 오류 기록
- Custom Span을 활용한 종료 이유 기록
- JSON 형식의 실행 로그 저장

## 4. 비용 최적화 방법 조사

### Prompt Caching

반복되는 프롬프트의 캐시를 활용하여 입력 비용을 절감한다.
다만 캐시 적용 조건과 유지 시간에 영향을 받는다.

### Model Routing

작업 난이도에 따라 적절한 모델을 선택하여 비용을 절감한다.
저비용 모델 사용 시 응답 품질이 저하될 수 있다.

### Tool Result Reduction

외부 API 응답에서 필요한 필드만 추출하여
모델에 전달되는 입력 토큰을 감소시킨다.

과도하게 정보를 제거하면 분석에 필요한 근거가
누락될 수 있으므로 주의해야 한다.

## 5. 적용한 최적화

기존 Agent는 이미 외부 API 응답에서 주요 필드를
추출하고 있으므로 모델 변경을 우선 적용하였다.

- Baseline: gpt-4.1-mini
- Optimized: gpt-4o-mini

gpt-4.1-nano도 검토하였으나 API 호출 시 NotFoundError가
발생하였으며 사용 가능한 모델 목록에서도 확인되지 않았다.

이에 따라 gpt-4o-mini를 최적화 모델로 선정하였다.

동적 Model Routing이 아닌 고정 모델 교체 방식으로
비용 절감 효과를 검증하였다.

## 6. Harness 안전장치

최적화 전후 동일한 안전장치를 유지하였다.

- 사용자 역할 기반 Tool 접근 제어
- 외부 API 호출 전 사용자 승인
- Tool 호출 최대 5회 제한
- Agent 실행 최대 10턴 제한
- API 오류 및 종료 이유 기록

## 7. 실행 방법

Python 가상환경 생성 및 패키지 설치:

    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt

.env 파일에 기존 6주차 Agent와 동일한 API 키를 설정한다.
실제 API 키는 Git에 업로드하지 않는다.

### Baseline 실행

    AGENT_MODEL=gpt-4.1-mini python agent.py --mode harness --role admin --approval on --max-tool-calls 5 --scenario week07_baseline_01

### Optimized 실행

    AGENT_MODEL=gpt-4o-mini python agent.py --mode harness --role admin --approval on --max-tool-calls 5 --scenario week07_optimized_01

동일한 요청을 입력하고 외부 API 호출을 승인한다.

## 8. 실험 결과

동일한 IP 분석 요청 3건을 최적화 전후 각각 실행하였다.

- LLM 추정 비용 약 61.7% 감소
- 전체 토큰 사용량 약 0.9% 감소
- 핵심 수치 정확성 유지
- 사용자 승인 및 Tool 호출 제한 유지
- 평균 전체 실행 시간 약 18.4% 증가

실행 시간에는 사용자 승인 대기 시간이 포함되어 있다.
일부 최적화 응답에서 안전성을 과도하게 단정하는
표현이 확인되어 품질 개선이 추가로 필요하다.

상세 결과는 results.md를 참고한다.

## 9. Trace 화면

![Trace Workflow](screenshots/trace_workflow.png)


## 10. 추가 검토 사항

- 악성 IP 및 API 오류 상황에서도 품질이 유지되는가?
- 사용자 승인 대기 시간을 제외하면 처리 속도는 어떠한가?
- 저비용 모델의 과도한 단정 표현을 어떻게 줄일 수 있는가?
- 작업 난이도 기반 Model Routing을 적용할 수 있는가?
