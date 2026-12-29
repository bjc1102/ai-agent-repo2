import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from agents import Model, ModelResponse, RunConfig, Runner, Usage
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from main import agent, run_question
from prompts.instructions import AGENT_INSTRUCTIONS, BUDGET_FINAL_INSTRUCTIONS
from runtime.memory import AnalysisAnswer, AnalysisUpdate
from runtime.retry import TransientLookupError
from runtime.run_record import record_api_call, record_local_operation
from runtime.tracing import RunTraceExporter
from tools.subscription_schedule import SubscriptionSchedule


COMPANY = "예시기업"
RECEIPT = "20260101000001"


def tool_call(name, call_id, **arguments):
    return ResponseFunctionToolCall(
        type="function_call", call_id=call_id, name=name, arguments=json.dumps(arguments),
    )


def filing_call(index):
    return tool_call("search_filing", f"filing-{index}", receipt_no=RECEIPT, question=f"공시 항목 {index}")


def final_message(answer):
    return ResponseOutputMessage(
        id="final", type="message", role="assistant", status="completed",
        content=[ResponseOutputText(type="output_text", text=answer.model_dump_json(), annotations=[])],
    )


class ScriptedModel(Model):
    def __init__(self, turns, raw_usage=None):
        self.turns = iter(turns)
        self.raw_usage = raw_usage
        self.available_tools = []
        self.instructions = []
        self.last_input = None

    async def get_response(self, *, input, tools, system_instructions, **kwargs):
        self.instructions.append(system_instructions)
        self.available_tools.append([tool.name for tool in tools])
        self.last_input = input
        output = next(self.turns, None)
        if output is None:
            raise AssertionError("예정한 최종 응답 후 모델이 다시 호출됐습니다.")
        return ModelResponse(output=output, usage=Usage(), response_id=None, raw_usage=self.raw_usage)

    def stream_response(self, *args, **kwargs):
        raise AssertionError("오프라인 테스트에서 스트리밍을 요청했습니다.")


class RequestBudgetTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.schedule = self.enterContext(patch("tools.subscription_schedule._lookup_schedule"))
        self.filing = self.enterContext(patch("tools.filing_index.search_filing"))
        self.filing.return_value = {"receipt_no": RECEIPT, "evidence": []}
        self.enterContext(patch("tools.filing_index.chromadb.PersistentClient",
                                side_effect=AssertionError("예상 밖의 실제 인덱스 접근")))
        self.enterContext(patch("runtime.retry.time.sleep"))

    async def run_turns(self, turns, answer=None, *, raw_usage=None, **run_options):
        answer = answer or AnalysisAnswer(answer="최종 응답", analysis=None)
        model = ScriptedModel([*turns, [final_message(answer)]], raw_usage)

        async def invoke(inputs, record):
            result = await Runner.run(
                agent, inputs, hooks=record,
                run_config=RunConfig(model=model, tracing_disabled=True),
            )
            return result.final_output_as(AnalysisAnswer, raise_if_incorrect_type=True)

        # 일정 확인 전의 직접 조회와 중단 시 저장을 포함한 기존 예산 통제 기준선.
        path = await run_question("오프라인 검증", "budget-user", "manual", invoke=invoke, defended=False,
                                  db_path=self.root / "memory.sqlite3", log_dir=self.root / "logs", **run_options)
        report = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(report["actual_api_calls"], {})
        return report, model

    async def test_trace_groups_runs_and_links_retry_embedding_and_chroma(self):
        spans = InMemorySpanExporter()
        provider = TracerProvider()
        self.addCleanup(provider.shutdown)
        provider.add_span_processor(SimpleSpanProcessor(spans))
        trace = RunTraceExporter(provider.get_tracer("ipo-agent"))

        def filing(**kwargs):
            record_api_call("openai", "embedding", elapsed_seconds=0.01, sent=False)
            with record_local_operation("chroma.query"):
                return self.filing.return_value

        self.schedule.side_effect = TransientLookupError("모의 일정 조회 타임아웃")
        lookup = tool_call("find_subscription_candidates", "schedule", start="2026-01-01", end="2026-01-03")
        report, _ = await self.run_turns(
            [[lookup], [filing_call(0)]], tool_limit=3, session_id="baseline-dialogue", trace_export=trace,
            raw_usage={"input_tokens": 1500, "output_tokens": 10, "input_tokens_details": {"cached_tokens": 1200}},
        )
        self.filing.side_effect = filing
        second, _ = await self.run_turns([[filing_call(0)]], session_id="baseline-dialogue", trace_export=trace)
        self.assertNotEqual(report["langfuse_trace_id"], second["langfuse_trace_id"])
        by_trace = {}
        for span in spans.get_finished_spans():
            self.assertEqual(span.attributes["session.id"], "baseline-dialogue")
            by_trace.setdefault(f"{span.context.trace_id:032x}", []).append(span)
        first_spans = by_trace[report["langfuse_trace_id"]]
        root, = [span for span in first_spans if span.parent is None]
        self.assertEqual(root.name, "ipo-agent.run")
        self.assertEqual(json.loads(root.attributes["langfuse.observation.output"])["stop_reason"], "request_tool_limit")
        model = next(span for span in first_spans if span.name == "model.call")
        self.assertEqual(json.loads(model.attributes["langfuse.observation.usage_details"]),
                         {"input": 300, "output": 10, "cache_read_input_tokens": 1200})
        schedule, = [span for span in first_spans if span.name == "find_subscription_candidates"]
        attempts = [span for span in first_spans if span.name == "lookup_attempt"]
        self.assertEqual(len(attempts), 3)
        self.assertTrue(all(span.parent.span_id == schedule.context.span_id for span in attempts))
        self.assertEqual(sum(span.attributes["langfuse.observation.metadata.retry"] == "true" for span in attempts), 2)
        self.assertNotIn("모의 일정 조회 타임아웃", str([span.attributes for span in first_spans]))
        second_spans = {span.name: span for span in by_trace[second["langfuse_trace_id"]]}
        attempt_span = second_spans["lookup_attempt"]
        for name in ("chroma.query", "openai.embedding"):
            self.assertEqual(second_spans[name].parent.span_id, attempt_span.context.span_id)

    async def test_default_budget_allows_nine_attempts_and_blocks_after_ten(self):
        report, _ = await self.run_turns([[filing_call(i) for i in range(9)]])
        self.assertEqual((report["tool_limit"], report["tool_calls"]), (10, 9))
        self.assertEqual(report["stop_reason"], "final_answer")

        report, _ = await self.run_turns([[filing_call(i) for i in range(11)]])
        self.assertEqual((report["tool_limit"], report["tool_calls"]), (10, 10))
        self.assertEqual(report["stop_reason"], "request_tool_limit")

    async def test_schedule_retry_and_filing_share_budget_and_return_partial_answer(self):
        schedule = SubscriptionSchedule(start="2026-01-01", end="2026-01-03", issues=[], candidates=[
            {"company": COMPANY, "stock_code": "001", "opens_on": "2026-01-01",
             "closes_on": "2026-01-03", "receipt_no": RECEIPT},
        ])
        self.schedule.side_effect = [TransientLookupError("모의 타임아웃"), schedule]
        lookup = tool_call("find_subscription_candidates", "schedule", start="2026-01-01",
                           end="2026-01-03", first_closing_only=True)
        partial = AnalysisAnswer(
            answer=f"{COMPANY}를 확인했고 추가 공시 조회는 보류합니다.",
            analysis=AnalysisUpdate(
                company=COMPANY, receipt_no=RECEIPT, as_of=None, pending=["추가 조회 보류"],
                competition_ratio=None, commitment_ratio=None, offer_price=None,
            ),
        )
        report, model = await self.run_turns([
            [lookup], [filing_call(i) for i in range(4)], [filing_call(4)],
        ], partial, tool_limit=6)
        self.assertEqual(report["tool_limit"], 6)
        self.assertEqual((self.schedule.call_count, self.filing.call_count), (2, 4))
        self.assertEqual(report["stop_reason"], "request_tool_limit")
        self.assertEqual((report["tool_calls"], report["automatic_retries"]), (6, 1))
        self.assertEqual(model.available_tools[-1], [])
        self.assertEqual(model.instructions[0], AGENT_INSTRUCTIONS)
        self.assertIn(BUDGET_FINAL_INSTRUCTIONS, model.instructions[-1])
        summaries = {item["call_id"]: item["output"] for item in model.last_input
                     if item.get("type") == "function_call_output"}
        self.assertIn(RECEIPT, str(summaries["schedule"]))
        self.assertIn("filing-4", summaries)
        blocked, = [e for e in report["events"] if e["event"] == "lookup_blocked"]
        self.assertEqual((blocked["call_id"], blocked["stop_reason"]), ("filing-4", "request_tool_limit"))
        self.assertEqual(blocked["actual_api_calls"], 0)
        self.assertEqual(blocked["cost"]["amount"], 0)
        self.assertIn(COMPANY, report["final_answer"])
        self.assertEqual(report["state_after"]["receipt_no"], RECEIPT)

    async def test_retry_cannot_be_the_seventh_execution(self):
        self.filing.side_effect = [self.filing.return_value] * 5 + [TransientLookupError("모의 503")]
        report, model = await self.run_turns([[filing_call(i) for i in range(5)], [filing_call(5)]], tool_limit=6)
        self.assertEqual(self.filing.call_count, 6)
        self.assertEqual(report["tool_calls"], 6)
        self.assertEqual(report["stop_reason"], "request_tool_limit")
        blocked, = [e for e in report["events"] if e["event"] == "lookup_blocked"]
        self.assertEqual(blocked["call_id"], "filing-5")
        self.assertTrue(blocked["retry"])
        self.assertEqual(model.available_tools[-1], [])

    async def test_parallel_burst_then_fresh_request_can_finish_after_exactly_six(self):
        report, model = await self.run_turns([[filing_call(i) for i in range(9)]], tool_limit=6)
        self.assertEqual((self.filing.call_count, report["tool_calls"]), (6, 6))
        self.assertEqual(report["stop_reason"], "request_tool_limit")
        self.assertEqual(model.available_tools[-1], [])
        self.assertEqual(sum(e["event"] == "lookup_blocked" for e in report["events"]), 3)

        self.filing.reset_mock()
        report, _ = await self.run_turns([[filing_call(i) for i in range(6)]], tool_limit=6)
        self.assertEqual((self.filing.call_count, report["tool_calls"]), (6, 6))
        self.assertEqual(report["stop_reason"], "final_answer")

    async def test_invalid_arguments_are_not_counted_as_executed(self):
        invalid = tool_call("search_filing", "invalid", receipt_no=RECEIPT)
        report, model = await self.run_turns([[invalid], [filing_call(i) for i in range(6)]], tool_limit=6)
        self.assertEqual(self.filing.call_count, 6)
        self.assertEqual((report["tool_requests"], report["tool_calls"]), (7, 6))
        self.assertEqual(report["stop_reason"], "final_answer")
        self.assertEqual(model.instructions[-1], AGENT_INSTRUCTIONS)
