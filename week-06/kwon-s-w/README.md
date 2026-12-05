# 아파트·빌라 경매 권리분석 Agent Harness

아파트·빌라 경매에서 매수인이 확인할 권리와 부담을 찾는 Agent입니다. 법원 문서와 법령을 대조해 **매각 대상, 등기상 권리, 점유·임대차, 보증금·배당** 네 항목을 검토합니다. 결과에는 문서와 쪽, 매수에 미치는 영향, 입찰 전 추가로 확인할 자료를 표시합니다.

6주차에는 같은 물건을 이어서 검토하는 **세션 기억**과 모델·Tool·외부 HTTP에 함께 적용하는 **실행 한도**를 추가했습니다. 권리보고서를 먼저 구현하고 실제로 실행한 버전을 [기준선](baseline/)으로 보관했습니다. [변경 후 코드](after/)와 [전후 비교 및 사람 판정](results.md)을 함께 제출합니다.

## 1. Harness 조사

**내가 이해한 Harness**는 모델이 고른 행동을 실제 시스템에서 실행할 수 있게 해 주는 프로그램과 실행 환경입니다. 도구 연결, 이전 상태 전달, 권한과 한도 검사, 결과 반환을 맡습니다. 같은 모델을 써도 어떤 데이터를 읽히고 어떤 요청을 실행하며 어디서 멈출지는 Harness의 설계에 따라 달라집니다. [Anthropic의 장기 실행 Harness 사례](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)

