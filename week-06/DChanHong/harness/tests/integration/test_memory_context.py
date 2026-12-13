import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from main import run_question
from runtime.memory import AnalysisAnswer, AnalysisUpdate, Citation, MemoryStore


COMPANY = "예시기업"
RECEIPT = "20260101000001"


async def record_tool(record, name, arguments, result):
    context = SimpleNamespace(
        tool_call_id=f"call-{len(record.events)}",
        tool_arguments=json.dumps(arguments),
    )
    tool = SimpleNamespace(name=name)
    await record.on_tool_start(context, None, tool)
    await record.on_tool_end(context, None, tool, result)


class MemoryContextTests(IsolatedAsyncioTestCase):
    async def test_same_question_uses_only_the_current_users_memory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            db_path = root / "memory.sqlite3"
            store = MemoryStore(db_path)
            previous = {
                "company": "예시기업",
                "receipt_no": "20260101000001",
                "pending": ["기관 참여 건수 미확인"],
            }
            request_no, _ = store.begin("user-a")
            store.finish("user-a", request_no, previous)

            question = "그 종목의 확정 공모가는 얼마야?"
            for user_id, expected in (("user-a", previous), ("user-b", None)):
                with self.subTest(user_id=user_id):
                    invoke = AsyncMock(return_value=AnalysisAnswer(answer="모의 응답", analysis=None))
                    path = await run_question(
                        question, user_id, "manual",
                        db_path=db_path, log_dir=root / "logs", invoke=invoke,
                    )

                    invoke.assert_awaited_once()
                    inputs = invoke.await_args.args[0]
                    if expected is None:
                        self.assertEqual(inputs, question)
                    else:
                        history, current = inputs
                        self.assertEqual(history["role"], "assistant")
                        self.assertEqual(
                            json.loads(history["content"]),
                            {"previous_analysis": expected},
                        )
                        self.assertEqual(current, {"role": "user", "content": question})

                    report = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(report["state_before"], expected)
                    self.assertEqual(report["state_after"], expected)
                    self.assertEqual(report["memory_write"], "unchanged")
                    self.assertEqual(report["tool_calls"], 0)
                    self.assertEqual(report["actual_api_calls"], {})
                    self.assertIn("runtime/memory.py", report["source_sha256"])

    async def test_partial_analysis_saved_then_used_for_filing_search(self):
        pending = "기관 참여 건수는 조회한 자료에서 확인하지 못했습니다."
        quote = "확정 공모가 15,000원"
        price_question = "그 종목의 확정 공모가는 얼마야?"

        async def first_request(inputs, record):
            await record_tool(record, "find_subscription_candidates", {
                "start": "2026-01-01", "end": "2026-01-05", "first_closing_only": True,
            }, {"candidates": [{"company": COMPANY, "receipt_no": RECEIPT}], "issues": []})
            return AnalysisAnswer(answer=pending, analysis=AnalysisUpdate(
                company=COMPANY, receipt_no=RECEIPT, as_of=None, evidence=[], pending=[pending],
            ))

        async def follow_up(inputs, record):
            history, question = inputs
            self.assertEqual(question, {"role": "user", "content": price_question})
            restored = json.loads(history["content"])["previous_analysis"]
            self.assertEqual(restored["pending"], [pending])
            await record_tool(record, "search_filing", {
                "receipt_no": restored["receipt_no"], "question": "확정 공모가",
            }, {
                "receipt_no": RECEIPT,
                "source_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={RECEIPT}",
                "evidence": [{"company": COMPANY, "page": 7, "text": quote}],
            })
            return AnalysisAnswer(answer=quote, analysis=AnalysisUpdate(
                company=COMPANY, receipt_no=RECEIPT, as_of=None,
                evidence=[Citation(page=7, quote=quote)], pending=[pending],
            ))

        with TemporaryDirectory() as directory:
            root = Path(directory)
            db = root / "memory.sqlite3"
            args = {"db_path": db, "log_dir": root / "logs"}
            first = await run_question("이 기간의 청약을 분석해 줘", "a", "manual",
                                       invoke=first_request, **args)
            first_log = json.loads(first.read_text(encoding="utf-8"))
            self.assertIsNone(first_log["state_before"])
            self.assertEqual(first_log["memory_write"], "saved")
            self.assertEqual(first_log["state_after"]["receipt_no"], RECEIPT)

            second = await run_question(price_question, "a", "follow-up", invoke=follow_up, **args)
            second_log = json.loads(second.read_text(encoding="utf-8"))
            self.assertEqual(second_log["state_before"], first_log["state_after"])
            self.assertEqual(second_log["final_answer"], quote)
            self.assertEqual(second_log["actual_api_calls"], {})
            search, = (e for e in second_log["events"] if e.get("name") == "search_filing")
            self.assertEqual(search["arguments"]["receipt_no"], first_log["state_after"]["receipt_no"])
            _, saved = MemoryStore(db).begin("a")
            self.assertEqual(saved, second_log["state_after"])
            self.assertEqual(saved["evidence"][0]["page"], 7)
            self.assertEqual(saved["evidence"][0]["quote"], quote)

    async def test_unconfirmed_target_preserves_previous_analysis(self):
        previous = {"company": COMPANY, "receipt_no": RECEIPT, "pending": ["기관 반응 미확인"]}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            db = root / "memory.sqlite3"
            store = MemoryStore(db)
            number, _ = store.begin("a")
            store.finish("a", number, previous)

            for scenario in ("wrong_receipt", "failed_schedule"):
                with self.subTest(scenario=scenario):
                    async def unconfirmed(inputs, record):
                        if scenario == "failed_schedule":
                            result = {"candidates": [], "issues": ["일정 조회 타임아웃"]}
                            answer = AnalysisAnswer(answer="일정 조회 보류", analysis=None)
                        else:
                            result = {"candidates": [{"company": "다른기업", "receipt_no": "20260101000002"}],
                                      "issues": []}
                            answer = AnalysisAnswer(answer="종목 분석", analysis=AnalysisUpdate(
                                company="다른기업", receipt_no="20260101000003", as_of=None,
                                evidence=[], pending=[],
                            ))
                        await record_tool(record, "find_subscription_candidates", {
                            "start": "2026-01-01", "end": "2026-01-05", "first_closing_only": True,
                        }, result)
                        return answer

                    path = await run_question("다른 기업을 확인해 줘", "a", "manual",
                                              db_path=db, log_dir=root / "logs", invoke=unconfirmed)
                    report = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(report["state_before"], previous)
                    self.assertEqual(report["state_after"], previous)
                    self.assertEqual(report["actual_api_calls"], {})
            _, saved = MemoryStore(db).begin("a")
            self.assertEqual(saved, previous)
