"""Export RunRecord timing and usage to Langfuse over OpenTelemetry."""

import json
from datetime import datetime
from os import environ

from langfuse import Langfuse
from opentelemetry.context import Context
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Status, StatusCode, set_span_in_context


SCOPE = "ipo-agent"
OBSERVATION = "langfuse.observation"


def create_langfuse_exporter():
    required = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
    missing = [key for key in required if not environ.get(key)]
    if missing:
        raise ValueError(f"Langfuse 환경변수가 필요합니다: {', '.join(missing)}")
    provider = TracerProvider()
    client = Langfuse(
        tracer_provider=provider,
        should_export_span=lambda span: span.instrumentation_scope.name == SCOPE,
    )
    return client, RunTraceExporter(provider.get_tracer(SCOPE))


def _nanoseconds(iso_time):
    return round(datetime.fromisoformat(iso_time).timestamp() * 1_000_000) * 1_000


def _metadata(**values):
    return {f"{OBSERVATION}.metadata.{name}": json.dumps(value, ensure_ascii=False)
            for name, value in values.items() if value is not None}


def _usage_attributes(event, cost):
    reported = {key: value for key, value in event.get("usage", {}).items() if value is not None}
    usage = {}
    for source, target in (("input_tokens", "input"), ("output_tokens", "output"),
                           ("cached_input_tokens", "cache_read_input_tokens"),
                           ("cache_write_tokens", "cache_write_input_tokens")):
        if source in reported:
            usage[target] = reported[source]
    if "input" in usage:
        normal_input = usage["input"] - usage.get("cache_read_input_tokens", 0) - usage.get("cache_write_input_tokens", 0)
        if normal_input >= 0:
            usage["input"] = normal_input
        else:
            usage = {}
    attributes = _metadata(reported_usage=reported or None, cost_status=cost.get("status"))
    if event.get("model"):
        attributes[f"{OBSERVATION}.model.name"] = event["model"]
    if usage:
        attributes[f"{OBSERVATION}.usage_details"] = json.dumps(usage)
    if cost.get("status") == "estimated" and cost.get("currency") == "USD":
        attributes[f"{OBSERVATION}.cost_details"] = json.dumps({"total": cost["amount"]})
    return attributes


class RunTraceExporter:
    def __init__(self, tracer):
        self.tracer = tracer

    def __call__(self, report):
        # Keep raw prompts, Memory, answers, and tool payloads in the local run log.
        session = {"session.id": report["session_id"]}
        stop_reason = report["stop_reason"]
        root = self.tracer.start_span(
            "ipo-agent.run", context=Context(), start_time=_nanoseconds(report["started_at"]),
            attributes={
                **session, f"{OBSERVATION}.type": "agent",
                f"{OBSERVATION}.input": json.dumps({"scenario": report["scenario"]}),
                f"{OBSERVATION}.output": json.dumps({"stop_reason": stop_reason,
                                                      "has_answer": report["final_answer"] is not None}),
                **_metadata(run_id=report["run_id"], tool_limit=report.get("tool_limit"),
                            stage=report.get("stage"), comparison_id=report.get("comparison_id"),
                            cost_summary=report["cost_summary"], memory_write=report.get("memory_write")),
            },
        )
        ended_at = _nanoseconds(report["ended_at"])
        model_costs = {event["turn"]: event["cost"] for event in report["events"]
                       if event["event"] == "api_call" and event["service"] == "model" and event.get("usage")}
        model_spans, tool_spans, attempt_spans = {}, {}, {}
        spans = []
        try:
            for event in report["events"]:
                kind = event["event"]
                turn = event["turn"]
                call_id = event.get("call_id")
                attempt = event.get("request_attempt")
                status = event.get("status") or event.get("stop_reason")
                attributes = {**session, **_metadata(
                    turn=turn, status=status, status_code=event.get("status_code"), retry=event.get("retry"),
                    retry_after_seconds=event.get("retry_after_seconds"), request_attempt=attempt,
                    stop_reason=event.get("stop_reason"), requested_tier=event.get("requested_tier"),
                    actual_tier=event.get("actual_tier"), verbosity=event.get("verbosity"),
                )}
                parent = root
                span_type = "span"
                if kind == "model_call":
                    name, span_type = "model.call", "generation"
                    attributes.update(_usage_attributes(event, model_costs.get(turn, {})))
                elif kind == "tool_call":
                    name, span_type = event["name"], "tool"
                elif kind in ("lookup_attempt", "lookup_blocked", "local_operation"):
                    name = event["name"] if kind == "local_operation" else kind
                    parent = attempt_spans.get((call_id, attempt), tool_spans.get(call_id, root))
                    if kind == "local_operation":
                        span_type = "retriever"
                elif kind == "api_call":
                    name = f"{event['service']}.{event['operation']}"
                    if event["service"] == "model":
                        parent = model_spans.get(turn, root)
                    else:
                        parent = attempt_spans.get((call_id, attempt), tool_spans.get(call_id, root))
                        if event["operation"] == "embedding":
                            span_type = "embedding"
                            attributes.update(_usage_attributes(event, event["cost"]))
                    if status is None:
                        status = "error" if event.get("error") else "completed"
                        attributes.update(_metadata(status=status))
                else:
                    continue
                attributes[f"{OBSERVATION}.type"] = span_type
                started_at = _nanoseconds(event["started_at"])
                elapsed = event.get("elapsed_seconds")
                end_time = started_at + round(elapsed * 1_000_000_000) if elapsed is not None else started_at
                span = self.tracer.start_span(name, context=set_span_in_context(parent, Context()),
                                              start_time=started_at, attributes=attributes)
                spans.append((span, end_time))
                if status not in (None, "completed"):
                    span.set_status(Status(StatusCode.ERROR, status))
                if kind == "model_call":
                    model_spans[turn] = span
                elif kind == "tool_call":
                    tool_spans[call_id] = span
                elif kind == "lookup_attempt":
                    attempt_spans[call_id, attempt] = span
            if stop_reason != "final_answer":
                root.set_status(Status(StatusCode.ERROR, stop_reason))
        finally:
            for span, end_time in reversed(spans):
                span.end(end_time=end_time)
            root.end(end_time=ended_at)
        return format(root.get_span_context().trace_id, "032x")
