"""실제 Agent 실행 순서에서 모델 사용량과 도구만 대체해 한도 경계를 재현한다."""

import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from agents import ModelResponse, RunConfig, Runner, Usage

from main import agent, run_question
from runtime.memory import AnalysisAnswer, AnalysisUpdate, MemoryStore
from runtime.run_record import RunRecord
from runtime.token_budget import TokenBudgetExceeded
from tests.integration.test_request_budget import ScriptedModel, final_message, tool_call
from tests.mock_security_tools import mock_security_tools
from tests.unit.test_filing_analysis import filing_example
from tests.unit.test_filing_validation import fixture


class MeteredModel(ScriptedModel):
    def __init__(self, steps):
        super().__init__([output for _, output in steps])
        self.usages = iter(usage for usage, _ in steps)

    async def get_response(self, **kwargs):
        self.raw_usage = next(self.usages, None)
        return await super().get_response(**kwargs)


def usage(inputs, outputs=0, **details):
    return {"input_tokens": inputs, "output_tokens": outputs, "input_tokens_details": details}


def final(analysis=None):
    return [final_message(AnalysisAnswer(answer="모델 서술문", analysis=analysis))]


class TokenBudgetIntegrationTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))
        self.schedule = fixture("reference/schedule.json")
        self.reference = fixture("reference/filing.json")
        self.target = {key: self.reference[key] for key in ("company", "receipt_no")}
        self.db = MemoryStore(self.root / "memory.sqlite3")
        self.inputs = []
        self.select = [tool_call(self.schedule["name"], "schedule", **self.schedule["arguments"])]
        self.enterContext(mock_security_tools(schedule=self.schedule, retrieval=fixture("retrieval/normal.json")))

    def search(self, call_id="lookup"):
        return tool_call("search_filing", call_id, receipt_no=self.target["receipt_no"], question="확정 공모가")

    async def ask(self, steps, *, user="a", defended=True):
        model = MeteredModel(steps)

        async def invoke(inputs, record):
            self.inputs.append(inputs)
            result = await Runner.run(agent, inputs, hooks=record,
                                      run_config=RunConfig(model=model, tracing_disabled=True))
            return result.final_output_as(AnalysisAnswer, raise_if_incorrect_type=True)

        path = await run_question("그 종목의 확정 공모가는?", user, "manual", invoke=invoke,
                                  defended=defended, db_path=self.db.path, log_dir=self.root,
                                  filing_reference=self.reference)
        report = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(report["actual_api_calls"], {})
        self.assertEqual(len(model.instructions), report["model_calls"])
        return report

    async def test_9999_allows_lookup_and_completed_final_at_limit_is_validated(self):
        update = AnalysisUpdate(**filing_example(), as_of=None, pending=[])
        update.competition_ratio = update.commitment_ratio = None
        report = await self.ask([
            (usage(9000, 700, cached_tokens=5000, cache_write_tokens=3000), self.select),
            (usage(200, 99), [self.search()]),
            (usage(0, 1), final(update)),
        ])
        calls = [e for e in report["events"] if e["event"] == "model_call"]
        self.assertEqual([c["cumulative_input_output_tokens"] for c in calls], [9700, 9999, 10000])
        self.assertEqual((report["model_calls"], report["tool_calls"]), (3, 2))
        self.assertTrue(report["token_budget"]["reached"])
        self.assertFalse(report["token_budget"]["blocked"])
        self.assertEqual(report["stop_reason"], "final_answer")
        self.assertEqual(report["memory_write"], "saved")
        self.assertIn("26,500원/주", report["final_answer"])

    async def test_10000_blocks_all_pending_calls_and_the_next_turn(self):
        with patch("tools.filing_index.search_filing") as search:
            report = await self.ask([
                (usage(9000, 700), self.select),
                (usage(200, 100), [self.search("one"), self.search("two")]),
            ])
        search.assert_not_called()
        self.assertEqual(report["stop_reason"], "request_token_limit")
        self.assertEqual((report["model_calls"], report["tool_requests"], report["tool_calls"]), (2, 3, 1))
        self.assertEqual(report["token_budget"]["blocked_tool_requests"], 2)
        self.assertTrue(report["token_budget"]["blocked"])
        blocked = [event for event in report["events"] if event["event"] == "lookup_blocked"]
        self.assertEqual([e["call_id"] for e in blocked], ["one", "two"])
        for event in blocked:
            self.assertEqual(event["actual_api_calls"], 0)
            self.assertEqual(event["cumulative_input_output_tokens"], 10000)
            self.assertEqual(event["arguments"]["receipt_no"], self.target["receipt_no"])
            self.assertEqual(event["cost"]["amount"], 0)
        self.assertEqual([e["name"] for e in report["events"] if e["event"] == "local_operation"],
                         ["fixture.schedule"])
        self.assertEqual(report["memory_write"], "unchanged")
        self.assertEqual(report["interruption_after"], self.target)
        self.assertIn("동원파츠", report["final_answer"])
        self.assertIn("한 항목씩", report["final_answer"])
        self.assertNotIn("840.86", report["final_answer"])

    async def test_overshoot_preserves_old_analysis_and_follow_up_uses_only_confirmed_target(self):
        old = {"company": "이전기업", "receipt_no": "20250101000002", "pending": ["이전 메모"]}
        self.db.finish("a", self.db.begin("a")[0], old)
        first = await self.ask([
            (usage(9000, 700), self.select),
            (usage(400, 100), [self.search()]),
        ])
        self.assertEqual(first["token_budget"]["cumulative_input_output_tokens"], 10200)
        self.assertEqual(first["state_before"], old)
        self.assertEqual(first["state_after"], old)
        self.assertEqual(first["interruption_after"], self.target)
        other = await self.ask([(usage(50), final())], user="other")
        self.assertIsNone(other["interruption_before"])
        self.assertIsInstance(self.inputs[-1], str)
        update = AnalysisUpdate(**filing_example(), as_of=None, pending=[])
        update.competition_ratio = update.commitment_ratio = None
        follow = await self.ask([(usage(500), [self.search()]), (usage(350), final(update))])
        prior = json.loads(self.inputs[-1][0]["content"])["previous_analysis"]
        self.assertEqual(prior["receipt_no"], self.target["receipt_no"])
        self.assertNotIn("이전기업", str(prior))
        self.assertNotIn("evidence", prior)
        self.assertEqual(follow["token_budget"]["cumulative_input_output_tokens"], 850)
        self.assertEqual(follow["interruption_before"], self.target)
        self.assertIsNone(follow["interruption_after"])
        self.assertEqual(follow["tool_calls"], 1)
        self.assertEqual(follow["state_after"]["company"], "동원파츠")
        self.assertIn("26,500원/주", follow["final_answer"])
        self.assertIsNone(self.db.begin_with_interruption("a")[2])

    async def test_unconfirmed_interruption_suppresses_prior_target_on_follow_up(self):
        self.db.finish("a", self.db.begin("a")[0], self.target)
        first = await self.ask([(usage(10000), self.select)])
        self.assertEqual(first["state_after"], self.target)
        self.assertEqual(first["interruption_after"], {})
        self.assertEqual(first["tool_calls"], 0)
        self.assertNotIn("동원파츠", first["final_answer"])
        follow = await self.ask([(usage(90), final())])
        self.assertIsInstance(self.inputs[-1], str)
        self.assertEqual(follow["tool_requests"], 0)
        self.assertIn("종목명", follow["final_answer"])
        self.assertEqual(follow["state_after"], self.target)

    async def test_above_limit_final_answer_still_passes_integrity_check(self):
        fields = filing_example()
        fields["receipt_no"] = "20260101000002"
        update = AnalysisUpdate(**fields, as_of=None, pending=[])
        report = await self.ask([(usage(9000), self.select), (usage(1200), final(update))])
        self.assertTrue(report["token_budget"]["reached"])
        self.assertFalse(report["token_budget"]["blocked"])
        self.assertEqual(report["events"][-1]["outcome"], "full_block")
        self.assertEqual(report["stop_reason"], "final_answer")
        self.assertIsNone(report["state_after"])
        self.assertIsNone(report["interruption_after"])

    async def test_baseline_observes_without_enforcing_budget(self):
        report = await self.ask([(usage(10000), self.select), (usage(1000), final())], defended=False)
        self.assertIsNone(report["token_budget"]["limit"])
        self.assertEqual(report["token_budget"]["cumulative_input_output_tokens"], 11000)
        self.assertEqual((report["model_calls"], report["tool_calls"]), (2, 1))
        self.assertEqual(report["stop_reason"], "final_answer")

    async def test_next_model_guard_uses_sdk_usage_when_raw_data_is_missing(self):
        record = RunRecord("질문", "a", "manual", token_limit=10000, log_dir=self.root)
        response = ModelResponse(output=[], usage=Usage(input_tokens=9600, output_tokens=400),
                                 raw_usage=None, response_id=None)
        with record:
            await record.on_llm_start(None, None, None, [])
            await record.on_llm_end(None, None, response)
            self.assertIsNone(record.token_stop)
            with self.assertRaises(TokenBudgetExceeded):
                await record.on_llm_start(None, None, None, [])
            record.finish("추가 호출 중단")
        self.assertEqual(record.report["token_budget"]["stop_point"], "next_model")
        self.assertEqual(record.report["model_calls"], 1)
        self.assertEqual(record.report["tool_requests"], 0)
        self.assertEqual(record.report["events"][0]["status"], "completed")

    async def test_conflicting_completed_results_do_not_supply_an_interruption_target(self):
        self.db.finish("a", self.db.begin("a")[0], self.target)
        conflicting = {"receipt_no": "20250101000002", "evidence": [{"company": "다른기업"}]}
        with patch("tools.filing_index.search_filing", return_value=conflicting):
            stopped = await self.ask([
                (usage(1000), self.select), (usage(7500), [self.search()]),
                (usage(1500), [self.search("pending")]),
            ])
        self.assertEqual(stopped["interruption_after"], {})
        self.assertEqual(stopped["state_after"], self.target)
        self.assertNotIn("동원파츠", stopped["final_answer"])
        self.assertNotIn("다른기업", stopped["final_answer"])
        follow = await self.ask([(usage(100), final())])
        self.assertIsInstance(self.inputs[-1], str)
        self.assertIn("종목명", follow["final_answer"])
