# 대표 Phoenix Trace와 Agent 입력 확인 방법

대표 실행은 후속 점유 검토입니다. 이전 세션 요약이 입력에 포함됐고, 모델이 현황조사서를 다시 읽었습니다. 첫 보고서가 반려되자 모델이 추가 법령 조회를 선택했고, 두 번째 보고서가 통과했습니다.

## 1. Phoenix에서 실행 흐름 보기

[로컬 Phoenix 프로젝트](http://127.0.0.1:6006/projects/UHJvamVjdDo0/traces)를 열고 `auction-rights-week07-scope` 프로젝트에서 다음 Trace ID를 찾습니다. 로컬 서버의 실행 데이터가 없는 환경에서는 함께 저장한 [개선판 Phoenix Trace JSON](runs/after/phoenix-traces.json)에서 `follow-up`을 엽니다.

```text
개선판 follow-up  67404fbff25e4031e2e3ec45bfcf5c2e
기준선 follow-up  9abc151d57855053fd898f77eb3c9ac4
```

| 순서 | Phoenix Span | 실제 실행 |
| --- | --- | --- |
| 준비 | `documents.prepare`, `session.recall` | 문서 3건 준비. 이전 요약은 `memory_lookup=hit`, `memory_reason=unchanged_documents`. |
| 모델 호출 1 | `gemini.generate_content` | 제3조 조회와 명세서 1쪽·현황조사서 2쪽·감정평가서 2쪽 열람을 요청. |
| Tool #1–#4 | `lookup_law_article`, `read_page` × 3 | 제3조 응답의 출처 ID와 문서 쪽별 발췌 ID를 반환. 법령 조회 아래 HTTP Span 두 개가 200을 기록. |
| 모델 호출 2 → Tool #5 | `gemini.generate_content` → `submit_report` | 첫 제출 반려. 권리 행에 매각 후 소멸 원칙을 적었으나 민사집행법 제91조 출처가 부족했음. Phoenix에는 `rejection_reason=invalid_citation`, 실행 JSON에는 구체적인 반려 메시지가 있음. |
| 모델 호출 3 → Tool #6 | `gemini.generate_content` → `lookup_law_article` | 모델이 제91조 조회를 선택. 법제처 HTTP 두 번 모두 200, 출처 ID `law-009290-009100`. |
| 모델 호출 4 → Tool #7 | `gemini.generate_content` → `submit_report` | 두 번째 제출 통과. 최신 등기와 실제 인도·주민등록 자료 부족으로 권리·점유 판단 보류. |
| 종료 | `auction.review` | `run_state=complete`. 모델 4회, Tool 7회, 11.78초. |

JSON의 `spans`에서 `parent_id`와 `context.span_id`를 맞추면 계층을 복원할 수 있습니다. 같은 모델 턴의 병렬 Tool은 시작 시각 정렬과 기록 순서가 다를 수 있습니다. 모델의 호출 선택 순서와 응답 전달은 `run.json`을 기준으로 보세요. [개선판 실행 JSON](runs/after/follow-up/run.json) · [기준선 Trace JSON](runs/baseline/phoenix-traces.json)

## 2. 모델이 본 것과 최종적으로 인용한 것 확인하기

| 확인하려는 내용 | `run.json`에서 볼 곳 | 대표 실행의 예 |
| --- | --- | --- |
| 사용자가 준 질문·시작 문서·세션 요약 사용 여부 | `request`, `documents`, `session_memory` | 이번 질문은 지난번 점유 검토를 이어 달라는 요청이었고 이전 요약이 불러와짐. |
| 모델이 고른 Tool과 입력 | `tool_calls[].tool`, `input`, `model_call` | Tool #3은 `read_page(document_id="status_report-1", page=2, part=1)`. |
| Tool이 돌려준 결과 | 같은 항목의 `result` | Tool #3의 결과에 발췌 ID `1-1`이 포함됨. Tool #6은 제91조 출처 ID와 HTTP 결과를 반환. |
| 후속 모델 호출에 실제로 전달한 결과 | `model_responses[].tool_results_in_input` | 호출 2는 Tool #1–#4, 호출 3은 여기에 반려 결과 #5까지, 호출 4는 제91조 결과 #6까지 전달받음. 기준선은 이 필드 추가 전이라 Tool 기록의 `model_call`과 다음 모델 턴을 대조. |
| 보고서에서 결론에 붙인 근거 | `report.document_checks.*.evidence`, `report.assessment.evidence`, 각 행의 `external_ids` | 점유 행은 `status_report-1` 2쪽 `1-1`을 인용. 출처 ID는 `external_sources`에서 조문명과 공식 URL로 확인. |

Agent 코드에서 고정으로 보내는 내용은 `analysis_agent.py`의 Tool 스키마와 `document_review.py`의 Instructions를 보세요. 사용자가 입력한 질문에 문서 목록과 해당하는 이전 요약을 추가하고, 선택된 페이지의 발췌와 법령 결과를 후속 턴에 전달합니다. 제출 JSON은 모델 응답의 내부 추론 없이 **전달된 결과 ID와 최종 인용**을 대조하는 용도입니다. 원문 인용이 결론을 지지하는지는 문서의 해당 페이지나 [사람 판정표](results.md)에서 확인합니다. 공개 제출에는 입력 PDF, 개인정보와 인증키를 제외했습니다.

## 3. 두 프로젝트의 실행별 Trace ID

| 사례 | 기준선 `auction-rights-week07` | 개선판 `auction-rights-week07-scope` |
| --- | --- | --- |
| 매각 범위 | `5625e6641dc5240e46165661596aec2c` | `8d970f7bb004df4794c8e76708a02ced` |
| 점유·보증금 | `de6bc5c18fca8f8925c7c96f24ac7bb1` | `7472353650921a690022223cf506694b` |
| 점유 후속 검토 | `9abc151d57855053fd898f77eb3c9ac4` | `67404fbff25e4031e2e3ec45bfcf5c2e` |

