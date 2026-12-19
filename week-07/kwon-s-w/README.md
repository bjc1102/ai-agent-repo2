# 7주차 · 경매 권리 검토 Agent 관측과 비용 최적화

아파트·빌라 경매의 매수 적합성을 판단하는 데 필요한 매각 범위, 인수 권리, 점유, 추가 부담을 문서와 법령으로 검토합니다. 입력 문서가 뒷받침하는 사실과 입찰 전에 더 확인할 사항을 보고서에 표시합니다.

| 먼저 볼 자료 | 확인할 내용 |
| --- | --- |
| [비용·품질 전후 비교](results.md) | 같은 질문 3건으로 평가한 12월 13일 기준선과 12월 17일 개선판. 완료 2→3건, 반려 5→1회, Gemini 유료 단가 환산액 58.2% 감소. |
| [대표 Phoenix Trace](trace-guide.md) | 후속 점유 검토에서 보고서가 반려되자 모델이 민사집행법 제91조를 추가 조회한 흐름. |
| [실제 보증금 인수 검토](quality-example.md) | 후속 개발에서 문서 발췌와 법령이 잔액 인수 가능성, 실제 인수액 미확인이라는 판단에 어떻게 이어졌는지 보여주는 사례. |

[환경 설정과 실행](#실행)

## 조사 문항 답안

### 1. Trace, Span, Session은 어떻게 다른가?

Trace는 요청 한 번의 전체 실행 경로입니다. Span은 그 안에서 시작과 끝이 있는 개별 작업으로, 모델 호출이나 문서 읽기, 법제처 요청에 해당합니다. 여러 요청을 같은 Session ID로 연결하면 후속 질문까지 이어 볼 수 있습니다. 이 Agent에서 `auction.review`가 루트이고, 모델 호출과 Tool 실행은 그 아래에 기록됩니다. 법제처 HTTP 요청은 법령 Tool의 하위 Span입니다. 후속 질문의 `session.recall`은 이전 검토를 불러왔는지 보여줍니다. [Phoenix Trace 구조](https://arize.com/docs/phoenix/tracing/concepts-tracing/how-tracing-works) · [OpenTelemetry의 Trace·Span·Session](https://arize.com/resources/opentelemetry-otel-concepts-span-trace-session/)

### 2. 관측과 평가는 각각 무엇을 확인하나?

관측은 어떤 입력으로 어디를 읽었고 어떤 Tool이 실패했는지 보여줍니다. 평가는 목표에 맞는 결과인지 판단합니다. 예를 들어 Trace에서 보고서 제출이 성공하고 두 문서의 인용을 확인해도, 그 인용이 매각 지분 결론을 뒷받침하는지는 별도 검토가 필요합니다. 세 질문을 같은 조건에서 실행하고 페이지와 발췌 ID, 실제 법령 응답을 근거로 결과를 판정했습니다. [Agent 평가 설계](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)

### 3. 어떤 항목을 기록하고, 개선 지점을 어떻게 고르나?

Phoenix를 선택했습니다. 로컬에서 OpenTelemetry로 Gemini 호출, Tool, 실패를 연결해 확인할 수 있고 별도의 SaaS 계정 없이 실행 기록을 검토할 수 있습니다. Span의 시작·종료 시각, Trace ID, 부모 Span 연결은 OpenTelemetry가 생성합니다. 이 Agent는 Gemini를 HTTP로 직접 호출하므로 모델 토큰·HTTP 상태·종료 상태를 응답에서 읽어 계측했습니다. 문서 쪽과 발췌 ID, 세션 재사용, 보고서 검증 결과는 커스텀 Span 속성으로 기록했습니다. 각 모델 입력에 다시 보낸 Tool 결과 ID는 실행 JSON에 남깁니다. 비용은 토큰과 호출별 상태로 확인하고, 품질은 인용과 결론을 대조합니다. 기준선의 점유·보증금 질문은 두 번 반려된 뒤 출력 상한으로 끝났습니다. 이에 따라 반복 제출과 출력 제한, 근거 검증을 개선 대상으로 잡았습니다. [Agent Tool과 토큰 효율](https://www.anthropic.com/research/writing-tools-for-agents)

### 4. 호출·토큰·캐싱 비용은 어떻게 줄이고 검증하나?

반복 제출을 줄이고, 문서 전체를 넘기는 대신 근거를 페이지 단위로 제공하며, 간결한 반환 형식을 사용하면 토큰과 호출 수를 줄일 수 있습니다. 캐싱은 같은 프롬프트 앞부분의 재사용에 유리합니다. 수정된 접두사, 캐시 만료, 짧은 입력은 적중에 영향을 주고 명시적으로 저장한 캐시는 저장 비용도 고려해야 합니다. 결과 캐시는 같은 결과를 재사용할 수 있는 요청에서 유효합니다. 경매 문서나 시행 법령이 바뀌면 문서 지문과 조회 시점을 확인해 무효화하고, 사용자 경계와 만료를 적용해야 합니다. 입력과 Tool 결과는 필요한 페이지·발췌로 줄일 수 있으나 근거가 빠져 재조회하면 비용이 다시 늘어납니다. 저렴한 모델로 교체하거나 질문에 따라 라우팅할 때는 분류 자체의 비용과 어려운 요청의 승격·재시도를 합산해야 합니다. 이번 비교는 모델이 보고한 입력·캐시·출력 토큰을 각각 합산하고, 처음 실행에서 끝내지 못한 호출의 토큰도 포함했습니다. [Gemini Context Caching](https://ai.google.dev/gemini-api/docs/caching) · [Gemini 가격표](https://aistudio.google.com/docs/pricing#gemini-3.1-flash-lite) · [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) · [다층 캐시 설계](https://learn.microsoft.com/en-us/azure/well-architected/ai/application-design#implement-multi-layer-caching-strategies)

추가 조사 질문. 같은 근거 판단을 유지하면서 문서 세 건의 읽기를 한 모델 턴으로 묶도록 안내하면, 매각 범위 질문의 호출 수와 응답 시간이 안정적으로 줄어드는가?

## 실제로 적용한 최적화

비용 비교의 개선판에서는 보고서 작성량과 같은 오류로 다시 제출하는 횟수를 줄이는 데 집중했습니다.

| 변경 | 적용 방식 | 코드 위치 |
| --- | --- | --- |
| 보고서와 인용 형식 간소화 | 네 단계 검토표에서 사실·영향·다음 증빙을 각각 1~2문장으로 작성하도록 제한했습니다. 매각 대상 행의 명세서·감정평가서 인용을 문서 유형별 필드로 구분하고, 읽은 쪽의 발췌 ID를 사용합니다. | [보고서 작성 지침](after/document_review.py#L62) · [보고서 스키마](after/analysis_agent.py#L160) |
| 반려 사유를 한 응답에 전달 | `submit_report`가 검토표와 최종 의견을 검사하고, 발견한 문제를 필드별 `issues`에 모아 돌려줍니다. 모델은 한 번의 재제출에서 여러 문제를 고칠 수 있습니다. | [보고서 검사](after/analysis_agent.py#L511) · [반려 응답 반환](after/analysis_agent.py#L902) |

같은 Gemini 3.1 Flash-Lite를 사용했고, 모델 턴 한도 24와 공유 실행 한도 64를 유지했습니다. 기준선에서 관측된 `MAX_TOKENS` 종료를 줄이기 위해 출력 상한을 6,500에서 65,536으로 높였습니다. 이는 완료를 위한 설정 변경입니다. 비용은 실제 사용 토큰과 재호출을 합산해 비교했으며, 관측된 절감률은 여러 변경을 함께 적용한 결과입니다. [모델 출력 상한](after/analysis_agent.py#L46) · [전후 비교와 비용 계산](results.md)

## 실행

비용 비교에 실제 사용한 소스는 `baseline/`과 `after/`에 있습니다. 해당 버전의 비식별 실행 6건과 Phoenix Trace는 `runs/baseline/`과 `runs/after/`에 있습니다. 12월 18일의 실전 사례는 `runs/quality-example/`에서 확인할 수 있습니다. 두 실행에서 같은 감정평가서·현황조사서·매각물건명세서를 사용했고, 후속 검토에는 같은 완료 보고서를 사용했습니다. 재실행에 필요한 `--collection`은 `manifest.json` 및 PDF가 있는 작업 폴더이고 `--prior-report`는 같은 물건에 대한 완료 분석 JSON입니다. 공개 제출본에는 원본 PDF와 이전 분석 JSON을 담지 않았습니다. 검토 가능한 문서 폴더와 완료 보고서를 준비하거나, 동봉된 Trace와 실행 JSON으로 결과를 확인할 수 있습니다.

Python 3.12로 검증했습니다. `baseline` 또는 `after` 폴더에서 아래를 실행한 뒤 Phoenix 서버를 켭니다. Phoenix가 실행 중이면 두 버전을 같은 서버의 서로 다른 프로젝트에서 실행할 수 있습니다.

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements-observability.txt
.\start_phoenix.ps1
```

별도 PowerShell에서 해당 코드 폴더로 이동합니다. `.env`를 로컬에 두거나 `AUCTION_ENV_FILE`로 경로를 지정하고, `GEMINI_API_KEY`와 `LAW_API_OC`를 설정합니다. `your-version`은 `week07-before` 또는 `week07-after`로 바꿉니다.

```powershell
& .\.venv\Scripts\python.exe -X utf8 run_phoenix_baseline.py --request-set law --project your-version --collection '<문서 폴더>' --prior-report '<이전 분석 JSON>' --send-to-gemini
```

출력된 실행 경로를 `run-dir` 대신 사용하면 Phoenix에서 내보낸 Trace가 실행 폴더에 저장되고 로컬 JSON과 대조됩니다.

```powershell
& .\.venv\Scripts\python.exe -X utf8 export_phoenix_baseline.py '<run-dir>'
```

법제처 Tool은 조문 이름과 번호로 현행 법령 목록을 검색한 뒤 본문을 조회합니다. 법제처 API 신청과 사용 방법은 공식 가이드를 참고하세요. [국가법령정보 공동활용 가이드](https://open.law.go.kr/LSO/openApi/guideList.do) · [Gemini API 키 설정](https://ai.google.dev/gemini-api/docs/api-key)

개선판의 회귀 테스트는 `after/`에서 실행할 수 있습니다.

```powershell
& .\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s . -p 'test*.py'
```

