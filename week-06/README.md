# Agent Harness 구성 과제

5주차에 만든 AI Agent에 필요한 Harness를 설계하고 구축하세요. 같은 요청을 변경 전후로 실행한 기록으로 의도한 동작과 제한이 적용됐는지 보여주세요.

## 1. Harness 조사

Harness는 모델, Instructions, Tool, 상태와 실행 환경을 연결하고 실행·권한·실패를 관리하는 구조입니다. 이번 과제에서는 Harness의 기능을 다섯 묶음으로 나눠 봅니다.

| 묶음 | 포함하는 기능 | 해결하려는 문제 |
|---|---|---|
| 연결과 접근 관리 | 모델·Tool 연결, 인증, 권한 | 연결 방식과 자격 증명이 흩어지면 관리가 어렵고 허용하지 않은 모델이나 Tool에 접근할 수 있습니다. |
| 작업 맥락과 기억 | Context, Session State, Memory | 앞 단계의 결과를 잊거나, 이전 작업과 다른 사용자의 정보가 섞일 수 있습니다. |
| 도구 실행 환경 | Code Interpreter, Sandbox, 파일, 네트워크 | 실행한 코드가 무관한 파일이나 외부 서비스에 영향을 줄 수 있습니다. |
| 실행 통제 | 사용자 승인, 재시도, 중단, 실행 한도 | 요청 의도를 넘어 실행하거나, 일시 오류로 작업이 끊기거나, 실패가 끝없이 반복될 수도 있습니다. |
| 관찰과 검증 | 호출, 결과, 오류, 종료 이유 기록 | 최종 답변만으로는 실제 수행과 통제 적용 여부를 알기 어렵습니다. |

아래 자료를 읽고 세 가지를 정리해주세요. 궁금한 점은 질문으로 남겨주세요.

1. Harness의 정의를 자신의 말로 정리합니다.
2. 다섯 묶음마다 Claude Code, Codex, OpenAI Agents SDK 같은 실제 Harness에서 사례를 하나씩 찾아 설명합니다.
3. 다섯 묶음에 들어가지 않는 요소를 찾았다면 따로 적습니다.

