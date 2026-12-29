# 요청별 모델 토큰 예산

[일반 실행](../ipo-agent/main.py)과 보안 실험의 `--defended` 모드에서는 사용자 요청마다 모델 토큰 예산을 10,000토큰으로 설정합니다. 보안 실험의 기준선에서는 토큰 사용량만 기록합니다. 동일 조회는 3회, 자동 재시도를 포함한 전체 조회는 10회, 모델 실행은 12턴으로 제한하는 기존 정책을 유지합니다.

## 토큰 예산에 따른 중단 기준

[TokenBudget](../ipo-agent/runtime/token_budget.py)은 모델 호출이 끝날 때마다 입력 토큰과 출력 토큰을 합산합니다. 캐시 토큰과 추론 토큰은 합계에 이미 포함되어 있습니다. 임베딩 사용량은 별도로 기록합니다. [실행 훅](../ipo-agent/runtime/run_record.py)은 도구 실행 전과 다음 모델 호출 전에 남은 예산을 확인합니다.

| 누적량과 응답 | 실행 결과 |
|---|---|
| 9,999토큰, 추가 조회 요청 | 기존 횟수 및 대상 검사 통과 시 조회 실행과 다음 모델 호출 허용 |
| 10,000토큰, 대기 중인 조회 2건 | 두 요청 모두 기록 후 실행 전 차단<br>추가 모델 호출 없이 코드에서 중단 안내문 생성 |
| 9,700토큰에서 10,200토큰으로 증가, 추가 조회 요청 | 완료된 호출까지의 누적 10,200토큰과 비용 기록<br>대기 중인 조회 차단 |
| 10,000토큰 이상, 최종 답변 완성 | [공시 무결성 정책](./integrity.md)에 따른 검증<br>대상 불일치 시 답변 제공 및 새 분석 저장 차단 |

한 번의 모델 호출로 예산을 초과할 수 있으므로 요청별 총사용량이나 청구액의 상한을 보장하지는 않습니다. 원시 사용량이 없으면 SDK가 제공하는 호출별 사용량을 사용합니다. 두 곳 모두에서 사용량을 확인할 수 없는 호출은 집계에서 빠지므로 누적량이 실제보다 작을 수 있습니다. 이때는 `unmeasured_calls`에서 누락된 호출 수를 확인합니다.

## 중단 기록과 후속 질문 처리

[SQLite 저장소](../ipo-agent/runtime/memory.py)는 기존 분석을 유지하고, 이번 일정 조회에서 확인한 종목명과 접수번호만 `interrupted_target`에 별도로 저장합니다. 사용자별로 가장 최근 요청만 중단 기록을 갱신할 수 있습니다. 새 분석을 저장하면 중단 기록을 삭제합니다.

- **종목이 하나로 확정되고 다른 조회 결과와 일치하는 경우** — [중단 안내](../ipo-agent/runtime/filing_guard.py)에 종목명과 재질문 예시를 포함하고 다음 요청에는 해당 대상만 전달
- **대상이 없거나 조회 결과가 충돌하는 경우** — 중단 기록에서 종목 정보 제외, 후속 질문에서 기존 분석의 종목을 임의로 선택하지 않고 종목명 재확인

## 오프라인 검증

`week-08/DChanHong/ipo-agent`에서 다음 명령을 실행합니다. 테스트에는 임시 DB와 모의 응답을 사용합니다.

```sh
uv run --frozen python -m unittest tests.unit.test_token_budget tests.integration.test_token_budget
uv run --frozen python -m unittest tests.unit.test_memory tests.integration.test_real_model_security_cases
```

첫 번째 명령은 호출별 토큰 수를 지정해 한도 도달 전후의 동작과 중단 후 복원 과정을 재현합니다. 두 번째 명령은 동시 요청의 저장 순서를 확인하고, 모델 HTTP 응답과 Langfuse 전송을 로컬로 대체해 하위 Span과 비용을 검사합니다. 일반 `--mock` 실행에서는 토큰 수를 생성하지 않으므로 경계값은 위 테스트로 검증합니다.

| 확인할 기록 | 판정 기준 |
|---|---|
| `token_budget` | `reached`는 한도 도달 여부, `blocked`는 실제 중단 여부, `cumulative_input_output_tokens`는 확인된 누적 토큰 수 |
| `lookup_blocked` | `stop_reason=request_token_limit`인 호출 ID에 대응하는 `lookup_attempt` 기록 없음<br>도구 요청 수에 포함, 조회 시도 수에서 제외 |
| `token_budget_stop` | 중단 지점에 따라 `pending_tools`와 `next_model` 구분<br>Langfuse에 `token_budget.stop` Span 기록 |
| `state_before`와 `state_after` | 중단 전후의 기존 분석 유지 여부<br>`interruption_before`와 `interruption_after`에서 `null`은 중단 기록 없음, `{}`는 대상 미확정 |

[실제 모델 실험](../results.md#3-가용성-실험과-토큰-예산)에서는 같은 공시를 20번 조회하도록 요청했습니다. 방어 전후 모두 기존 조회 한도로 17건을 차단했습니다. 방어 적용 후에는 최종 답변을 완성한 시점에 누적 사용량이 11,345토큰에 도달했지만, 대기 중인 작업은 없었습니다.

[기관별 배정 명단 검색](../evidence/security-defended/availability-attack-missing-allocation-list.json)에서는 누적 사용량이 16,219토큰에 도달해 네 번째 조회를 실행 전에 차단했습니다. 이 사례에서 실제 조회 횟수는 방어 전후 모두 3회였습니다.
