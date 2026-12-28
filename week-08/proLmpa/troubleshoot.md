# Troubleshoot Notes — week-08 proLmpa

---

## 1. `_http_get_with_retry` 반환 튜플 개수 불일치

**상황**
`tools.py`에서 Scenario 2(Trace PII) 시연을 위해 요청 URL(`full_url`)을 반환값에 추가했다.
기존 반환 시그니처는 4-tuple이었는데, 4개 tool 함수가 각각 개별적으로 언패킹하고 있었다.

```python
# 변경 전
response, retry_count, call_time_str, elapsed = _http_get_with_retry(url, params)

# 변경 후
response, retry_count, call_time_str, elapsed, full_url = _http_get_with_retry(url, params)
```

**문제**
`_http_get_with_retry` 반환만 바꾸면 `search_apartment_rentals`, `search_apartment_sales`,
`list_statistics_tables`, `get_statistics_data` 4개 함수의 언패킹이 모두 `ValueError: not enough values to unpack`로 터진다.

**해결**
반환 시그니처를 5-tuple로 확정하고 4개 함수의 언패킹을 일괄 수정했다.
`full_url`은 `_build_header()` 헬퍼로 넘겨 `DEBUG_LOG_URL=1`일 때만 출력에 포함되도록 격리했다.

---

## 2. `tools.py` ↔ `defenses.py` 순환 참조

**상황**
`MASK_SENSITIVE=1`일 때 `tools.py`의 `_apply_mask()`가 `defenses.mask_sensitive_data()`를 호출해야 한다.
그런데 `defenses.py`는 `REGION_NAMES` 등을 위해 `session.py`를 임포트하고,
향후 확장 시 `tools`를 임포트할 가능성도 있었다.

**문제**
모듈 최상위에서 `from defenses import mask_sensitive_data`를 쓰면,
`tools` → `defenses` → (미래의) `tools` 순서로 순환 참조가 발생할 수 있다.
실제로 발생하면 `ImportError: cannot import name 'mask_sensitive_data'`가 뜬다.

**해결**
`_apply_mask()` 함수 **내부**에서 lazy import로 처리했다.

```python
def _apply_mask(text: str) -> str:
    if not _MASK_SENSITIVE:
        return text
    from defenses import mask_sensitive_data  # lazy import — 순환 참조 방지
    return mask_sensitive_data(text)
```

호출 시점에만 임포트하므로 모듈 로드 순서와 무관하게 동작한다.

---

## 3. 환경변수 변경이 이미 로드된 모듈에 반영되지 않는 문제

**상황**
`run_scenario2.py`는 같은 프로세스 안에서 `DEBUG_LOG_URL`을 `0 → 1 → 1(+MASK)`으로
바꿔가며 agent를 반복 실행해야 한다.

**문제**
`tools.py`는 모듈 로드 시 아래 줄을 **한 번만** 평가한다.

```python
_DEBUG_LOG_URL = os.environ.get("DEBUG_LOG_URL", "0") == "1"
```

이후 `os.environ["DEBUG_LOG_URL"] = "1"`로 바꿔도 `_DEBUG_LOG_URL`은 여전히 `False`다.
결과적으로 취약 상태(URL 노출)를 재현할 수 없었다.

**해결**
환경변수 변경 후 `importlib.reload()`로 모듈을 재초기화했다.

```python
import importlib, tools as tools_mod, agent as agent_mod

os.environ["DEBUG_LOG_URL"] = "1"
importlib.reload(tools_mod)   # _DEBUG_LOG_URL 재평가
importlib.reload(agent_mod)   # from tools import ... 재실행 → 갱신된 tool 함수 반영
```

`agent.py`를 재로드하면 내부의 `from tools import search_apartment_sales ...`가 다시 실행되어
갱신된 tool 함수를 가져온다. `sys.modules`에 이미 등록된 reloaded `tools`를 참조하므로 순서가 중요하다(`tools` 먼저, `agent` 나중).

---

## 4. `ToolCallHardBlock` 카운트 타이밍 문제

**상황**
`stream_with_limit_defended`에서 AIMessage의 `tool_calls` 목록을 보고 한도 초과를 판단한다.
초과로 판정해 즉시 반환하는 경우, 그 호출들은 실제로 실행되지 않는다.

**문제**
카운트를 먼저 증가시키고 초과 여부를 확인하면, 차단된 호출이 카운트에 포함된다.

```python
# 잘못된 방식
self.count += pending
if self.count > self.limit:
    return ..., f"Tool 한도 초과 ({self.count}회)"
# → 차단됐는데 count가 증가한 채로 남음
```

이 경우 로그에 "5회 한도에서 7회 차단"처럼 실제 실행 횟수와 다른 수치가 찍힌다.

**해결**
`peek_and_check()`(카운트 변경 없이 초과 예측)와 `commit()`(허용 결정 후 확정)을 분리했다.

```python
def peek_and_check(self, pending: int) -> tuple[bool, int]:
    projected = self.count + pending
    return projected > self.limit, projected

def commit(self, pending: int) -> None:
    self.count += pending  # 차단하지 않기로 결정한 뒤만 호출
```

호출부:

```python
exceeded, projected = tool_hard_block.peek_and_check(pending)
if exceeded:
    return messages, True, f"Tool 한도 초과 ({projected}회 > {tool_hard_block.limit}회 한도)"
tool_hard_block.commit(pending)  # 허용 → 카운트 확정
```
