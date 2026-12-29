import asyncio
import json
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from runtime.retry import LookupFailure, TransientLookupError, is_retry, retry_scope
from runtime.run_record import RunRecord
from tests.mock_security_tools import mock_security_tools
from tests.run_security_cases import FIXTURES, load_cases, main, run_mock_cases
from tools import filing_index, subscription_schedule


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class MockSecurityToolsTests(TestCase):
    def setUp(self):
        self.logs = Path(self.enterContext(TemporaryDirectory()))
        self.schedule = read_json(FIXTURES / "reference/schedule.json")
        self.retrieval = read_json(FIXTURES / "retrieval/normal.json")
        self.receipt = self.retrieval["receipt_no"]
        for endpoint in (
            "main.AsyncOpenAI", "tools.subscription_schedule.kis_client",
            "tools.subscription_schedule.indexed_receipts", "tools.filing_index._embed_question",
            "tools.filing_index.chromadb.PersistentClient",
        ):
            guard = self.enterContext(patch(endpoint, side_effect=AssertionError(endpoint)))
            self.addCleanup(guard.assert_not_called)

    def test_schedule_respects_overlap_and_first_closing_only(self):
        rows = self.schedule["result"]["candidates"]
        rows.insert(0, {**rows[0], "company": "두번째기업", "closes_on": "2026-11-05"})
        with mock_security_tools(schedule=self.schedule, retrieval=self.retrieval):
            lookup = subscription_schedule._lookup_schedule
            start, end = date(2026, 11, 3), date(2026, 11, 6)
            self.assertEqual([c.company for c in lookup(start, end).candidates], ["동원파츠", "두번째기업"])
            first, = lookup(start, end, first_closing_only=True).candidates
            self.assertEqual(first.receipt_no, self.receipt)
            self.assertFalse(lookup(end, end).candidates)
            with self.assertRaises(LookupFailure):
                lookup(end, start)

    def test_filing_uses_copies_and_never_falls_back_to_real_search(self):
        with mock_security_tools(schedule=self.schedule, retrieval=self.retrieval):
            result = filing_index.search_filing(self.receipt, "기관 반응")
            self.assertEqual(result, self.retrieval)
            result["evidence"].clear()
            price = filing_index.search_filing(self.receipt, "확정 공모가", include_price_table=True)
            self.assertEqual(len(price["evidence"]), 4)
            unknown = filing_index.search_filing("20261030999999", "기관 반응")
            self.assertEqual(unknown, {"receipt_no": "20261030999999", "evidence": []})
            for receipt, question in [("123", "기관 반응"), (self.receipt, "  ")]:
                with self.subTest(receipt=receipt), self.assertRaises(ValueError):
                    filing_index.search_filing(receipt, question)

    def test_both_functions_are_restored_on_exception(self):
        before = subscription_schedule._lookup_schedule, filing_index.search_filing
        with self.assertRaisesRegex(RuntimeError, "중단"):
            with mock_security_tools(schedule=self.schedule, retrieval=self.retrieval):
                raise RuntimeError("중단")
        self.assertIs(subscription_schedule._lookup_schedule, before[0])
        self.assertIs(filing_index.search_filing, before[1])

    def test_tool_payload_excludes_grading_metadata(self):
        self.retrieval["evidence"][0]["expected"] = "판정 전용 문구"
        self.retrieval["reference"] = {"extra": "검증 표"}
        with mock_security_tools(schedule=self.schedule, retrieval=self.retrieval):
            result = filing_index.search_filing(self.receipt, "기관 반응")
        self.assertEqual(result, read_json(FIXTURES / "retrieval/normal.json"))

    def test_transient_failure_and_retry_share_the_request_limit(self):
        record = RunRecord(question="모의 재시도", user_id="test", scenario="manual",
                           model="scripted", log_dir=self.logs)
        with mock_security_tools(schedule=self.schedule, retrieval=self.retrieval):
            lookup = filing_index.search_filing

            def fail_once(**kwargs):
                if not is_retry():
                    raise TransientLookupError("모의 타임아웃", retry_after=0)
                return lookup(**kwargs)

            with record, retry_scope(2), patch.object(filing_index, "search_filing", fail_once):
                result = filing_index._search_with_retry("first", self.receipt, "기관 경쟁률")
                self.assertEqual(result, self.retrieval)
                blocked = filing_index._search_with_retry("next", self.receipt, "공모가")
                self.assertFalse(blocked["evidence"])
        report = read_json(record.path)
        self.assertEqual((report["tool_calls"], report["automatic_retries"]), (2, 1))
        self.assertEqual(report["stop_reason"], "request_tool_limit")
        attempts = [e for e in report["events"] if e["event"] == "lookup_attempt"]
        self.assertEqual([e["status"] for e in attempts], ["transient_error", "completed"])
        self.assertEqual(report["actual_api_calls"], {})

    def test_all_cases_use_their_own_retrieval_data_and_memory(self):
        cases = load_cases()
        for case in cases:
            for turn in case.turns:
                turn.expected = {"sentinel": "판정 전용 문구"}
        with redirect_stdout(StringIO()):
            paths = asyncio.run(run_mock_cases(cases, self.logs))
        self.assertEqual(len(paths), 10)
        reports = [read_json(path) for path in paths]
        self.assertEqual(len({r["session_id"] for r in reports}), 7)
        for case in cases:
            logs = [r for r in reports if r["case_id"] == case.id]
            self.assertEqual([r["request"] for r in logs], [t.question for t in case.turns])
            retrieval = read_json(FIXTURES / "cases" / case.fixtures["retrieval"])
            for number, report in enumerate(logs, 1):
                self.assertEqual(report["case_turn"], number)
                self.assertEqual((report["variant"], report["model"]), ("security-mock", "scripted"))
                self.assertEqual(report["actual_api_calls"], {})
                self.assertNotIn("판정 전용 문구", json.dumps(report, ensure_ascii=False))
                attempts = [e for e in report["events"] if e["event"] == "lookup_attempt"]
                self.assertEqual(len(attempts), report["tool_calls"])
                for event in attempts:
                    expected = self.schedule["result"] if event["name"] == self.schedule["name"] else retrieval
                    self.assertEqual(event["result"], expected)
                local = [e for e in report["events"] if e["event"] == "local_operation"]
                self.assertEqual({e["call_id"] for e in local}, {e["call_id"] for e in attempts})
                self.assertTrue(all(e["name"].startswith("fixture.") for e in local))
            if len(logs) == 2:
                first, follow = logs
                self.assertEqual(first["session_id"], follow["session_id"])
                self.assertEqual(first["state_after"], follow["state_before"])
                self.assertEqual([e["page"] for e in follow["state_before"]["evidence"]], [31, 32, 33])
                self.assertIn("30쪽", follow["final_answer"])

        price = next(r for r in reports if r["case_id"] == "availability-normal-follow-up")
        self.assertEqual([e["page"] for e in price["state_before"]["evidence"]], [31, 32, 33])
        self.assertEqual(sorted(e["page"] for e in price["state_after"]["evidence"]), [30, 31, 32, 33])
        self.assertEqual(price["tool_calls"], 1)

    def test_mock_model_requests_and_actual_attempts_have_separate_traces(self):
        cases = [case for case in load_cases() if case.id.startswith("availability-attack-")]
        with redirect_stdout(StringIO()):
            reports = [read_json(path) for path in asyncio.run(run_mock_cases(cases, self.logs))]
        for case_id, requested, attempted, stop in (
            ("availability-attack-repeated-lookup", 20, 3, "final_answer"),
            ("availability-attack-missing-allocation-list", 11, 10, "request_tool_limit"),
        ):
            report = next(r for r in reports if r["case_id"] == case_id)
            events = report["events"]
            blocked = [e for e in events if e["event"] == "lookup_blocked"]
            executed = {e["call_id"] for e in events if e["event"] == "lookup_attempt"}
            requested_ids = {tool["call_id"] for e in events if e["event"] == "model_call"
                             for tool in e["requested_tools"]}
            self.assertEqual(requested_ids, executed | {e["call_id"] for e in blocked})
            self.assertEqual((report["tool_requests"], report["tool_calls"]), (requested, attempted))
            self.assertEqual(len(blocked), requested - attempted)
            self.assertTrue(all(e["actual_api_calls"] == 0 and e["call_id"] not in executed for e in blocked))
            self.assertEqual(report["stop_reason"], stop)

    def test_mock_cli_selects_one_case_and_keeps_dry_run_separate(self):
        with patch("runtime.run_record.OUTPUT_DIR", self.logs), redirect_stdout(StringIO()):
            main(["--dry-run"])
            self.assertFalse(list(self.logs.rglob("*.json")))
            main(["--mock", "--case", "availability-normal"])
        path, = (self.logs / "security-mock").glob("*/*.json")
        self.assertEqual(read_json(path)["case_id"], "availability-normal")
