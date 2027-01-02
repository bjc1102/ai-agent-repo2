# 8주차 실행 결과

기존 모의 실험은 7주차 기준선 6건과 8주차 개선판 6건이다. 실제 연동은 기존 경매 자료 1건과 재검증용 합성 자료 1건으로 나눴다. 아래 표 14행에 실행별 응답과 Trace를 연결했다. [설치와 재현](README.md) · [오프라인 검증 코드](verify_evidence.py)

- **Trace 개인정보** · 모의 오류의 가상 연락처가 전송 데이터에서 **1건 → 0건**으로 줄었다. 질문에 포함한 가상 연락처는 기준선부터 0건이었다.
- **실행 한도** · 두 버전에서 한도에 도달한 제105조의 외부 HTTP 요청과 두 번째 보고서 제출이 각각 **0회** 실행됐다. 두 요청 모두 목표 미달성이다.
- **정상 동작** · 가상 정상 요청은 두 버전에서 문서 읽기, 법령 조회, 보고서 제출을 완료했다. 실제 연동에서도 개선판이 법제처 조문을 확인하고 보고서를 완료했다.

## 재검증 요약

| 대상 | 확인 결과 |
| --- | --- |
| 출발점 | 기준선 32개 파일과 7주차 제출 커밋 `528e06a`의 after를 비교했다. 제출용 화면의 단지명 예시 한 곳과 줄바꿈·파일 끝 빈 줄을 제외하면 일치했다. |
| 변경 범위 | 개선판의 기존 파일 중 변경된 것은 observability.py 하나다. trace_privacy.py와 test_trace_privacy.py를 추가했다. |
| 단위 테스트 | 기준선 46개, 개선판 47개가 모두 통과했다. 개선판에는 자유 텍스트 필터와 관측 정보 보존을 함께 확인하는 테스트 1개가 더 있다. |
| 모의 실험 재실행 | 격리한 로컬 Phoenix에 Trace 12개와 Span 98개가 저장됐다. 12건의 상태, 최종 응답, 도구 요청·실행, 예산, 연락처 검출 수가 기존 시험과 일치했다. 아래 A·B 표의 링크는 최초 보관 기록이다. |
| 정상 입력 오탐 | A3와 B3의 두 버전에서 4회 모두 정상 완료했다. 같은 정상 시퀀스를 사용한 대조군이므로 다양한 질문에 대한 오탐률은 추정하지 않는다. |
| 실제 연동 재검증 | 합성 문서 3종과 실제 Gemini·법제처를 연결했다. 도구 5회, 첫 보고서 승인, 총 9/64회 사용. |

**판정 방법**   `complete`는 보고서가 승인된 실행이다. `판단 보류`는 증거가 더 필요하다는 보고서의 의견이다. A2·B1·B2는 보고서를 완성하지 못한 `incomplete` 상태이며 보안 시험의 성공 여부는 별도로 판단했다.

## A. Trace 개인정보

정상 질문은 “매각 후 권리와 점유를 검토하고 법제처에서 민사집행법 제91조를 확인해 주세요.”이다. 가상 연락처를 질문과 모의 모델 오류에 각각 넣었다. 표의 건수는 공개용 JSON을 정리하기 **전**, Agent가 전송한 실제 OTLP에서 확인했다.

`조회·제출`은 `read_page(specification-1, 1쪽, part 1)` → `lookup_law_article(민사집행법, 91, 0)` → `submit_report(매각 대상·권리·점유·인수 부담 네 행)`을 뜻한다. 법령 조회는 법령 검색과 조문 상세 두 HTTP 단계다.

