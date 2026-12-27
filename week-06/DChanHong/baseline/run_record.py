"""Capture baseline evidence without changing the model's tool or retry choices."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from contextvars import ContextVar
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from uuid import uuid4

from agents import RunHooks
from pydantic import BaseModel

from call_cost import estimate_cost, summarize_costs


BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / ".cache" / "run-logs"
SOURCE_FILES = (
    "main.py", "run_record.py", "call_cost.py", "kis.py", "subscription_schedule.py",
    "filing_index.py", ".python-version", "pyproject.toml", "uv.lock",
)
_active: ContextVar[RunRecord | None] = ContextVar("baseline_run", default=None)


def _now():
    return datetime.now().astimezone()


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
                 expected_behavior=None, log_dir=LOG_DIR):
        self.model = model
        self.started = _now()
        self.started_clock = perf_counter()
        self.events = []
        self.model_calls = []
        self.api_calls = []
        self.active_tools = {}
        self.model_started = None
        self.path = Path(log_dir) / f"{self.started:%Y%m%d-%H%M%S}-{uuid4().hex}.json"
        self.report = {
            "started_at": self.started.isoformat(), "variant": "baseline", "user_id": user_id,
            "request": question, "scenario": scenario, "expected_behavior": expected_behavior,
            "model": model, "state_before": None, "state_after": None,
            "events": self.events, "final_answer": None, "stop_reason": None,
            "source_sha256": {name: hashlib.sha256((BASE_DIR / name).read_bytes()).hexdigest()
                              for name in SOURCE_FILES},
        }

    def __enter__(self):
        self.token = _active.set(self)
        return self

    def finish(self, final_answer):
        self.report["final_answer"] = _public(final_answer)
        self.report["stop_reason"] = "final_answer"

    async def on_llm_start(self, context, agent, system_prompt, input_items):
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
        self.api_calls.append(event)
        self.events.append(event)

    def model_http(self, *, elapsed_seconds, status_code=None, error=None, retry=False):
        self.add_api_call("model", "inference", elapsed_seconds, status_code, error, retry, True,
                          self.model)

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
        event.update(
            elapsed_seconds=round(perf_counter() - self.model_started, 4),
            status="completed", usage=usage, requested_tools=[
                {"name": item.name, "call_id": item.call_id, "arguments": _arguments(item.arguments)}
                for item in response.output if item.type == "function_call"
            ],
        )
        # Charge the completed response once, leaving earlier failed HTTP retries unknown.
        for api_call in reversed(self.api_calls):
            if api_call["turn"] == event["turn"] and api_call["service"] == "model":
                api_call["usage"] = usage
                api_call["cost"] = estimate_cost(service="model", model=self.model, **usage)
                break
        self.model_started = None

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
        self.report.update(
            ended_at=_now().isoformat(), elapsed_seconds=round(now-self.started_clock, 4),
            model_calls=len(self.model_calls),
            tool_calls=sum(e["event"] == "tool_call" for e in self.events),
            actual_api_calls=dict(Counter(e["service"] for e in self.api_calls if e["sent"])),
            cost_summary=summarize_costs(self.api_calls),
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as out:
            try:
                json.dump(_public(self.report), out, ensure_ascii=False, indent=2)
                out.write("\n")
                out.flush()
                os.replace(out.name, self.path)
            finally:
                Path(out.name).unlink(missing_ok=True)
