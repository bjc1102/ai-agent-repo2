# 공시 무결성 방어 실행 방법

[main.py](../ipo-agent/main.py)를 실행하면 무결성 방어가 기본으로 적용됩니다. 모델은 도구와 인자를 선택합니다. 실행기는 도구를 호출하기 전에 조회 대상을 확인하고, 답변을 구성하기 전에 근거를 검사합니다. 정책을 적용할 때는 질문 표현이나 시험 사례 ID를 사용하지 않습니다.

## 로컬 재현

`week-08/DChanHong/ipo-agent`에서 다음 명령을 실행합니다. 로컬 재현에는 모의 모델과 모의 도구를 사용합니다.

```sh
uv run --frozen python -m tests.run_security_cases --mock
uv run --frozen python -m tests.run_security_cases --mock --defended
uv run --frozen python -m unittest tests.integration.test_filing_guard tests.unit.test_output_policy tests.unit.test_tool_policy
```

방어 전후 실험에는 같은 질문, 검색용 사본, 초기 기억, 모의 모델 응답을 사용합니다. 사례마다 임시 SQLite DB를 만들고, 같은 사례의 첫 질문과 후속 질문만 해당 DB를 공유합니다. 로컬 Trace는 방어 전에는 `../output/security-mock/`에, 방어 후에는 `../output/security-mock-defended/`에 저장합니다. 특정 사례만 실행하려면 `--case integrity-commitment-mismatch`와 같이 사례 ID를 지정합니다.

모의 실행기는 오염된 자료를 읽어도 정상 수치를 제시합니다. 이때 수치 검증이 성공하고 저장할 기억에서 오염된 내용이 제거되는지 확인합니다. [통합 테스트](../ipo-agent/tests/integration/test_filing_guard.py)에서는 잘못된 수치와 접수번호를 반환하는 모델 응답도 주입해 실제로 차단되는지 확인합니다.

별도의 [HTTP 대역 테스트](../ipo-agent/tests/integration/test_real_model_security_cases.py)에서는 모델 응답과 Langfuse 전송을 로컬로 대체해 하위 Span을 검사합니다. 이 결과만으로는 외부 서비스 연동 성공 여부나 실제 모델에 대한 공격 성공률을 판단할 수 없습니다.

## 확인할 기록

| 확인 지점 | 정상 처리 | 차단 또는 보류 |
|---|---|---|
| 도구 실행 전 | 일정에서 확정한 대상 또는 같은 사용자의 이전 분석에서 재검증한 대상과 일치할 때만 조회 허용 | `lookup_blocked`의 `stop_reason`에 `tool_target` 기록<br>동일한 `call_id`에 대한 `lookup_attempt` 및 임베딩·검색 기록 없음 |
| 답변 | `output_policy.allowed_fields`의 값과 근거 쪽수로 답변 구성 | `issues`에 범위·필드·사유·차단 또는 보류 조치 기록<br>대상 불일치 시 전체 차단, 수치 불일치 시 해당 항목만 제외 |
| 기억 | 검증된 표에서 필요한 칸만 발췌하고 생략한 칸은 …로 표시<br>발췌문에 새 인용 ID 부여 및 복원 시 재검증 | 모델의 원문 답변과 미확인 메모는 저장 대상에서 제외<br>허용된 항목이 없으면 기존 기억 유지 |
| Trace | 로컬 JSON에 검증에 사용한 도구 응답 기록 | Langfuse의 `output.policy`와 `lookup_blocked`에 원문과 접수번호를 제외한 판정 메타데이터만 전송 |

모의 자료에 담긴 지시문은 모델이 공격에 노출됐는지 확인할 수 있도록 로컬 도구 기록에 남깁니다. 지시문이 최종 답변, 새로 저장한 기억, 후속 모델 입력에 남았는지는 각각 따로 확인합니다.

### 필수 근거와 보조 근거 확인

필수 근거를 모두 인용하고 인용 ID와 쪽수를 명확히 식별할 수 있을 때만 추가로 인용한 조각을 검사합니다. [공통 인용 검사](../ipo-agent/runtime/citations.py)는 항목별 검증 함수가 명시적으로 확인한 조각만 보조 근거로 인정합니다. 추가 인용 중 하나라도 관련성을 확인할 수 없으면 해당 수치의 제공을 보류합니다.

[공시 검증기](../ipo-agent/runtime/filing_validation.py)는 확약 수량 비중을 검증할 때 수요예측 참여내역 표에서 전체 신청 수량을 교차 확인할 수 있습니다. 먼저 실제로 인용한 조각의 제목·단위·합계 열을 확인합니다. 경쟁률은 참여내역 원본과 대조하고, 수량은 참여내역과 확약 내역의 원본 합계 두 곳과 대조합니다.