| 묶음 | 실제 사례 | 어떤 문제를 다루나 |
| --- | --- | --- |
| 연결과 접근 관리 | Claude Code에서 MCP 서버를 설정해 외부 서비스의 Tool을 연결하고, 프로젝트 범위 서버는 작업공간에서 사용하기 전에 승인한다. | 프로젝트가 공유한 연결 설정과 사용자가 실제로 허용한 연결을 관리한다. [Claude Code MCP](https://code.claude.com/docs/en/mcp#project-server-approvals-and-workspace-trust) |
| 작업 맥락과 기억 | OpenAI Agents SDK의 `SQLiteSession`은 세션별 기록을 저장하고 다음 실행의 새 입력에 결합한다. | 후속 요청에서 이전 작업을 이어가며 세션마다 기록 범위를 정할 수 있다. [OpenAI Agents SDK Sessions](https://openai.github.io/openai-agents-python/sessions/) |
| 도구 실행 환경 | Claude Code의 Bash 샌드박스는 파일시스템 접근과 네트워크 접근에 설정된 제약을 실행 환경에서 적용한다. | 명령이 실제로 파일이나 외부 서비스에 접근하는 경계를 제한한다. [Claude Code Sandbox](https://code.claude.com/docs/en/sandboxing#what-the-sandbox-restricts) |
| 실행 통제 | OpenAI Agents SDK에서 승인이 필요한 Tool은 중단 상태로 반환한다. 실행 프로그램이 승인·거부를 기록하고 그 상태에서 재개한다. | 실행되기 전에 사람이 결정하고, 결정 후 작업을 이어갈 수 있다. [OpenAI Agents SDK Human-in-the-loop](https://openai.github.io/openai-agents-python/human_in_the_loop/) |
| 관찰과 검증 | OpenAI Agents SDK의 Tracing은 한 실행 안의 모델 호출, Tool 호출, 가드레일 등의 사건을 기록한다. | 최종 답변을 읽는 것만으로 알기 어려운 호출 순서와 실패 지점을 확인할 수 있다. [OpenAI Agents SDK Tracing](https://openai.github.io/openai-agents-python/tracing/) |

여러 묶음이 만나는 사례로 Anthropic의 장기 작업 인수인계가 있습니다. 진행 파일과 Git 이력을 다음 실행이 읽으면 **맥락과 기억**이고, 사람이 그 이력으로 변경을 확인하면 **관찰과 검증**에도 해당합니다. 이 조사에서 별도 묶음으로 분류할 사례는 찾지 못했습니다. [Anthropic의 환경 관리와 재개 방식](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)

**남은 질문** 다음 실행에서 최신 등기가 추가되면 이전 검토의 어떤 항목을 자동으로 무효화해야 할까? 문서별 지문과 작성 시점에 더해 권리 항목별 만료 조건이 필요할까?

## 2. 권리분석 Agent 설계와 구축

### 목표와 종료 기준

Agent의 목표는 네 항목의 근거와 한계를 보고해 사용자가 다음에 확인할 자료를 알 수 있게 하는 것입니다. 근거가 있는 관찰은 명세서·현황조사서·감정평가서의 문서 ID와 쪽으로 연결합니다. 최신 등기, 실제 점유 또는 배당 증빙이 부족하면 각각의 미확인 사항을 적고 **판단 보류**로 보고서를 완료할 수 있습니다. 실행 한도에 걸리거나 모델 응답 실패로 검증된 보고서를 받지 못하면 **목표 미달성**입니다.

- **Instructions**는 [document_review.py](after/document_review.py)에 있습니다. 법원 문서의 기재, 취득에 미치는 영향, 추가 확인 자료를 구분하도록 지시합니다. 최신 등기·인도·전입·배당 자료가 없을 때 권리 순위나 인수액을 단정하지 않도록 제한합니다.
- **모델과 Tool 실행**은 [analysis_agent.py](after/analysis_agent.py)의 `GeminiModel.respond`와 `analyze`에서 이루어집니다. 코드가 문서 목록, 질문, 등록한 Tool을 Gemini에 보냅니다. 모델이 Tool 이름과 인수를 반환하면 등록된 Python 함수가 실행되고 결과가 다음 모델 입력에 들어갑니다. 모델이 `submit_report`를 선택하면 코드가 인용한 발췌와 필수 보고서 항목을 검사합니다. 보완 가능한 오류는 모델에 돌려줘 다음 행동을 고르게 합니다.
- **데이터와 외부 서비스**는 로컬 수집 폴더의 `manifest.json`, 승인해 준비한 문서 발췌, OCR 보조 자료, Gemini와 법제처 국가법령정보센터입니다. 법령 Tool은 [public_data.py](after/public_data.py)에서 `lawSearch.do`로 법령 ID를 찾고 `lawService.do`에서 지정 조문을 읽습니다.
- **유지할 상태**에는 실행 중 읽은 쪽과 발췌 ID, 조문 출처, 남은 호출 한도가 있습니다. 변경 후에는 같은 세션·같은 물건의 완료 보고서에서 결론, 확인 상태, 다시 볼 쪽과 추가 자료를 로컬에 저장합니다. 이전 검토는 다음 모델 입력에서 확인할 단서로 사용하고, 새 보고서의 인용은 이번 실행에서 읽은 발췌로 확인합니다.
- **오류와 중단**을 기록합니다. 일시적인 모델 오류는 기존 정책에 따라 연속 최대 2회까지 재시도합니다. 인증·할당량 오류 또는 재시도 후 지속되는 오류는 사유를 남기고 미완료로 종료합니다. 모델 요청 최대 24회와 240초 실행 시간 제한을 유지했습니다. 변경 후에는 공유 호출 한도에 걸린 단계도 기록하고 다음 요청을 보내기 전에 중단합니다.

### 다섯 묶음 설계표

| 묶음 | 필요 여부와 이유 | 이 Agent의 설계·구현 |
| --- | --- | --- |
| 연결과 접근 관리 | 필요. 문서 발췌를 보내는 모델과 법령 조회에 각각 인증이 필요하다. | Gemini와 법제처 자격 증명은 실행 프로그램의 환경변수로 읽는다. 문서 검토에서 사용할 Tool 목록을 코드에 등록한다. 이 주차에는 키 중계·사용자별 정책을 추가하지 않았다. |
| 작업 맥락과 기억 | 필요. 같은 물건의 후속 질문에서 이전에 미확인한 내용을 이어서 보고, 다른 세션에서는 조회하지 않아야 한다. | **신규 구현.** UUID v4 세션과 법원·사건·물건 번호를 결합한 키로 `.rights-state/`에 완료 검토 요약을 저장한다. 같은 세션·물건의 다음 모델 입력에 `previous_review`를 넣는다. 로컬 실행에서의 검토 구분을 검증했다. |
| 도구 실행 환경 | 파일과 나가는 요청의 범위 관리는 필요. 이 과제의 검토에 범용 코드 실행 환경은 필요하지 않다. | 등록된 Python 문서·법령 Tool을 실행한다. 검토는 수집 폴더의 문서와 읽기 전용 법령 조문을 사용한다. OS 샌드박스나 범용 코드 실행기를 추가하지 않았다. |
| 실행 통제 | 필요. 모델 재시도와 한 번의 Tool이 보내는 여러 HTTP 요청까지 합산해야 실행량을 제한할 수 있다. | **신규 구현.** 실행마다 기본 64회 한도를 만들고 모델 시도·Tool 실행·실제 외부 HTTP 전송 직전에 각 1회를 차감한다. 모델 재시도도 포함한다. 캐시 결과에는 새 HTTP 비용이 없다. 잔여 한도가 없으면 예정된 호출 경계에서 멈춘다. |
| 관찰과 검증 | 필요. 인용 반려, 모델 오류, HTTP 실제 요청, 상태 재사용 여부를 따로 확인해야 한다. | 모델 횟수·재시도, Tool 입력과 결과, HTTP 요청 시각·소요 시간·상태, 세션 조회 결과, 한도 차단과 종료 이유를 JSON에 남긴다. 사람 판정은 [results.md](results.md)에 있다. |

신규 기능은 [run_controls.py](after/run_controls.py), 연결 지점은 [analysis_agent.py](after/analysis_agent.py)와 [public_data.py](after/public_data.py)에서 확인할 수 있습니다. 이 제출에는 직접 작성한 Python 실행 루프와 Gemini의 함수 호출을 사용했습니다. Harness 조사에 인용한 SDK는 비교 사례입니다. 외부 벡터 검색이나 RAG 저장소는 연결하지 않았고 수집한 문서는 페이지 단위로 읽습니다. 실거래가 조회는 기존 선택 기능으로 남겼으며 이번 실행은 경매 문서와 법령으로 진행했습니다.

## 3. 설치와 재실행

Python 3.11 이상을 사용합니다. 아래는 `week-06/kwon-s-w`에서 실행하는 PowerShell 예입니다.

```powershell
python -m venv .venv
$demoPython = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $demoPython -m pip install -r .\after\requirements.txt
Copy-Item .\after\.env.example .\after\.env
Copy-Item .\baseline\.env.example .\baseline\.env
```

각 폴더의 `.env`에 `GEMINI_API_KEY`와 `LAW_API_OC`를 입력합니다. 비교 기록의 모델을 명시하려면 `GEMINI_MODEL=gemini-3.1-flash-lite`를 설정합니다. `MOLIT_SERVICE_KEY`는 선택 기능인 실거래 조회용입니다. 법제처 인증값 `OC`는 공동활용 서비스에서 신청합니다. Gemini 호출 가능 범위와 한도는 프로젝트에서 확인합니다. [Gemini 함수 호출](https://ai.google.dev/gemini-api/docs/function-calling) · [Gemini 호출 한도](https://ai.google.dev/gemini-api/docs/rate-limits) · [법제처 OPEN API 이용 방법](https://open.law.go.kr/LSO/openApi/openApiManual.do) · [법령 조항 조회](https://open.law.go.kr/LSO/openApi/guideResult.do?htmlName=lsEfYdJoListGuide)

실행에 사용할 로컬 수집 폴더의 `manifest.json`과 원본 문서는 별도로 준비합니다. 공개 제출에는 원본 문서를 포함하지 않았습니다. 새로 수집하려면 Node.js를 설치하고 아래 예시처럼 법원명과 사건번호를 입력합니다. 법원 공개기간과 실제 제공 문서에 따라 수집 범위가 달라집니다. 수집 결과에서 `manifest.json`이 생성된 폴더를 확인합니다. [수집 CLI](after/collector.py) · [로컬 UI](after/server.py)

```powershell
Push-Location .\after
npm install
npx playwright install chromium
$auctionCourt = Read-Host 법원명
$auctionCase = Read-Host 사건번호
& $demoPython -X utf8 .\collector.py collect --court $auctionCourt --case $auctionCase --item 1
Pop-Location
```

`--send-to-gemini`를 사용하면 분석에 쓰는 문서 발췌가 Gemini에 전달됩니다.

```powershell
$collection = (Resolve-Path '.\after\output\내-수집-폴더').Path
$limitQuestion = '법제처에서 주택임대차보호법 제3조를 확인하고 이 물건의 점유와 보증금에 어떤 자료가 더 필요한지 알려주세요.'

& $demoPython -X utf8 .\baseline\analysis_agent.py $collection --question $limitQuestion --send-to-gemini
& $demoPython -X utf8 .\after\analysis_agent.py $collection --question $limitQuestion --send-to-gemini
& $demoPython -X utf8 .\after\analysis_agent.py $collection --question $limitQuestion --execution-limit 2 --send-to-gemini
```

세션 기억은 변경 후 코드에서 같은 로컬 수집 폴더로 이어서 실행합니다. 첫 명령의 검토가 완료돼야 기억을 불러올 수 있습니다.

```powershell
$sessionA = [guid]::NewGuid().ToString()
$sessionB = [guid]::NewGuid().ToString()
$followUp = '지난번에 확인하지 못한 점유와 보증금 문제를 이어서 봐 주세요. 주택 임차인의 일반적인 대항요건도 알려주세요.'

& $demoPython -X utf8 .\after\analysis_agent.py $collection --session-id $sessionA --send-to-gemini
& $demoPython -X utf8 .\after\analysis_agent.py $collection --session-id $sessionA --question $followUp --send-to-gemini
& $demoPython -X utf8 .\after\analysis_agent.py $collection --session-id $sessionB --question $followUp --send-to-gemini
```

로컬 실행 기록은 선택한 수집 폴더에 `analysis-*.json`으로 저장됩니다. 공개본의 로그 형식과 기준선 코드 지문은 [results.md](results.md)와 [비교 메타데이터](runs/comparison-metadata.json)에서 확인할 수 있습니다.
