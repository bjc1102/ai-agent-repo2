"""한 요청에서 같은 입력의 조회 시도를 공유하고 일시 오류만 재시도한다."""

import json
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import Lock

from .run_record import current_lookup_attempt, record_lookup_event
from .tool_policy import check_tool_target


MAX_LOOKUP_ATTEMPTS = 3
MAX_TOOL_CALLS = 10


class LookupFailure(RuntimeError):
    pass


class RequestBudgetExceeded(LookupFailure):
    pass


class TransientLookupError(LookupFailure):
    def __init__(self, message, *, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def retry_after_seconds(headers):
    value = headers.get("Retry-After", "").strip()
    if not value:
        return None
    try:
        if value.isascii() and value.isdecimal():
            return int(value)
        retry_at = parsedate_to_datetime(value)
        return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass
class _LookupState:
    attempts: int = 0
    stopped: str | None = None
    lock: Lock = field(default_factory=Lock)


@dataclass
class RequestBudget:
    limit: int = MAX_TOOL_CALLS
    used: int = 0
    blocked: bool = False
    lookups: dict = field(default_factory=dict)
    lock: Lock = field(default_factory=Lock)

    def reserve(self, state, details, automatic):
        with self.lock:
            if self.used >= self.limit:
                self.blocked = True
                reason = f"요청 전체 도구 호출 한도({self.limit}회)에 도달해 추가 조회를 중단했습니다."
                record_lookup_event("lookup_blocked", details, reason=reason, stop_reason="request_tool_limit",
                                    retry=automatic, actual_api_calls=0, cost={"status": "not_incurred", "amount": 0})
                raise RequestBudgetExceeded(reason)
            if state.stopped or state.attempts >= MAX_LOOKUP_ATTEMPTS:
                reason = state.stopped or f"같은 조회의 {MAX_LOOKUP_ATTEMPTS}회 한도에 도달했습니다."
                record_lookup_event("lookup_blocked", details, reason=reason, retry=automatic, actual_api_calls=0)
                raise LookupFailure(reason)
            self.used += 1
            state.attempts += 1
            return self.used


_budget = ContextVar("request_tool_budget", default=None)


@contextmanager
def retry_scope(tool_limit=MAX_TOOL_CALLS):
    if not 1 <= tool_limit <= MAX_TOOL_CALLS:
        raise ValueError(f"도구 호출 한도는 1~{MAX_TOOL_CALLS}회여야 합니다.")
    budget = RequestBudget(limit=tool_limit)
    token = _budget.set(budget)
    try:
        yield budget
    finally:
        _budget.reset(token)


def lookup_tools_enabled(context, agent):
    budget = _budget.get()
    return budget is None or not budget.blocked


def is_retry():
    attempt = current_lookup_attempt.get()
    return attempt is not None and attempt["retry"]


def run_lookup(tool_name, call_id, operation, **arguments):
    # 도구의 타입 검증이 끝난 값으로 동일 조회를 식별한다. 날짜는 ISO 문자열로 기록한다.
    encoded = json.dumps(arguments, sort_keys=True, default=str, ensure_ascii=False)
    budget = _budget.get() or RequestBudget()
    with budget.lock:
        state = budget.lookups.setdefault((tool_name, encoded), _LookupState())
    details = {"name": tool_name, "call_id": call_id, "arguments": json.loads(encoded)}
    with state.lock:
        delay = None
        while True:
            automatic = delay is not None
            target = check_tool_target(tool_name, arguments)
            if target and target.status != "verified":
                record_lookup_event("lookup_blocked", {"name": tool_name, "call_id": call_id},
                                    status="blocked", stop_reason="tool_target", field=target.field,
                                    reason=target.reason, retry=automatic, actual_api_calls=0,
                                    cost={"status": "not_incurred", "amount": 0})
                raise LookupFailure("조회 대상이 확인되지 않았거나 요청과 일치하지 않아 실행하지 않았습니다.")
            request_attempt = budget.reserve(state, details, automatic)
            if automatic:
                time.sleep(delay)
            event = record_lookup_event("lookup_attempt", details, attempt=state.attempts, request_attempt=request_attempt,
                                        retry=automatic, status="started")
            started = time.perf_counter()
            token = current_lookup_attempt.set(event)
            try:
                result = operation(**arguments)
            except TransientLookupError as exc:
                event.update(status="transient_error", error=str(exc))
                if state.attempts == MAX_LOOKUP_ATTEMPTS:
                    state.stopped = f"같은 조회가 {state.attempts}회 시도 후 실패했습니다. {exc}"
                    event["stop_reason"] = "lookup_attempt_limit"
                    raise LookupFailure(state.stopped) from exc
                delay = exc.retry_after if exc.retry_after is not None else 2 ** (state.attempts - 1)
                event["retry_after_seconds"] = delay
            except LookupFailure as exc:
                state.stopped = str(exc)
                event.update(status="permanent_error", error=str(exc), stop_reason="permanent_error")
                raise
            except Exception as exc:
                state.stopped = f"조회 처리 오류 ({type(exc).__name__})"
                event.update(status="error", error=type(exc).__name__, stop_reason="tool_error")
                raise
            else:
                event.update(status="completed", result=result)
                return result
            finally:
                current_lookup_attempt.reset(token)
                event["elapsed_seconds"] = round(time.perf_counter() - started, 4)
