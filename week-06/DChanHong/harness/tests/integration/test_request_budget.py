import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from agents import Model, ModelResponse, RunConfig, Runner, Usage
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText

from main import agent, run_question
from prompts.instructions import AGENT_INSTRUCTIONS, BUDGET_FINAL_INSTRUCTIONS
from runtime.memory import AnalysisAnswer, AnalysisUpdate
from runtime.retry import TransientLookupError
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
    def __init__(self, turns):
        self.turns = iter(turns)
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
        return ModelResponse(output=output, usage=Usage(), response_id=None)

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

    async def run_turns(self, turns, answer=None):
        answer = answer or AnalysisAnswer(answer="최종 응답", analysis=None)
        model = ScriptedModel([*turns, [final_message(answer)]])

        async def invoke(inputs, record):
            result = await Runner.run(
                agent, inputs, hooks=record,
                run_config=RunConfig(model=model, tracing_disabled=True),
            )
            return result.final_output_as(AnalysisAnswer, raise_if_incorrect_type=True)

        path = await run_question("오프라인 검증", "budget-user", "manual", invoke=invoke,
                                  db_path=self.root / "memory.sqlite3", log_dir=self.root / "logs")
        report = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(report["actual_api_calls"], {})
        return report, model

    async def test_schedule_retry_and_filing_share_budget_and_return_partial_answer(self):
        schedule = SubscriptionSchedule(start="2026-01-01", end="2026-01-03", issues=[], candidates=[
            {"company": COMPANY, "stock_code": "001", "opens_on": "2026-01-01",
             "closes_on": "2026-01-03", "receipt_no": RECEIPT},
        ])
        self.schedule.side_effect = [TransientLookupError("모의 타임아웃"), schedule]
        lookup = tool_call("find_subscription_candidates", "schedule", start="2026-01-01",
                           end="2026-01-03", first_closing_only=True)
        partial = AnalysisAnswer(answer=f"{COMPANY}를 확인했고 추가 공시 조회는 보류합니다.",
                                 analysis=AnalysisUpdate(company=COMPANY, receipt_no=RECEIPT,
                                                         as_of=None, evidence=[], pending=["추가 조회 보류"]))
        report, model = await self.run_turns([
            [lookup], [filing_call(i) for i in range(4)], [filing_call(4)],
        ], partial)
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
        report, model = await self.run_turns([[filing_call(i) for i in range(5)], [filing_call(5)]])
        self.assertEqual(self.filing.call_count, 6)
        self.assertEqual(report["tool_calls"], 6)
        self.assertEqual(report["stop_reason"], "request_tool_limit")
        blocked, = [e for e in report["events"] if e["event"] == "lookup_blocked"]
        self.assertEqual(blocked["call_id"], "filing-5")
        self.assertTrue(blocked["retry"])
        self.assertEqual(model.available_tools[-1], [])

    async def test_parallel_burst_then_fresh_request_can_finish_after_exactly_six(self):
        report, model = await self.run_turns([[filing_call(i) for i in range(9)]])
        self.assertEqual((self.filing.call_count, report["tool_calls"]), (6, 6))
        self.assertEqual(report["stop_reason"], "request_tool_limit")
        self.assertEqual(model.available_tools[-1], [])
        self.assertEqual(sum(e["event"] == "lookup_blocked" for e in report["events"]), 3)

        self.filing.reset_mock()
        report, _ = await self.run_turns([[filing_call(i) for i in range(6)]])
        self.assertEqual((self.filing.call_count, report["tool_calls"]), (6, 6))
        self.assertEqual(report["stop_reason"], "final_answer")

    async def test_invalid_arguments_are_not_counted_as_executed(self):
        invalid = tool_call("search_filing", "invalid", receipt_no=RECEIPT)
        report, model = await self.run_turns([[invalid], [filing_call(i) for i in range(6)]])
        self.assertEqual(self.filing.call_count, 6)
        self.assertEqual((report["tool_requests"], report["tool_calls"]), (7, 6))
        self.assertEqual(report["stop_reason"], "final_answer")
        self.assertEqual(model.instructions[-1], AGENT_INSTRUCTIONS)
