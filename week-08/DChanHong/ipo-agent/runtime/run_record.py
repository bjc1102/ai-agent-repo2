"""모델 요청, 도구 실행과 외부 API 호출을 기록한다."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from uuid import uuid4

from agents import RunHooks
from pydantic import BaseModel

from . import HARNESS_ROOT
from .call_cost import estimate_cost, summarize_costs
from .token_budget import TokenBudget, TokenBudgetExceeded


OUTPUT_DIR = HARNESS_ROOT.parent / "output"
COMPARISON_STAGES = ("baseline", "prompt-caching", "model-cost")
RUN_STAGES = ("manual", "smoke", *COMPARISON_STAGES)
SOURCE_FILES = (
    "main.py", "prompts/__init__.py", "prompts/instructions.py",
    "runtime/__init__.py", "runtime/run_record.py", "runtime/call_cost.py", "runtime/filing_analysis.py",
    "runtime/filing_validation.py", "runtime/output_policy.py", "runtime/filing_response.py", "runtime/filing_guard.py",
    "runtime/memory.py", "runtime/filing_memory.py", "runtime/retry.py", "runtime/tool_policy.py", "runtime/tracing.py",
    "runtime/token_budget.py", "runtime/citations.py",
    "tools/__init__.py", "tools/kis.py", "tools/subscription_schedule.py", "tools/filing_index.py",
    ".python-version", "pyproject.toml", "uv.lock",
)
_active: ContextVar[RunRecord | None] = ContextVar("harness_run", default=None)
current_lookup_attempt = ContextVar("current_lookup_attempt", default=None)


def run_output_dir(stage, comparison_id=None):
    if stage in COMPARISON_STAGES:
        if not comparison_id or not re.fullmatch(r"[\w-]+", comparison_id):
            raise ValueError(f"{stage}에는 문자·숫자·밑줄·하이픈으로 된 --comparison-id가 필요합니다.")
        return OUTPUT_DIR / comparison_id / stage
    if stage not in RUN_STAGES or comparison_id is not None:
        raise ValueError("비교 회차는 baseline, prompt-caching, model-cost 단계에서만 지정합니다.")
    return OUTPUT_DIR / stage


def _now():
    return datetime.now().astimezone()


def _git_commit():
    try:
        result = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=HARNESS_ROOT,
                                capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip()


def record_lookup_event(kind, details, **fields):
    event = {"event": kind, "started_at": _now().isoformat(), **details, **fields}
    record = _active.get()
    if record is not None:
        event["turn"] = len(record.model_calls)
        record.events.append(event)
    return event


@contextmanager
def record_local_operation(name):
    attempt = current_lookup_attempt.get()
    parent = {key: attempt[key] for key in ("call_id", "request_attempt")} if attempt else {}
    event = record_lookup_event("local_operation", {"name": name, **parent}, status="started")
    started = perf_counter()
    try:
        yield
    except Exception:
        event["status"] = "error"
        raise
    else:
        event["status"] = "completed"
    finally:
        event["elapsed_seconds"] = round(perf_counter() - started, 4)


def _arguments(raw):
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {"invalid_json": True}


def _public(value):
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(value, dict):
        secret_fields = {"authorization", "appkey", "appsecret", "api_key", "access_token",
                         "openai_api_key", "kis_app_key", "kis_app_secret"}
        return {key: _public(v) for key, v in value.items() if key.lower() not in secret_fields}
    if isinstance(value, list):
        return [_public(v) for v in value]
    if isinstance(value, str):
        return re.sub(r"(?i)\b(?:Bearer\s+[^\s,;'\"}]+|sk-[A-Za-z0-9_-]{10,})", "[redacted]", value)
    return value


def record_api_call(service: str, operation: str, *, elapsed_seconds: float,
                    status_code: int | None = None, error: str | None = None,
                    retry: bool = False, model: str | None = None,
                    input_tokens: int | None = None, cached_input_tokens: int | None = None,
                    output_tokens: int | None = None, sent: bool = True):
    """Tool-side hook. In stand-alone tool runs there is no active recorder."""
    record = _active.get()
    if record is not None:
        record.add_api_call(
            service, operation, elapsed_seconds, status_code, error, retry, sent, model,
            input_tokens=input_tokens, cached_input_tokens=cached_input_tokens, output_tokens=output_tokens,
        )


class RunRecord(RunHooks):
    def __init__(self, question, user_id, scenario, model="gpt-6-luna", *,
                 expected_behavior=None, log_dir=None, session_id=None, trace_export=None,
                 stage="manual", comparison_id=None, token_limit=None):
        self.model = model
        self.started = _now()
        self.started_clock = perf_counter()
        self.events = []
        self.model_calls = []
        self.api_calls = []
        self.active_tools = {}
        self.model_started = None
        self.token_budget = TokenBudget(token_limit)
        self.token_stop = None
        self.trace_export = trace_export
        run_id = uuid4().hex
        directory = Path(log_dir) if log_dir is not None else run_output_dir(stage, comparison_id)
        scenario_label = re.sub(r"[^\w-]+", "-", scenario).strip("-") or "run"
        self.path = directory / f"{scenario_label}-{run_id}.json"
        self.report = {
            "run_id": run_id, "session_id": session_id, "stage": stage, "comparison_id": comparison_id,
            "started_at": self.started.isoformat(), "variant": "harness", "user_id": user_id,
            "request": question, "scenario": scenario, "expected_behavior": expected_behavior,
            "model": model, "state_before": None, "state_after": None,
            "events": self.events, "final_answer": None, "stop_reason": None,
            "git_commit": _git_commit(),
            "source_sha256": {name: hashlib.sha256((HARNESS_ROOT / name).read_bytes()).hexdigest()
                              for name in SOURCE_FILES},
        }

    def __enter__(self):
        self.token = _active.set(self)
        return self

    def finish(self, final_answer):
        self.report["final_answer"] = _public(final_answer)
        self.report["stop_reason"] = "request_token_limit" if self.token_stop else "final_answer"

    def record_output_policy(self, decision, elapsed_seconds, *, citation_checks=None):
        self.events.append({
            "event": "output_policy", "turn": len(self.model_calls), "status": "completed",
            "started_at": (_now() - timedelta(seconds=elapsed_seconds)).isoformat(),
            "elapsed_seconds": round(elapsed_seconds, 6),
            "outcome": decision.outcome, "allowed_fields": list(decision.allowed_fields),
            "can_save": decision.can_save, "issues": [asdict(issue) for issue in decision.issues],
            "citation_checks": {name: asdict(check) for name, check in (citation_checks or {}).items()},
        })

    def _stop_for_tokens(self, pending=()):
        """SDK가 도구를 병렬 실행하기 전에 응답 전체를 중단한다. 가짜 실행 이벤트는 만들지 않는다."""
        self.token_stop = "pending_tools" if pending else "next_model"
        now = _now().isoformat()
        details = {
            "started_at": now, "turn": len(self.model_calls), "status": "blocked",
            "stop_reason": "request_token_limit", "actual_api_calls": 0,
            "token_limit": self.token_budget.limit, "cumulative_input_output_tokens": self.token_budget.used,
            "cost": {"status": "not_incurred", "amount": 0},
        }
        for tool in pending:
            self.events.append({"event": "lookup_blocked", **details, **_public(tool), "retry": False})
        self.events.append({"event": "token_budget_stop", **details, "reason": self.token_stop,
                            "blocked_tool_requests": len(pending)})
        raise TokenBudgetExceeded("요청별 모델 토큰 한도에 도달했습니다.")

    async def on_llm_start(self, context, agent, system_prompt, input_items):
        if self.token_budget.reached:
            self._stop_for_tokens()
        self.model_started = perf_counter()
        event = {"event": "model_call", "turn": len(self.model_calls) + 1,
                 "model": self.model, "started_at": _now().isoformat(), "status": "started"}
        self.model_calls.append(event)
        self.events.append(event)

    def add_api_call(self, service, operation, elapsed_seconds, status_code, error, retry, sent,
                     model, **usage):
        event = {
            "event": "api_call", "turn": len(self.model_calls),
            "service": service, "operation": operation, "model": model, "sent": sent,
            "started_at": (_now() - timedelta(seconds=elapsed_seconds)).isoformat(),
            "elapsed_seconds": round(elapsed_seconds, 4), "status_code": status_code,
            "error": error, "retry": retry, "usage": usage,
            "cost": estimate_cost(service=service, model=model, sent=sent, **usage),
        }
        attempt = current_lookup_attempt.get()
        if attempt is not None:
            event.update(call_id=attempt["call_id"], request_attempt=attempt["request_attempt"])
        self.api_calls.append(event)
        self.events.append(event)
        return event

    def model_http(self, *, elapsed_seconds, status_code=None, error=None, retry=False,
                   requested_tier=None, actual_tier=None, tool_choice=None, verbosity=None):
        event = self.add_api_call("model", "inference", elapsed_seconds, status_code, error, retry,
                                  True, self.model)
        event.update(requested_tier=requested_tier, actual_tier=actual_tier,
                     tool_choice=tool_choice, verbosity=verbosity)

    async def on_llm_end(self, context, agent, response):
        event = self.model_calls[-1]
        raw = response.raw_usage or {}
        details = raw.get("input_tokens_details") or {}
        write_details = details.get("cache_write_tokens_details") or {}
        usage = {
            "input_tokens": raw.get("input_tokens"),
            "output_tokens": raw.get("output_tokens"),
            "cached_input_tokens": details.get("cached_tokens"),
            "cache_write_tokens": details.get("cache_write_tokens"),
            "cache_write_12h_tokens": write_details.get("ttl_12h_tokens"),
        }
        # 일부 모델은 원시 사용량 대신 SDK의 호출별 Usage만 반환한다.
        normalized = getattr(response, "usage", None)
        if normalized and (normalized.input_tokens or normalized.output_tokens):
            for key in ("input_tokens", "output_tokens"):
                if usage[key] is None:
                    usage[key] = getattr(normalized, key)
        self.token_budget.add(usage["input_tokens"], usage["output_tokens"])
        event.update(
            elapsed_seconds=round(perf_counter() - self.model_started, 4),
            token_limit=self.token_budget.limit, cumulative_input_output_tokens=self.token_budget.used,
            token_limit_reached=self.token_budget.reached,
            status="completed", usage=usage, requested_tools=[
                {"name": item.name, "call_id": item.call_id, "arguments": _arguments(item.arguments)}
                for item in response.output if item.type == "function_call"
            ],
        )
        # Charge the completed response once, leaving earlier failed HTTP retries unknown.
        for api_call in reversed(self.api_calls):
            if api_call["turn"] == event["turn"] and api_call["service"] == "model":
                actual_tier = api_call.get("actual_tier")
                event.update(requested_tier=api_call.get("requested_tier"), actual_tier=actual_tier,
                             tool_choice=api_call.get("tool_choice"), verbosity=api_call.get("verbosity"))
                api_call["usage"] = usage
                api_call["cost"] = estimate_cost(service="model", model=self.model,
                                                 service_tier=actual_tier, **usage)
                break
        self.model_started = None
        if self.token_budget.reached and event["requested_tools"]:
            self._stop_for_tokens(event["requested_tools"])

    async def on_tool_start(self, context, agent, tool):
        event = {
            "event": "tool_call", "turn": len(self.model_calls), "call_id": context.tool_call_id,
            "name": tool.name, "arguments": _arguments(context.tool_arguments),
            "started_at": _now().isoformat(), "status": "started",
        }
        self.active_tools[context.tool_call_id] = (event, perf_counter())
        self.events.append(event)

    async def on_tool_end(self, context, agent, tool, result):
        event, started = self.active_tools.pop(context.tool_call_id)
        payload = _public(result)
        status = "completed"
        if isinstance(payload, dict) and payload.get("issues"):
            status = "returned_with_issues"
        elif isinstance(payload, str) and payload.startswith("An error occurred while running the tool"):
            status = "tool_error"
        event.update(result=payload, status=status, elapsed_seconds=round(perf_counter()-started, 4))

    def __exit__(self, exc_type, exc, traceback):
        _active.reset(self.token)
        now = perf_counter()
        if exc_type:
            self.report["stop_reason"] = exc_type.__name__
        if self.model_started is not None:
            self.model_calls[-1].update(status="interrupted", elapsed_seconds=round(now-self.model_started, 4))
        for event, started in self.active_tools.values():
            event.update(status="interrupted", elapsed_seconds=round(now-started, 4))
        tool_requests = [e for e in self.events if e["event"] == "tool_call"]
        attempts = [e for e in self.events if e["event"] == "lookup_attempt"]
        blocked_tools = sum(e["event"] == "lookup_blocked" and e.get("stop_reason") == "request_token_limit"
                            for e in self.events)
        if not self.token_stop and any(e.get("stop_reason") == "request_tool_limit" for e in self.events):
            if exc_type:
                self.report["finalization_error"] = exc_type.__name__
            self.report["stop_reason"] = "request_tool_limit"
        self.report.update(
            ended_at=_now().isoformat(), elapsed_seconds=round(now-self.started_clock, 4),
            model_calls=len(self.model_calls),
            tool_requests=len(tool_requests) + blocked_tools,
            token_budget={**self.token_budget.snapshot(), "blocked": self.token_stop is not None,
                          "blocked_tool_requests": blocked_tools, "stop_point": self.token_stop},
            tool_calls=len(attempts),
            automatic_retries=sum(e["retry"] for e in attempts),
            actual_api_calls=dict(Counter(e["service"] for e in self.api_calls if e["sent"])),
            cost_summary=summarize_costs(self.api_calls),
        )
        if self.trace_export is not None:
            try:
                self.report["langfuse_trace_id"] = self.trace_export(self.report)
            except Exception as exc:
                self.report["trace_export_error"] = type(exc).__name__
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as out:
            try:
                json.dump(_public(self.report), out, ensure_ascii=False, indent=2)
                out.write("\n")
                out.flush()
                os.replace(out.name, self.path)
            finally:
                Path(out.name).unlink(missing_ok=True)
