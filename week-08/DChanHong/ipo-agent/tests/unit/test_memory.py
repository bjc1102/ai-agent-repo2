from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pydantic import ValidationError

from runtime.filing_analysis import CommitmentRatio, CompetitionRatio, OfferPrice
from runtime.memory import AnalysisAnswer, AnalysisUpdate, MemoryStore, analysis_to_save, source_id, verified_evidence


def partial_analysis():
    return {
        "company": "예시기업",
        "receipt_no": "20260101000001",
        "as_of": "2026-01-02T10:00:00+09:00",
        "evidence": [{"page": 8, "quote": "확정 공모가 10,000원"}],
        "pending": ["참여 건수는 조회한 공시 조각에서 확인하지 못했습니다."],
    }


class MemoryTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "memory.sqlite3"
        self.store = MemoryStore(self.path)

    def test_restores_partial_analysis_after_reopen(self):
        first, before = self.store.begin("user-a")
        self.assertIsNone(before)
        analysis = partial_analysis()
        status, after = self.store.finish("user-a", first, analysis)
        self.assertEqual(status, "saved")

        reopened = MemoryStore(self.path)
        second, restored = reopened.begin("user-a")
        self.assertGreater(second, first)
        self.assertEqual(restored, analysis)
        self.assertEqual(restored, after)

    def test_source_ids_are_derived_once_in_metric_order_and_not_serialized(self):
        receipt = "20260101000001"
        table = source_id(receipt, 7, "경쟁률과 확약 수량 표")
        amounts = source_id(receipt, 8, "확약 수량 행")
        price = source_id(receipt, 6, "주당 확정 공모가")
        update = AnalysisUpdate(
            company="예시기업", receipt_no=receipt, as_of=None, pending=[],
            competition_ratio=CompetitionRatio(value=25, unit="대 1", source_ids=[table]),
            commitment_ratio=CommitmentRatio(value=20, unit="%", source_ids=[table, amounts, table]),
            offer_price=OfferPrice(value=10000, unit="원/주", source_ids=[price]),
        )
        self.assertEqual(update.source_ids, [table, amounts, price])
        self.assertEqual(update.commitment_ratio.source_ids, [table, amounts, table])
        self.assertNotIn("source_ids", update.model_dump())
        self.assertNotIn("source_ids", AnalysisUpdate.model_json_schema()["properties"])

    def test_model_cannot_supply_an_independent_citation_list(self):
        with self.assertRaises(ValidationError) as error:
            AnalysisUpdate.model_validate({
                "company": "예시기업", "receipt_no": "20260101000001", "as_of": None, "pending": [],
                "competition_ratio": None, "commitment_ratio": None, "offer_price": None,
                "source_ids": [source_id("20260101000001", 7, "별도 인용")],
            })
        self.assertEqual(error.exception.errors()[0]["loc"], ("source_ids",))

    def test_table_pages_are_cited_from_original_rows_and_legacy_evidence_can_be_reused(self):
        previous = partial_analysis()
        company, receipt = previous["company"], previous["receipt_no"]
        previous["evidence"][0]["retrieved_at"] = previous["as_of"]
        price, = verified_evidence(previous)
        rows = [(32, "구분    신청수량(주)"), (33, "미확약  80\n합계   100")]
        ids = [source_id(receipt, page, text) for page, text in rows]
        searched_at = "2026-01-03T09:00:00+09:00"
        event = {
            "event": "tool_call", "name": "search_filing", "started_at": searched_at,
            "arguments": {"receipt_no": receipt}, "result": {
                "receipt_no": receipt, "evidence": [
                    {"company": company, "page": page, "text": text, "source_id": key}
                    for (page, text), key in zip(rows, ids, strict=True)
                ],
            },
        }
        analysis = AnalysisUpdate(
            company=company, receipt_no=receipt, as_of=None, pending=[],
            competition_ratio=None, offer_price=None,
            commitment_ratio=CommitmentRatio(value=20, unit="%", source_ids=[*ids, ids[1]]),
        )
        answer = AnalysisAnswer(answer="총 100주 중 미확약 80주를 제외하면 확약 비율은 20%입니다.", analysis=analysis)
        saved = analysis_to_save(answer, [event], previous, searched_at)
        self.assertTrue(saved["last_answer"].endswith("PDF 32쪽, 33쪽"))
        self.assertEqual(saved["evidence"][0], price)
        self.assertEqual([(e["page"], e["quote"]) for e in saved["evidence"][1:]], rows)
        self.assertTrue(all(e["retrieved_at"] == searched_at for e in saved["evidence"][1:]))

        follow_up = AnalysisAnswer(answer="확정 공모가는 10,000원입니다.", analysis=AnalysisUpdate(
            company=company, receipt_no=receipt, as_of=None, pending=[],
            competition_ratio=None, commitment_ratio=None,
            offer_price=OfferPrice(value=10000, unit="원/주", source_ids=[price["source_id"]]),
        ))
        reused = analysis_to_save(follow_up, [], saved, searched_at)
        self.assertTrue(reused["last_answer"].endswith("PDF 8쪽"))
        self.assertNotIn("32쪽", reused["last_answer"])
        self.assertEqual(reused["evidence"], saved["evidence"])

    def test_late_interruption_cannot_override_a_newer_target_or_success(self):
        old_number, _ = self.store.begin("a")
        current_number, _ = self.store.begin("a")
        target = {"company": "확인한 기업", "receipt_no": "20260101000002"}
        self.store.finish("a", current_number, None, interruption={**target, "pending": ["제외"]})
        status, _ = self.store.finish("a", old_number, None, interruption={})
        self.assertEqual(status, "superseded")
        next_number, saved, restored = MemoryStore(self.path).begin_with_interruption("a")
        self.assertEqual(restored, target)
        self.assertIsNone(saved)
        self.store.finish("a", next_number, partial_analysis())
        self.store.finish("a", current_number, None, interruption=target)
        _, saved, restored = self.store.begin_with_interruption("a")
        self.assertIsNone(restored)
        self.assertEqual(saved, partial_analysis())

    def test_late_analysis_cannot_clear_a_newer_unresolved_interruption(self):
        old, _ = self.store.begin("a")
        newer, _ = self.store.begin("a")
        self.store.finish("a", newer, None, interruption={})
        status, _ = self.store.finish("a", old, partial_analysis())
        self.assertEqual(status, "superseded")
        self.assertEqual(self.store.begin_with_interruption("a")[2], {})
        self.assertIsNone(self.store.begin_with_interruption("b")[2])

    def test_new_user_starts_without_another_users_analysis(self):
        first, _ = self.store.begin("user-a")
        self.store.finish("user-a", first, partial_analysis())

        _, before = self.store.begin("user-b")
        self.assertIsNone(before)

    def test_unresolved_request_keeps_last_analysis(self):
        first, _ = self.store.begin("user-a")
        self.store.finish("user-a", first, partial_analysis())

        second, before = self.store.begin("user-a")
        status, after = self.store.finish("user-a", second, None)
        self.assertEqual(status, "unchanged")
        self.assertEqual(after, before)
        self.assertEqual(after, partial_analysis())

    def test_late_completion_cannot_overwrite_newer_analysis(self):
        older, _ = self.store.begin("user-a")
        newer, _ = self.store.begin("user-a")
        latest = {
            **partial_analysis(),
            "company": "다른기업",
            "receipt_no": "20260101000002",
            "evidence": [],
            "pending": ["공시 조회 대기"],
        }
        self.store.finish("user-a", newer, latest)

        status, after = self.store.finish("user-a", older, partial_analysis())
        self.assertEqual(status, "superseded")
        self.assertEqual(after, latest)
        _, restored = MemoryStore(self.path).begin("user-a")
        self.assertEqual(restored, latest)
