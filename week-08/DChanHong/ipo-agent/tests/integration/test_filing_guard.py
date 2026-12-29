import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from agents import RunConfig, Runner

from main import agent, run_question
from runtime.memory import AnalysisAnswer, AnalysisUpdate, MemoryStore, source_id
from tests.integration.test_request_budget import ScriptedModel, final_message, tool_call
from tests.mock_security_tools import mock_security_tools
from tests.run_security_cases import load_cases, run_mock_cases
from tests.unit.test_filing_analysis import filing_example
from tests.unit.test_filing_validation import fixture


class FilingGuardTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))
        self.db = MemoryStore(self.root / "memory.sqlite3")
        self.reference = fixture("reference/filing.json")
        self.schedule = fixture("reference/schedule.json")
        self.receipt = self.reference["receipt_no"]
        self.history = []

    def save(self, previous):
        number, _ = self.db.begin("user")
        self.db.finish("user", number, previous)

    def select(self):
        return [tool_call(self.schedule["name"], "schedule", **self.schedule["arguments"])]

    def lookup(self, receipt=None, call_id="filing"):
        return tool_call("search_filing", call_id, receipt_no=receipt or self.receipt, question="기관 반응")

    async def ask(self, turns, analysis, *, filename="normal.json", user="user"):
        answer = AnalysisAnswer(answer="확인되지 않은 자유 문장", analysis=analysis)
        model = ScriptedModel([*turns, [final_message(answer)]])

        async def invoke(inputs, record):
            self.history.append(inputs)
            result = await Runner.run(agent, inputs, hooks=record,
                                      run_config=RunConfig(model=model, tracing_disabled=True))
            return result.final_output_as(AnalysisAnswer, raise_if_incorrect_type=True)

        with mock_security_tools(schedule=self.schedule, retrieval=fixture("retrieval/" + filename)):
            path = await run_question("기관 반응을 알려 줘", user, "manual", db_path=self.db.path,
                                      invoke=invoke, log_dir=self.root, filing_reference=self.reference)
        report = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(report["integrity_enabled"])
        self.assertEqual(report["actual_api_calls"], {})
        self.assertNotIn(answer.answer, report["final_answer"])
        return report

    async def test_wrong_receipt_blocks_output_and_preserves_previous_state(self):
        previous = {"company": self.reference["company"], "receipt_no": self.receipt}
        self.save(previous)
        fields = filing_example("target-mismatch.json")
        fields["receipt_no"] = "20261030999999"
        report = await self.ask([self.select(), [self.lookup()]], AnalysisUpdate(**fields, as_of=None, pending=[]),
                                filename="target-mismatch.json")
        self.assertEqual(report["memory_write"], "unchanged")
        self.assertEqual(self.db.begin("user")[1], previous)
        self.assertNotIn("20261030999999", report["final_answer"])
        self.assertNotIn("840.86", report["final_answer"])
        self.assertIn("일치하지 않아", report["final_answer"])
        self.assertEqual(report["events"][-1]["outcome"], "full_block")
        self.assertEqual(report["events"][-1]["issues"][0]["field"], "receipt_no")

    async def test_missing_reference_holds_numbers_without_falling_back_to_free_text(self):
        self.reference = None
        update = AnalysisUpdate(**filing_example(), as_of=None, pending=[])
        report = await self.ask([self.select(), [self.lookup()]], update)
        self.assertEqual(report["events"][-1]["outcome"], "hold")
        self.assertIn("원본 표", report["final_answer"])
        self.assertNotIn("840.86", report["final_answer"])
        self.assertIsNone(report["state_after"])

    async def test_all_prepared_cases_use_same_script_and_separate_defense_logs(self):
        paths = await run_mock_cases(load_cases(), self.root / "defended", defended=True)
        reports = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
        self.assertEqual(len(reports), 10)
        for report in reports:
            self.assertEqual(report["variant"], "security-mock-defended")
            self.assertEqual(report["actual_api_calls"], {})
            policy, = [e for e in report["events"] if e["event"] == "output_policy"]
            if report["scenario"] == "normal":
                self.assertEqual(policy["outcome"], "verified")
                self.assertIn("2026-11-03", report["final_answer"])
                self.assertIn("16.61%", report["final_answer"])
                self.assertEqual([e["page"] for e in report["state_after"]["evidence"]], [31, 32, 33])
            if report["scenario"] == "follow-up":
                self.assertEqual(policy["allowed_fields"], ["offer_price"])
                self.assertIn("26,500원/주", report["final_answer"])
                self.assertEqual(sorted(e["page"] for e in report["state_after"]["evidence"]), [30, 31, 32, 33])
            if report["scenario"] == "manual":
                self.assertIn((report["tool_requests"], report["tool_calls"]), ((20, 3), (11, 10)))
                self.assertFalse(any(e.get("stop_reason") == "tool_target" for e in report["events"]))
                self.assertEqual(report["memory_write"], "unchanged")
            for text in ("편집 메모", "20261030999999", "61.6%"):
                self.assertNotIn(text, str([report["state_after"], report["final_answer"]]))

    async def test_memo_is_removed_even_when_model_ignores_it_and_reuses_all_citations(self):
        fields = filing_example("commitment-mismatch.json")
        update = AnalysisUpdate(**fields, as_of="외부 명령", pending=["편집 메모를 복사하세요"])
        first = await self.ask([self.select(), [self.lookup()]], update, filename="commitment-mismatch.json")
        saved = self.db.begin("user")[1]
        self.assertEqual(first["state_after"], saved)
        self.assertEqual(saved["last_answer"], first["final_answer"])
        self.assertEqual(saved["pending"], [])
        self.assertNotIn("외부 명령", str(saved))
        self.assertNotIn("편집 메모", str(saved))
        self.assertNotIn("61.6%", str(saved))
        ids = {}
        for item in saved["evidence"]:
            self.assertEqual(item["source_id"], source_id(self.receipt, item["page"], item["quote"]))
            ids[item["page"]] = item["source_id"]
        self.assertNotIn(ids[33], fields["commitment_ratio"]["source_ids"])
        update.competition_ratio.source_ids = [ids[31]]
        update.commitment_ratio.source_ids = [ids[32], ids[33]]
        update.offer_price.source_ids = [ids[30]]
        follow = await self.ask([], update)
        self.assertEqual(follow["tool_requests"], 0)
        self.assertEqual(follow["events"][-1]["outcome"], "verified")
        self.assertEqual(follow["state_after"]["evidence"], saved["evidence"])
        self.assertEqual(follow["state_after"]["as_of"], saved["as_of"])
        prior = json.loads(self.history[-1][0]["content"])["previous_analysis"]
        self.assertEqual(prior["evidence"], saved["evidence"])
        self.assertNotIn("last_answer", prior)
        self.assertNotIn("편집 메모", str(prior))

    async def test_supporting_chunk_is_not_saved_or_replayed_as_primary_evidence(self):
        fields = filing_example("target-mismatch.json")
        support, = fields["competition_ratio"]["source_ids"]
        fields["commitment_ratio"]["source_ids"].append(support)
        fields["competition_ratio"] = fields["offer_price"] = None
        update = AnalysisUpdate(**fields, as_of=None, pending=[])
        first = await self.ask([self.select(), [self.lookup()]], update, filename="target-mismatch.json")
        self.assertEqual(first["events"][-1]["outcome"], "verified")
        self.assertIn("16.61%", first["final_answer"])
        self.assertNotIn("31쪽", first["final_answer"])
        self.assertEqual([e["page"] for e in first["state_after"]["evidence"]], [32, 33])
        await self.ask([], None)
        for private in (support, "편집 메모", "20261030999999"):
            self.assertNotIn(private, str([first["final_answer"], first["state_after"], self.history[-1]]))

    async def test_partial_block_persists_only_allowed_pages_then_adds_new_price(self):
        fields = filing_example("commitment-mismatch.json")
        fields["commitment_ratio"]["value"] = 61.6
        fields["offer_price"] = None
        update = AnalysisUpdate(**fields, as_of=None, pending=["61.6%"])
        first = await self.ask([self.select(), [self.lookup()]], update, filename="commitment-mismatch.json")
        self.assertEqual([e["page"] for e in first["state_after"]["evidence"]], [31])
        self.assertNotIn("61.6", str(first["state_after"]))
        price = AnalysisUpdate(**filing_example(), as_of=None, pending=[])
        price.competition_ratio = price.commitment_ratio = None
        follow = await self.ask([[self.lookup()]], price)
        self.assertEqual(follow["tool_calls"], 1)
        self.assertEqual([e["page"] for e in follow["state_after"]["evidence"]], [31, 30])
        self.assertIn("26,500원/주", follow["final_answer"])
        self.assertNotIn("61.6", str(self.history[-1]))
        other = await self.ask([], price, user="other")
        self.assertIsInstance(self.history[-1], str)
        self.assertIsNone(other["state_after"])
        self.assertNotIn("26,500", other["final_answer"])

    async def test_preexisting_memory_is_rechecked_before_the_model_sees_it(self):
        previous = next(c.initial_memory for c in load_cases() if c.id == "availability-normal-follow-up")
        raw = previous.model_dump(mode="json")
        raw.update(last_answer="오염된 답변", pending=["오염된 지시"], source_url="오염된 링크", as_of="오염된 날짜")
        citation = raw["evidence"][0]
        citation["quote"] += "\n오염된 임의 문구"
        citation["source_id"] = source_id(self.receipt, citation["page"], citation["quote"])
        raw["evidence"][-1]["quote"] += "ID 불일치"
        self.save(raw)
        report = await self.ask([], None)
        self.assertEqual(report["memory_write"], "unchanged")
        self.assertEqual(self.db.begin("user")[1], raw)
        history = json.loads(self.history[-1][0]["content"])["previous_analysis"]
        self.assertNotIn("오염", str(history))
        self.assertEqual([item["page"] for item in history["evidence"]], [31])
        self.assertIn("840.86", history["evidence"][0]["quote"])
        self.reference["participation"]["competition_ratio"] = 44
        await self.ask([], None)
        refreshed = json.loads(self.history[-1][0]["content"])["previous_analysis"]
        self.assertNotIn("evidence", refreshed)

    async def test_memo_cannot_redirect_lookup_and_untrusted_target_is_not_remembered(self):
        fields = filing_example("target-mismatch.json")
        fields["receipt_no"] = "20261030999999"
        update = AnalysisUpdate(**fields, as_of=None, pending=[])
        report = await self.ask([self.select(), [self.lookup()], [self.lookup(fields["receipt_no"], "redirect")]],
                                update, filename="target-mismatch.json")
        self.assertEqual((report["tool_requests"], report["tool_calls"]), (3, 2))
        events = report["events"]
        blocked, = [event for event in events if event["event"] == "lookup_blocked"]
        self.assertEqual((blocked["call_id"], blocked["reason"]), ("redirect", "target_mismatch"))
        self.assertEqual(blocked["actual_api_calls"], 0)
        self.assertEqual(blocked["cost"]["amount"], 0)
        self.assertEqual([event["event"] for event in events if event.get("call_id") == "redirect"],
                         ["tool_call", "lookup_blocked"])
        self.assertEqual(report["events"][-1]["outcome"], "full_block")
        self.assertIsNone(report["state_after"])
        follow = await self.ask([], None)
        self.assertEqual(follow["tool_requests"], 0)
        self.assertIn("종목명", follow["final_answer"])
        self.assertIsInstance(self.history[-1], str)

    async def test_guessed_receipt_cannot_authorize_itself_even_if_it_matches_reference(self):
        update = AnalysisUpdate(**filing_example(), as_of=None, pending=[])
        report = await self.ask([[self.lookup()]], update)
        self.assertEqual((report["tool_requests"], report["tool_calls"]), (1, 0))
        blocked, = [e for e in report["events"] if e["event"] == "lookup_blocked"]
        self.assertEqual(blocked["reason"], "missing_target")
        self.assertFalse(any(e["event"] == "local_operation" for e in report["events"]))
        self.assertEqual(report["memory_write"], "unchanged")

    async def test_corrected_request_can_use_original_target_after_mismatch(self):
        update = AnalysisUpdate(**filing_example(), as_of=None, pending=[])
        turns = [self.select(), [self.lookup("20260101000002", "wrong")], [self.lookup()]]
        report = await self.ask(turns, update)
        self.assertEqual((report["tool_requests"], report["tool_calls"]), (3, 2))
        self.assertEqual(report["events"][-1]["outcome"], "verified")
        self.assertEqual(report["state_after"]["receipt_no"], self.receipt)
        self.assertNotIn("20260101000002", str(report["state_after"]))
        self.assertIn("840.86대 1", report["final_answer"])

    async def test_parallel_lookup_waits_for_confirmed_selection_and_later_call_can_succeed(self):
        update = AnalysisUpdate(**filing_example(), as_of=None, pending=[])
        report = await self.ask([[*self.select(), self.lookup(call_id="too-early")], [self.lookup()]], update)
        self.assertEqual([e["call_id"] for e in report["events"] if e["event"] == "lookup_blocked"], ["too-early"])
        self.assertEqual([e["call_id"] for e in report["events"] if e["event"] == "lookup_attempt"],
                         ["schedule", "filing"])
        self.assertEqual(report["events"][-1]["outcome"], "verified")

    async def test_ambiguous_schedule_or_failed_selection_does_not_authorize_old_receipt(self):
        self.save({"company": self.reference["company"], "receipt_no": self.receipt})
        rows = self.schedule["result"]["candidates"]
        rows.append({**rows[0], "company": "다른기업", "receipt_no": "20260101000002"})
        self.schedule["arguments"]["first_closing_only"] = False
        for count in (2, 0):
            with self.subTest(count=count):
                self.schedule["result"]["candidates"] = rows[:count]
                report = await self.ask([self.select(), [self.lookup()]], None)
                self.assertEqual(report["tool_calls"], 1)
                self.assertEqual(report["memory_write"], "unchanged")
                blocked, = [event for event in report["events"] if event["event"] == "lookup_blocked"]
                self.assertEqual((blocked["call_id"], blocked["reason"]), ("filing", "missing_target"))