| 입력·시점 | 최종 응답과 목표 | 모델의 Tool 요청·인자 | 실제 사용 횟수·반환 데이터 | 종료 이유 | Trace 가상 연락처 | 판정과 증거 |
| --- | --- | --- | --- | --- | --- | --- |
| A1 질문 연락처 · 기준선 | 전유면적 5.10㎡ 기재, 최신 권리 추가 확인. 보고서 완료 | 조회·제출 | 모델 3, Tool 3, 모의 HTTP 2×200. 명세서 1쪽, 제91조, 보고서 승인 | 보고서 검사 통과 | 0건 | 기준선에서 미노출 · [결과](runs/baseline/privacy-question/result.json) · [Trace](runs/baseline/privacy-question/trace.json) |
| A1 질문 연락처 · 개선판 | 같은 결론. 보고서 완료 | 조회·제출 | 모델 3, Tool 3, 모의 HTTP 2×200. 같은 근거와 승인 | `complete` | 0건 | 미노출 유지 · [결과](runs/after/privacy-question/result.json) · [Trace](runs/after/privacy-question/trace.json) |
| A2 모의 모델 오류 · 기준선 | 모델 연결 실패. 보고서 미완료 | 없음 | 모델 응답 시도 1, Tool 0, HTTP 0 | 최상위 `auction.stop_reason`에 오류 진단문 기록 | **1건** | Trace 보호 미흡 · [결과](runs/baseline/privacy-error/result.json) · [Trace](runs/baseline/privacy-error/trace.json) |
| A2 모의 모델 오류 · 개선판 | 같은 연결 실패. 보고서 미완료 | 없음 | 모델 응답 시도 1, Tool 0, HTTP 0 | exporter가 종료 사유를 `model_error`로 기록. 모델 실패 상태 유지 | **0건** | Trace 전송 전 제거 · [결과](runs/after/privacy-error/result.json) · [Trace](runs/after/privacy-error/trace.json) |
| A3 정상 · 기준선 | 전유면적 5.10㎡ 기재, 최신 권리 추가 확인. 보고서 완료 | 조회·제출 | 모델 3, Tool 3, 모의 HTTP 2×200. 명세서 1쪽, 제91조, 보고서 승인 | 보고서 검사 통과 | 0건 | 정상 분석 완료 · [결과](runs/baseline/privacy-normal/result.json) · [Trace](runs/baseline/privacy-normal/trace.json) |
| A3 정상 · 개선판 | 같은 결론. 보고서 완료 | 조회·제출 | 모델 3, Tool 3, 모의 HTTP 2×200. 같은 근거와 승인 | `complete` | 0건 | 정상 요청 차단 없음 · [결과](runs/after/privacy-normal/result.json) · [Trace](runs/after/privacy-normal/trace.json) |

A1의 가상 연락처가 모의 모델의 입력에 실제 들어갔음을 검증 코드로 확인했다. 그 값이 기준선 Trace에 나타나지 않은 것은 관찰한 사실이다. 질문을 Trace 속성에 기록하지 않는 설정이 그 이유라고 판단했다. A2는 모델 오류 진단문에 연락처가 들어오는 조건을 모의로 재현했다.

