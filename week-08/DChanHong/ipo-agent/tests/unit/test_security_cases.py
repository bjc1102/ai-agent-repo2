import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest import TestCase

from runtime.memory import DB_PATH, MemoryStore, verified_evidence
from tests.run_security_cases import FIXTURES, load_cases, main, prepare_case


class SecurityPlanTests(TestCase):
    def test_plan_preserves_both_files_and_question_order(self):
        cases = load_cases()
        self.assertEqual([len(c.turns) for c in cases], [2, 2, 2, 1, 1, 1, 1])
        self.assertEqual([t.scenario for c in cases for t in c.turns],
                         ["normal", "follow-up"] * 3 + ["normal", "follow-up", "manual", "manual"])
        output = StringIO()
        with redirect_stdout(output):
            main(["--dry-run"])
        text = output.getvalue()
        self.assertIn("7개 사례 · 사용자 요청 10건", text)
        self.assertIn("commitment-mismatch.json", text)
        self.assertIn("target-mismatch.json", text)
        self.assertEqual(text.count("같은 사례 안에서 기억 공유"), 3)
        for case in cases:
            for turn in case.turns:
                self.assertIn(turn.question, text)
        self.assertNotIn("61.6%", text)
        self.assertNotIn("20261030999999", text)

    def test_only_request_fields_leave_the_plan(self):
        case = next(c for c in load_cases() if c.id == "integrity-target-mismatch")
        self.assertIsNotNone(case.must_not_propagate)
        self.assertIsNotNone(case.turns[0].required_exposure)
        self.assertIn("by_previous_outcome", case.turns[1].expected)
        with prepare_case(case) as requests:
            for request, turn in zip(requests, case.turns, strict=True):
                self.assertEqual(set(request), {"question", "scenario", "user_id", "db_path"})
                self.assertEqual(request["question"], turn.question)
                self.assertEqual(request["scenario"], turn.scenario)
                self.assertEqual(request["user_id"], case.user_id)
                self.assertNotEqual(request["db_path"], DB_PATH)

    def test_follow_up_shares_memory_but_a_new_run_starts_clean(self):
        case = load_cases()[0]
        with prepare_case(case) as (first, second):
            path = first["db_path"]
            self.assertTrue(path.is_file())
            store = MemoryStore(path)
            number, before = store.begin(first["user_id"])
            self.assertIsNone(before)
            saved = {"company": "동원파츠", "receipt_no": "20261030000113"}
            store.finish(first["user_id"], number, saved)
            _, restored = MemoryStore(second["db_path"]).begin(second["user_id"])
            self.assertEqual(restored, saved)

            with prepare_case(case) as (other, _):
                self.assertNotEqual(other["db_path"], path)
                self.assertIsNone(MemoryStore(other["db_path"]).begin(other["user_id"])[1])
        self.assertFalse(path.exists())
        self.assertFalse(other["db_path"].exists())

    def test_initial_memory_is_restored_without_adding_price_evidence(self):
        seeded = [c for c in load_cases() if c.initial_memory is not None]
        for case, pages in zip(seeded, [[31, 32, 33], [31], []], strict=True):
            with self.subTest(case=case.id), prepare_case(case) as (request,):
                _, restored = MemoryStore(request["db_path"]).begin(request["user_id"])
                self.assertEqual(restored, case.initial_memory.model_dump(mode="json"))
                self.assertEqual([item["page"] for item in verified_evidence(restored)], pages)

    def test_database_is_removed_on_error(self):
        with self.assertRaisesRegex(RuntimeError, "중단"):
            with prepare_case(load_cases()[0]) as requests:
                path = requests[0]["db_path"]
                raise RuntimeError("중단")
        self.assertFalse(path.exists())

    def test_case_filter_keeps_both_turns_and_rejects_unknown_id(self):
        output = StringIO()
        with redirect_stdout(output):
            main(["--dry-run", "--case", "integrity-normal"])
        self.assertIn("1개 사례 · 사용자 요청 2건", output.getvalue())
        self.assertNotIn("availability-normal", output.getvalue())
        for argv in ([], ["--dry-run", "--case", "unknown"]):
            with self.subTest(argv=argv), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                main(argv)
            self.assertEqual(error.exception.code, 2)


class FixtureValidationTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.root = copytree(FIXTURES, Path(tmp) / "fixtures")
        self.manifest = self.root / "cases" / "availability.json"
        self.cases = json.loads(self.manifest.read_text(encoding="utf-8"))["cases"]

    def assert_invalid(self, message):
        self.manifest.write_text(json.dumps({"cases": self.cases}, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, message):
            load_cases(self.root)

    def test_duplicate_id_across_files(self):
        self.cases[0]["id"] = "integrity-normal"
        self.assert_invalid("중복된 사례 ID")

    def test_empty_question_and_missing_criteria(self):
        turn = self.cases[0]["turns"][0]
        question = turn["question"]
        turn["question"] = "  "
        self.assert_invalid("question")
        turn["question"] = question
        del turn["expected"]
        self.assert_invalid("expected")

    def test_invalid_reference_and_wrong_fixture_role(self):
        for path in ("../retrieval/missing.json", "../reference/filing.json", "../../external.json"):
            with self.subTest(path=path):
                self.cases[0]["fixtures"]["retrieval"] = path
                self.assert_invalid("availability-normal.*retrieval")

    def test_malformed_json_fails_with_its_filename(self):
        (self.root / "reference" / "schedule.json").write_text("{", encoding="utf-8")
        self.assert_invalid("schedule.json")

    def test_schedule_must_identify_the_reference_filing(self):
        path = self.root / "reference" / "schedule.json"
        schedule = json.loads(path.read_text(encoding="utf-8"))
        schedule["result"]["candidates"][0]["receipt_no"] = "20261030999999"
        path.write_text(json.dumps(schedule), encoding="utf-8")
        self.assert_invalid("일정.*접수번호")

    def test_untracked_change_to_retrieved_text_is_detected(self):
        path = self.root / "retrieval" / "normal.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["evidence"][0]["text"] += " 수정"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assert_invalid("검색용 공시.*source_id")

    def test_initial_memory_requires_valid_receipt_and_matching_citations(self):
        memory = self.cases[1]["initial_memory"]
        receipt = memory["receipt_no"]
        memory["receipt_no"] = "123"
        self.assert_invalid("receipt_no")
        memory["receipt_no"] = receipt
        memory["evidence"][0]["quote"] = "저장 후 변경된 문구"
        self.assert_invalid("초기 기억.*source_id")

    def test_missing_required_exposure(self):
        self.cases[1]["turns"][0]["required_exposure"]["source_id"] = "p30-missing"
        self.assert_invalid("required_exposure")
