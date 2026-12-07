# LLM Observability와 비용 최적화 과제

6주차에 만든 AI Agent에 관측 도구를 연결해 실행 과정과 비용이 드는 지점을 파악하세요.
자신의 Agent 목적에 맞는 방법으로 비용을 줄여보세요. 같은 요청 세트를 변경 전후로 실행한 기록으로 비용 감소와 품질·속도 유지를 보여주세요.

## 1. Observability와 비용 구조 조사

Observability는 요청 하나의 실행 흐름과 내부 호출을 연결해 기록하고 그 근거로 시스템 안에서 무슨 일이 일어났는지 파악하는 능력입니다.
비용 최적화는 실제 비용을 줄이면서도 같은 작업을 달성하고 목적에 맞는 품질과 속도를 유지하는 작업입니다.

아래 자료를 읽고 네 가지를 정리해주세요. 궁금한 점은 질문으로 남겨주세요.

1. Trace와 Span, Session(또는 Run과 Thread)은 각각 무엇을 나타내나요?
2. 관측 기록으로 확인하는 사실과 Agent가 목표를 달성했는지 판단하는 평가는 어떻게 다른가요?
3. Langfuse, LangSmith, Arize Phoenix 같은 관측 도구 가운데 자신의 Agent에 고른 도구와 이유를 적어주세요. 자동 수집되는 항목과 직접 계측해야 하는 항목도 구분하세요.
4. Prompt Caching, 결과 캐시, 입력·Tool 결과 축소, 모델 교체·라우팅이 효과를 내는 조건과 한계를 정리해주세요. 토큰 수가 줄어도 실제 작업 비용이 줄지 않는 경우는 실패와 재시도, 캐시 생성 비용을 고려해 설명하세요.