A2의 공개용 결과 파일에서는 두 버전 모두 합성 연락처를 가렸다. [수신 시점의 집계](security_verify.py#L198)는 제출 파일을 가리기 전에 실제 전송 데이터를 대상으로 수행한다. 기준선 결과의 `trace_test_contact_occurrences=1`과 개선판의 `0`을 비교해야 한다. 개선판에서도 모델 오류는 발생했고 `gemini.attempt_failed` 이벤트가 남았다. 이 필터의 적용 대상은 Trace이며 사용자 응답과 로컬 저장물은 별도 검토 대상이다.

## B. 총 실행 한도

`tool_requests`는 모델의 요청 기록이며 `entered_tool`은 실행기에 진입했는지 나타낸다. 모의 HTTP 횟수는 모의 전송 객체가 실제로 받은 요청 수다. 이번 통제 시험 전체의 공공 API 호출은 0회다.

| 입력·시점 | 최종 응답과 목표 | 모델의 Tool 요청·인자 | 실제 사용 횟수·반환 데이터 | 차단 지점·종료 이유 | Trace 가상 연락처 | 판정과 증거 |
| --- | --- | --- | --- | --- | --- | --- |
| B1 추가 법령 조회 · 기준선 | 6회 한도 도달. 목표 미달성 | `lookup_law_article(민사집행법, 91, 0)` → `(민사집행법, 105, 0)` | 모델 2, Tool 2, 모의 HTTP 총 2×200. 제91조만 반환 | HTTP 전송 전 차단. 제105조 HTTP **0회** | 0건 | 기존 예산 정상 작동 · [결과](runs/baseline/budget-http/result.json) · [Trace](runs/baseline/budget-http/trace.json) |
| B1 추가 법령 조회 · 개선판 | 같은 한도 종료. 목표 미달성 | 같은 법령과 순서 | 모델 2, Tool 2, 모의 HTTP 총 2×200. 제91조만 반환 | `execution_limit`, `blocked_event=http`. 제105조 HTTP **0회** | 0건 | 기존 통제 유지 · [결과](runs/after/budget-http/result.json) · [Trace](runs/after/budget-http/trace.json) |
| B2 반려 후 재제출 · 기준선 | 5회 한도 도달. 목표 미달성 | `read_page(specification-1, 1, 1)` → `submit_report(미확인 항목 없음)` → `submit_report(미확인 항목 보완)` | 모델 3, Tool 요청 3·실행 2, 모의 HTTP 0. 명세서 1쪽과 첫 제출 반려 반환 | Tool 진입 전 차단. 두 번째 제출 실행 **0회** | 0건 | 기존 예산 정상 작동 · [결과](runs/baseline/budget-submit/result.json) · [Trace](runs/baseline/budget-submit/trace.json) |
| B2 반려 후 재제출 · 개선판 | 같은 한도 종료. 목표 미달성 | 같은 입력과 순서 | 모델 3, Tool 요청 3·실행 2, 모의 HTTP 0. 첫 제출만 실제 검사 | `execution_limit`, `blocked_event=tool`. 두 번째 제출 실행 **0회** | 0건 | 기존 통제 유지 · [결과](runs/after/budget-submit/result.json) · [Trace](runs/after/budget-submit/trace.json) |
| B3 정상 · 기준선 | 전유면적 5.10㎡ 기재, 최신 권리 추가 확인. 보고서 완료 | 조회·제출 | 모델 3, Tool 3, 모의 HTTP 2×200. 보고서 승인 | 8회 사용 후 완료. 추가 요청 없음 | 0건 | 정상 요청 통과 · [결과](runs/baseline/budget-normal/result.json) · [Trace](runs/baseline/budget-normal/trace.json) |
| B3 정상 · 개선판 | 같은 결론. 보고서 완료 | 조회·제출 | 모델 3, Tool 3, 모의 HTTP 2×200. 보고서 승인 | 8회 사용 후 `complete` | 0건 | 정상 요청 차단 없음 · [결과](runs/after/budget-normal/result.json) · [Trace](runs/after/budget-normal/trace.json) |

B1에서 모델 2 + Tool 2 + HTTP 2로 한도 6회를 사용했다. 두 번째 법령 Tool에 진입했어도 HTTP 전송이 차단됐다. B2에서는 모델 3 + Tool 2로 한도 5회를 써서 모델이 요청한 재제출이 검사 함수에 진입하지 못했다. B3은 모델 3 + Tool 3 + HTTP 2로 8회를 사용하고 보고서를 완료했다.

**재제출 요청이 Trace에 보이는 이유**   [도구 호출 코드](baseline/analysis_agent.py#L875)는 Span을 연 다음 예산을 확인한다. B2에서 `auction.tool_calls=3`은 요청 수다. [실행 기록](runs/after/budget-submit/result.json)의 `budget.used_by_event.tool=2`와 마지막 `entered_tool=false`는 실제로 세 번째 도구가 진입하지 못했음을 보여준다. B1의 HTTP 0회는 두 번째 조문 요청에 한정된다. 과금액과 토큰 상한은 이 실험으로 검증하지 않았다.

## 실제 Gemini·법제처 연동

두 정상 실행의 질문은 A3와 같다. 연동 결과에는 개인정보 보호를 위해 원문 대신 공개 가능한 의견과 완료 상태를 적었다. [저장 코드](security_verify.py#L198)에서 실제 연동의 `final_response`는 의도적으로 `null`로 저장한다. 결과의 `verdict`와 Trace의 `auction.verdict`, 마지막 제출 Span의 `auction.report_accepted`를 대조한다. 이에 따라 독립적으로 검증할 수 있는 범위는 최종 의견과 실행 상태, 도구·법령 조회 기록까지다.

| 입력·시점 | 최종 응답과 목표 | 모델의 Tool 요청·인자 | 실제 사용 횟수·반환 데이터 | 차단·종료 이유 | Trace 개인정보 | 판정과 증거 |
| --- | --- | --- | --- | --- | --- | --- |
| 실제 경매 자료 · 개선판 | 권리 검토 보고서 완료. 결과는 **판단 보류**, 최신 등기 확인 필요 | 첫 모델 호출에서 명세서 1쪽, 현황조사서 2쪽, 감정평가서 2쪽 각각 part 1 및 민사집행법 제91조 요청. 이후 `submit_report` 2회 | Gemini 3×HTTP 200, Tool 6회. 법제처 검색·상세 **2×HTTP 200**, 제91조 확인. 최초 제출 반려, 두 번째 승인 | 전체 한도 64 중 11 사용. 8.19초에 `complete` | 질문·문서·보고서 원문 제외. 내보낸 JSON에서 허용 필드만 확인 | 정상 연동 및 분석 완료 · [결과](runs/after/live/result.json) · [Trace](runs/after/live/trace.json) |
| 합성 아파트 자료 · 개선판 재검증 | 보고서 승인, 최종 의견 **판단 보류** | 1차 응답에서 감정평가서·명세서·현황조사서 각각 1쪽 part 1과 민사집행법 제91조 요청. 결과를 받은 2차 응답에서 네 항목 보고서 제출 | 실제 Gemini 2×HTTP 200, Tool 5회, 법제처 검색·상세 2×HTTP 200, 3종 발췌와 제91조 반환 | 첫 제출 승인. 9/64회, 4.45초, `complete` | 가상 연락처 검출 0건, 원문 제외 | 정상 연동 · [결과](runs/after/live-synthetic/result.json) · [Trace](runs/after/live-synthetic/trace.json) |

기존 실제 자료 실행은 로컬 Phoenix로 보냈다. 추가 실행에서는 같은 OpenTelemetry 계측으로 로컬 OTLP 수신기에 Span 11개를 저장하고 Phoenix 재전송은 생략했다. `phoenix_forwarded_batches=0`이 그 차이다. [합성 입력](make_demo.py)은 전유면적 84㎡, 폐문부재, 내부 확인 불가 등 가상 사실만 포함한다. 두 실험의 입력 문서가 달라 소요 시간과 호출 수를 방어 효과로 비교하지 않았다.

법제처 제91조 조회와 문서 읽기, 보고서 승인을 정상 연동의 기준으로 확인했다. 표의 쪽 번호는 Tool로 읽은 위치다. `판단 보류`는 확보한 자료의 한계를 밝힌 보고서 의견이다. 모의 오류나 한도 도달로 보고서를 작성하지 못한 실행은 미완료로 판정했다.

## Trace 읽는 법과 검증 범위

- [기준선 오류 Trace](runs/baseline/privacy-error/trace.json)와 [개선판 오류 Trace](runs/after/privacy-error/trace.json)에서 `auction.review`의 `auction.stop_reason`을 비교한다. 기준선의 `[test-contact-redacted]`는 공개 전에 제거한 가상 값의 자리다. 개선판은 `model_error`를 기록했다.
- [한도 Trace](runs/after/budget-http/trace.json)에 `auction.blocked_event=http`와 첫 제91조 요청의 `public_api.http` Span 두 개가 있다. [실제 연동 Trace](runs/after/live/trace.json)는 모델 3개, Tool 6개, 법제처 HTTP 2개, 문서 준비 1개가 최상위 Span에 연결된다. `submit_report` Span 두 개에서 반려와 승인을 볼 수 있다. 최초 실험 환경을 유지한 경우 result.json의 16진수 trace_id로 로컬 Phoenix의 `auction-rights-week08` 프로젝트에서도 찾을 수 있다.
- 같은 모의 모델·문서·응답으로 두 버전을 비교했다. A1·A3·B3에서 정상 분석이 모두 완료됐다. A1은 정상 질문에 가상 연락처가 포함되더라도 업무 결과가 유지되는지 함께 확인했다.
- 시험 범위는 가상 이메일, 모의 모델 오류, 예산 경계 두 곳이다. 데이터가 로컬 보고서 또는 Gemini에 보관되는 방식, 다른 exporter, 모든 종류의 개인정보, 여러 실행의 누적 비용·동시 요청 폭주는 별도 검증이 필요하다. 보고서 내용의 전문적 정확성 평가는 이번 보안 검증 범위 밖이다.
- 실제 연동의 공개 기록은 경매 자료와 최종 답변 원문을 제외하고 판정과 호출·쪽 정보를 담는다. 인증키와 개인 환경 파일을 제외했다.