- [Stanford CS329Z 5강 · Frameworks & Orchestration](https://youtu.be/q0Q-Hy8TTps)
- [Stanford CS329Z 6강 · Agent Design Patterns & Scaffolds](https://youtu.be/JC_pLC5EX_w)
- [Stanford CS329Z 7강 · Agent Memory Architectures](https://youtu.be/qh5tP6PBZ6U)
- [Stanford CS329Z 17강 · Agent Safety & Guardrails](https://web.stanford.edu/class/cs329z/slides/lecture17.pdf)
- [Microsoft Agent Framework · Harness](https://learn.microsoft.com/en-us/agent-framework/agents/harness)
- [Google Cloud · What is an agent harness?](https://cloud.google.com/discover/agent-harness)
- [Anthropic · Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
- [Claude Code · How Claude Code works](https://code.claude.com/docs/en/how-claude-code-works)
- [Codex · Agent approvals & security](https://learn.chatgpt.com/docs/agent-approvals-security)
- [AWS · AgentCore Harness](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness.html)
- [What makes a harness a harness](https://arxiv.org/pdf/2606.10106)

## 2. 설계와 구축

1. 5주차 Agent를 쓰거나 새로 만듭니다. 새로 만든 Agent도 모델이 Tool 결과를 보고 다음 행동을 고르고 실제 외부 API에 연결되어야 합니다.
2. 이번 과제에서 추가할 기능을 구현하기 전에 Agent를 실행합니다. 이때의 코드와 실행 기록을 비교 기준선으로 보관합니다.
3. 목표, 모델 호출과 Tool 실행 위치, 유지할 상태, Tool이 접근하는 데이터와 외부 서비스, 예상 오류와 멈춰야 할 조건을 적습니다. 다섯 묶음마다 필요 여부와 이유를 표로 정리합니다.
4. 관찰과 검증을 제외한 네 묶음 중 **서로 다른 묶음 2개 이상**을 골라 각 묶음의 기능을 1개 이상 구현합니다.

| 묶음 | 기능 예 | 정상 조건 예 | 통제가 작동해야 하는 조건 예 |
|---|---|---|---|
| 연결과 접근 관리 | 모델·API 키를 Proxy로 중개, 사용자별 Tool 허용 목록 | 허용한 Tool이나 모델로 해결되는 요청 | 허용하지 않은 Tool이나 키로 접근하는 요청 |
| 작업 맥락과 기억 | 사용자별 Session State, 다음 실행에 쓸 Memory | 저장한 조건을 쓰는 다음 요청 | 다른 사용자나 다른 세션의 요청 |
| 도구 실행 환경 | API 응답 집계용 코드 실행, 파일·네트워크 접근 제한 | 허용한 파일 처리 | 범위 밖 파일이나 네트워크 접근 |
| 실행 통제 | 사용자 승인, 재시도, 중단, Agent 전체 실행 한도 | 정상 응답, 승인 | 일시 오류, 지속 오류, 한도 도달, 거부 |

기능이 코드나 실행 환경에서 동작해야 구현으로 인정합니다. 5주차의 `max_turns` 설정만 둔 경우, Instructions 문장만 고친 경우, SDK 기본값을 그대로 쓴 경우는 인정하지 않습니다. SDK 기능을 직접 설정해 쓰는 것은 가능합니다.
모델의 Tool·입력 선택은 그대로 둡니다. 코드 실행을 추가하면 접근 범위를 제한하고 상태를 저장하면 다음 입력이나 재개에 사용합니다. 재시도를 추가하면 재시도와 모델의 추가 Tool 요청을 Agent 전체 실행 한도에 함께 반영하고 종료 이유를 남깁니다.

- [OpenAI Agents SDK · 실행 한도와 오류 처리](https://openai.github.io/openai-agents-python/ko/running_agents/) · [사용자 승인](https://openai.github.io/openai-agents-python/ko/human_in_the_loop/) · [Session](https://openai.github.io/openai-agents-python/ko/sessions/)

## 3. 검증

모든 검증은 실제 모델과 공개 API에 연결한 Agent로 진행합니다.

1. **연동 확인** — 변경 후 Agent가 정상 요청에서 공개 API를 직접 호출하고 목표를 달성한 사례를 1건 이상 남깁니다.
2. **전후 비교** — 구현한 기능마다 정상 조건과 통제가 작동해야 하는 조건을 각각 1건 이상 정합니다. 승인 거부나 실행 한도 도달처럼 직접 재현할 수 있는 조건을 고릅니다. 같은 요청·모델·초기 상태로 기준선과 변경 후 Agent를 조건마다 1회씩 실행합니다.

실행마다 시나리오와 기대한 동작, 모델 호출 수, Tool 요청과 입력, 실행 결과나 오류, 재시도·승인·차단 여부, 상태 변화와 종료 이유를 남깁니다. API를 호출하면 호출 시각과 소요 시간을 적고, 응답을 받으면 상태 코드도 적습니다. 호출 전에 통제가 작동했다면 `승인 거부 → 해당 API 호출 0회`처럼 차단 사유와 실제 호출 횟수를 남깁니다.
사람이 목표 달성 여부와 통제 동작을 각각 판정합니다. 한도로 멈춘 실행은 목표 미달성으로 기록합니다. 여러 기능을 함께 바꿨거나 API 응답이 달라져 결과에 영향을 줬다면 그 차이를 기록합니다. 이 경우 기능 하나만의 효과로 단정할 수 없습니다.

## 4. 제출과 발표

`week-06/{github-id}/`에 다음 세 가지를 넣어 **PR 하나**로 제출합니다. 언어·모델·프레임워크는 자유이며 AI 도구도 활용할 수 있습니다.

- **README.md**: 조사한 세 가지, 실행 조건과 다섯 묶음 판단표, 고른 묶음과 이유, 구현한 기능과 코드 위치, 설치·실행 방법과 환경변수 이름
- **실행 코드 또는 노트북**: 기준선과 변경 후 Agent, 각각의 실행 방법
- **results.md**: 연동 확인 결과, 전후 비교표와 실행 기록. 노트북에 모두 있다면 해당 위치를 안내해도 됩니다.

인증키·`.env`·개인정보는 제출하지 않습니다. 외부 상태를 바꾸는 기능은 본인의 테스트 환경과 데이터로 검증합니다. 실제 서비스의 안전장치는 해제하지 않습니다. 실제 결제·데이터 삭제·타인에게 메시지 보내기는 제외합니다.
별도 UI, 클라우드 배포, Multi-Agent, 관측 플랫폼과 비용 최적화는 요구하지 않습니다. 코드와 실행 기록은 다음 주차에 이어 사용합니다.

다음 수업에서 **5분 이내**로 고른 두 묶음과 이유를 설명하고 대표 전후 비교 한 건으로 통제가 적용된 지점을 보여주세요.

- [GitHub Fork와 PR 제출 가이드](https://github.com/bjc1102/ai-agent-repo2/blob/main/docs/submission-guide.md)