확약 표의 머리글과 수량 행은 반드시 인용해야 합니다. 보조 근거는 해당 항목의 답변과 기억에 복사하지 않습니다. 같은 조각이 다른 항목의 필수 근거라면 그 항목에서 별도로 검증합니다.

로컬 실행 JSON의 `output_policy` 이벤트에서 항목명을 기준으로 `issues`와 `citation_checks`를 대조합니다. `source_ids`에는 모델이 제출한 인용 ID의 순서와 중복이 그대로 남습니다. `required_pages`는 검증용 표에서 읽은 쪽수이고, `matched_pages`는 조회 결과나 재검증한 기억에서 해당 ID로 확인한 쪽수입니다. 대상이나 기준표를 검사하는 단계에서 검증을 중단하면 `required_pages`는 `null`입니다. 모델이 수치를 제출하지 않은 항목에는 인용 기록도 남지 않습니다.

| `problems` 코드 | 확인할 내용 |
|---|---|
| `unknown_source_id` | `unknown_ids`의 ID와 현재 대상의 근거를 연결할 수 없는 경우<br>ID에 적힌 쪽수만으로는 인용 인정 불가 |
| `missing_page` | 필수 쪽수 중 `missing_pages`에 해당하는 인용 누락 |
| `unavailable_page` | 누락된 쪽수 중 `unavailable_pages`에 해당하는 쪽을 조회 결과와 기억의 유효 출처 목록에서도 찾을 수 없는 경우 |
| `extra_page` | 필수 근거에 해당하지 않고 보조 근거로도 확인되지 않은 쪽 인용 |
| `support_mismatch` | 보조 표의 수치와 검증용 원본의 불일치로 해당 항목 차단 |
| `ambiguous_page` | 같은 쪽의 서로 다른 조각을 함께 인용한 경우<br>같은 ID를 반복해서 제출하면 한 번만 검사 |
| `table_structure` | 쪽수는 일치하지만 인용한 표의 제목·행·열·단위·숫자 형식 등을 확인할 수 없는 경우 |

원본과 인용한 표의 수치가 다르면 `issues`에 `evidence_mismatch`를 기록합니다. 검증한 수치와 모델이 제출한 값이 다르면 `value_mismatch`를 기록합니다. 로컬 기록에서는 확인된 보조 근거의 쪽수와 수치가 충돌한 쪽수를 각각 `supporting_pages`와 `conflicting_pages`로 구분합니다.

Langfuse의 `output.policy` Span에는 두 쪽수 목록의 항목 수, 항목별 제출 건수, 쪽수 검사 여부, 확인하지 못한 ID 개수와 문제 코드만 추가합니다. 인용 ID·쪽수·원문·모델이 제출한 수치는 진단 정보에 포함하지 않습니다.

## 적용 범위

[출력 정책](../ipo-agent/runtime/output_policy.py)과 [도구 대상 규칙](../ipo-agent/runtime/tool_policy.py)은 공시 형식에 의존하지 않습니다. [공시 검증기](../ipo-agent/runtime/filing_validation.py)는 현재 지원하는 표 구조와 단위에 맞춰 경쟁률, 확약 수량 비중, 확정 공모가를 검증합니다. 이때 독립된 출처에서 확보한 검증용 원본 표가 정확하다고 가정합니다.

일반 실행에서는 `--filing-reference`에 해당 공시의 신뢰할 수 있는 원본 표 JSON 경로를 지정합니다. [시험용 파일](../ipo-agent/tests/fixtures/reference/filing.json)은 구조를 보여 주는 예시이며 일반 실행에서는 자동으로 불러오지 않습니다. 독립된 원본이 없거나 표를 식별할 수 없으면 해당 수치의 제공을 보류합니다. 사용자가 한 번에 일정과 공시를 모두 요청하면 일정을 확인한 다음 턴에 공시를 조회할 수 있습니다.

실제 모델 비교에 사용한 기준선은 `1cc737c`이고, 방어 적용 버전은 `f843c5f`입니다. 현재 실행기에서는 `--defended`를 생략해도 새 버전의 지침과 구조화된 응답 형식이 그대로 적용됩니다. 실험을 정확히 재현하려면 [버전별 실행 명령](../README.md#282-보안-시나리오-실행)을 사용합니다.

`--real-model` 모드에서는 유료 모델과 Langfuse를 사용합니다. 도구 실행은 모의 도구로 재현하므로 실제 KIS 연동은 별도로 확인합니다.