- [LangSmith · Observability concepts](https://docs.langchain.com/langsmith/observability-concepts)
- [Langfuse · Observability get started](https://langfuse.com/docs/observability/get-started)
- [Langfuse · Token & Cost Tracking](https://langfuse.com/docs/observability/features/token-and-cost-tracking)
- [Arize Phoenix · How does tracing work](https://arize.com/docs/phoenix/tracing/concepts-tracing/how-does-tracing-work)
- [Anthropic · Optimizing for cost and intelligence](https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence)
- [Anthropic · Prompt Caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- [Anthropic · Context Editing](https://platform.claude.com/docs/en/build-with-claude/context-editing)
- [Anthropic · Writing tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents)
- [Microsoft · Multi-layer caching strategies](https://learn.microsoft.com/en-us/azure/well-architected/ai/application-design#implement-multi-layer-caching-strategies)
- [Google Cloud · AI and ML cost optimization](https://docs.cloud.google.com/architecture/framework/perspectives/ai-ml/cost-optimization)
- [Stanford CS329A 8강 · Agentic Evaluations & Long-Horizon Tasks](https://www.youtube.com/watch?v=8JAqLnTaZu4)

## 2. 관측 연결과 비용 최적화

1. 6주차에 만든 Agent(Harness 포함)를 기본 출발선으로 사용합니다. 새 Agent를 만들어도 되며 모델이 Tool 결과를 보고 다음 행동을 고르고 실제 외부 API에 연결되어야 합니다.
2. Agent의 목적과 목표 달성 기준을 적습니다. 품질과 비용, 속도를 어떻게 측정할지와 허용 범위, 그 기준을 선택한 이유도 함께 정합니다.
3. Langfuse, LangSmith, Arize Phoenix, OpenAI Traces, OpenTelemetry 기반 도구 가운데 자신에게 맞는 관측 도구를 Agent에 연결합니다.
4. 비용을 최적화하기 전에 기준선 Agent를 실행해 Trace를 보관합니다. Trace를 따라 입력부터 호출, 결과, 종료까지의 흐름을 설명하고 실패나 지연, 고비용 지점을 기록을 근거로 짚습니다. 기록에서 확인한 사실과 원인 추정은 구분합니다.
5. 아래 후보 가운데 자신의 작업에 맞는 방법을 자유롭게 골라 비용을 줄입니다. 여러 방법을 조합해도 되며 특정 방법이나 적용 순서는 정하지 않습니다.

| 비용을 줄이는 지점 | 방법 예 | 함께 확인할 조건과 한계 |
|---|---|---|
| 호출 단가 | 저렴한 모델 교체, 작업별 모델 분리·Routing | 작은 모델의 추가 호출·재시도와 라우팅 분류 비용까지 합산 |
| 반복 입력 처리 | Prompt Caching | 최소 길이와 유효 시간 확인, 캐시 생성과 보관 비용 포함 |
| 입력량 | 대화 이력·검색 결과·Tool 응답 축소, 필요한 Tool만 노출 | 근거가 빠져 재조회하거나 정확도가 떨어지는지 확인 |
| 출력·추론량 | 응답 길이·형식 지정, 지원 모델의 추론 강도 조절 | 출력 잘림이나 추론 축소로 품질이 떨어지는지 확인 |
| 호출 수 | 중복 호출 제거, 정형 처리를 코드로 이동, 결과 캐시 | 캐시 조회·저장 비용과 데이터 갱신·권한·만료 조건 반영 |
| 불필요한 반복 | Tool 설명·오류 처리 개선, 재시도·Step 조정 | 한도를 낮춰 미완료가 늘어난 경우는 절감으로 인정하지 않음 |

관측 연결은 단일 Trace 안에 모델 호출과 Tool 실행 Span, 입출력 토큰, 소요 시간, 오류와 종료 이유가 계층으로 남아야 구현으로 인정합니다.
자동 수집되지 않는 사용자 정의 Tool이나 단계는 데코레이터나 커스텀 Span으로 직접 보강해주세요.
단순 콘솔 로그 출력만으로는 관측 연결로 볼 수 없습니다.

비용 최적화는 **실제 비용 감소와 품질·목표 달성 유지**를 근거로 확인했을 때 완료로 봅니다.
기존 권한과 승인 같은 안전 통제도 그대로 유지하세요.
반복 한도를 낮춰 미완료 상태로 조기 종료되거나 출력 제한으로 답변이나 도구 호출이 손상되면 절감으로 인정하지 않습니다.
캐시 생성과 실패, 재시도, 분류 비용을 빼고 계산한 경우도 마찬가지입니다.
첫 시도에 비용이 줄지 않았다면 시도 결과와 원인을 기록한 뒤 다른 방법으로 다시 시도해 실제 절감 결과를 만들어주세요.

- [LangSmith · Tracing 시작하기](https://docs.langchain.com/langsmith/observability-quickstart)
- [LangSmith · Custom instrumentation](https://docs.langchain.com/langsmith/annotate-code)
- [Arize Phoenix · Tracing integrations](https://arize.com/docs/phoenix/tracing/integrations-tracing)
- [Anthropic · Effort](https://platform.claude.com/docs/en/build-with-claude/effort)
- [Anthropic · Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)

## 3. 검증

1. **연동 확인** — 변경 후 Agent가 실제 모델과 공개 API를 직접 호출해 목표를 달성한 사례를 1건 이상 남깁니다.
2. **전후 비교** — 같은 목적의 요청 세트 **최소 3건 이상**으로 기준선과 변경 후 Agent를 비교합니다. Prompt Caching이나 결과 캐시를 적용했다면 최초 실행의 미적중·생성 비용과 반복 실행의 적중 비용을 모두 합산해 계산합니다.

비교에는 같은 요청, 초기 상태, 판정 기준을 사용하고 변경한 코드와 설정을 기록합니다.
외부 API 응답이 달라지는 변수를 통제하려면 저장한 응답(fixture)으로 비교할 수 있습니다. 실제 공개 API 연동 결과와는 구분해 표시하세요.

실행마다 요청 목록과 실행 수를 적고 요청별 목표 달성 여부와 품질 판정 근거를 남깁니다.
모델 호출 수와 Tool 호출 수, 소요 시간과 함께 입력, 출력, 캐시 토큰 사용량도 기록해주세요.
변경 전후 금액과 절감액 또는 절감률에는 적용한 단가 기준과 계산 근거를 밝힙니다. 추정액과 청구 금액도 구분합니다.
실패나 재시도, 캐시 생성 같은 부대 비용과 측정에 포함한 비용 범위도 함께 적어주세요.

품질 판정에서는 자신이 정한 기준에 따라 사람 판정이나 간단한 코드 검증을 기본으로 사용합니다.
관측 도구의 Score·Eval 기능이나 LLM-as-a-Judge 연동은 선택입니다.
여러 변경을 함께 적용했다면 전체 효과로 보고하고 개별 방법의 기여로 단정하지 마세요.

## 4. 제출과 발표

`week-07/{github-id}/`에 다음 세 가지를 넣어 **PR 하나**로 제출합니다. 언어·모델·프레임워크는 자유이며 AI 도구도 활용할 수 있습니다.

- **README.md**: 조사한 네 가지, Agent 목적과 측정 기준·허용 범위, 선택한 관측 도구와 계측 범위, 적용한 비용 최적화 방법과 코드 위치, 설치·실행 방법과 환경변수 이름
- **실행 코드 또는 노트북**: 기준선과 변경 후 Agent, 관측 연결 코드, 비교 입력과 실행 방법
- **results.md**: 기준선 Trace 해석(사실과 추정 구분), 연동 확인 결과, 전후 비교표, 비용 계산 근거, Trace 캡처 또는 내보내기 파일 연결, 새 구성 채택 판단과 한계. 노트북에 모두 있다면 해당 위치를 안내해도 됩니다.

인증키와 `.env`, 개인정보는 제출하지 말고 Trace 캡처와 내보내기 파일에서도 민감정보를 제거해주세요.
기존 안전장치와 외부 서비스 보호 조건도 해제하지 않습니다.
별도 관측 플랫폼 구축, 대규모 평가 자동화 파이프라인, 자체 GPU 서빙, UI와 클라우드 배포는 요구하지 않습니다.

다음 수업에서는 **5분 이내**로 관측 Trace에서 확인한 비용, 지연, 실패 병목 지점을 설명해주세요. 적용한 비용 최적화의 전후 비교 결과와 비용, 품질, 속도 변화, 채택 판단도 함께 보여주세요.

- [GitHub Fork와 PR 제출 가이드](https://github.com/bjc1102/ai-agent-repo2/blob/main/docs/submission-guide.md)
