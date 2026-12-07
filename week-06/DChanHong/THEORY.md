## 1. 하네스란 무엇인가?

하네스는 에이전트가 사용자의 목적에 맞게 동작하도록 만든 ‘동작 설계서’이며, 그 설계를 실제 실행에 적용하는 역할을 합니다. 에이전트가 사용할 수 있는 도구와 각 도구가 접근할 수 있는 범위를 정하고, 모델이 도구 사용을 요청하면 그 범위 안에서 실행한 뒤 결과를 모델에 돌려줍니다.

예를 들어 사용자가 공모주의 기관 반응을 물으면, 모델은 해당 종목의 증권신고서에서 수요예측 결과를 찾기로 판단합니다. 하네스가 검색 도구를 실행해 관련 내용을 돌려주면, 모델은 기관 참여 건수나 경쟁률을 근거로 답변할지, 자료를 더 찾아볼지 결정합니다. 이때 검색 요청이 반복되면 하네스는 미리 정한 호출 한도에서 실행을 멈춥니다.

## 2. 실제 에이전트 하네스의 다섯 가지 기능과 사례

**[ 연결과 접근 관리 ]**

Claude Code에 GitHub MCP 서버를 연결하면 “이 저장소의 열린 이슈를 보여줘”라고 요청할 수 있으며, 연결된 깃허브 계정의 권한에 따라 제한 될 수 있습니다.

[Claude Code 공식 문서 · GitHub 연결 사례](https://code.claude.com/docs/en/mcp#example-connect-to-github-for-code-reviews)

**[ 작업 맥락과 기억 ]**

OpenAI Agents SDK에서 SQLiteSession을 사용하면 대화 기록이 세션별로 저장됩니다. 같은 세션에서 후속 질문을 보내면 SDK가 이전 대화 기록을 새 질문과 함께 모델에 전달해 대화의 맥락을 이어갈 수 있습니다.

[OpenAI Agents SDK 공식 문서 · 세션](https://openai.github.io/openai-agents-python/ko/sessions/)

**[ 도구 실행 환경 ]**

Claude Code에서 샌드박스를 켜면 셸 명령어가 수정할 수 있는 폴더와 접속할 수 있는 도메인을 정할 수 있습니다. 예를 들어 테스트 명령은 프로젝트 파일을 수정할 수 있지만, 쓰기가 허용되지 않은 폴더에 결과를 저장하려 하면 차단됩니다.

[Claude Code 공식 문서 · 샌드박스](https://code.claude.com/docs/en/sandboxing)

**[ 실행 통제 ]**

OpenAI Agents SDK에서 이메일 발송 도구에 사용자 승인이 필요하도록 설정하면, 모델이 발송을 요청해도 SDK는 도구를 실행하기 전에 멈춥니다. 사용자가 승인하면 이메일을 보내고, 거부하면 해당 발송 요청을 건너뜁니다.

[OpenAI Agents SDK 공식 문서 · 사용자 승인](https://openai.github.io/openai-agents-python/ko/human_in_the_loop/)

**[ 관찰과 검증 ]**

OpenAI Agents SDK는 한 번의 실행에서 모델과 도구가 호출된 순서와 각 호출의 시작·종료 시각을 기록합니다. 예를 들어 에이전트가 “검색했습니다”라고 답했을 때, 실행 기록을 열어 검색 도구를 실제로 몇 번 호출했는지 확인할 수 있습니다.

[OpenAI Agents SDK 공식 문서 · 트레이싱](https://openai.github.io/openai-agents-python/ko/tracing/)

## 3. 다섯 묶음에 들어가지 않는 요소가 있었나요?

이번에 조사한 사례에서는 다섯 묶음에 포함되지 않는 요소를 따로 찾지 못했습니다.
