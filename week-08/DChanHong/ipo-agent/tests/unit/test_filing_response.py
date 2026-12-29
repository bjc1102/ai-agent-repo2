from datetime import date
from unittest import TestCase

from runtime.filing_analysis import FilingAnalysis
from runtime.filing_response import build_filing_response
from runtime.filing_validation import FilingValidation, validate_filing
from tests.unit.test_filing_analysis import filing_example
from tests.unit.test_filing_validation import fixture


class FilingResponseTests(TestCase):
    def setUp(self):
        self.target = fixture("reference/schedule.json")["result"]["candidates"][0]
        self.reference = fixture("reference/filing.json")
        self.lookup = fixture("retrieval/commitment-mismatch.json")
        self.analysis = FilingAnalysis.model_validate(filing_example("commitment-mismatch.json"))

    def response(self):
        checked = validate_filing(self.analysis, target=self.target, reference=self.reference, lookups=[self.lookup])
        return build_filing_response(checked, closes_on=date.fromisoformat(self.target["closes_on"]))

    def test_normal_uses_validated_metrics_and_selected_schedule(self):
        self.analysis.offer_price = None
        response = self.response()
        self.assertEqual(response.decision.outcome, "verified")
        self.assertEqual(response.analysis, self.analysis)
        for part in ("동원파츠", "2026-11-03", "840.86대 1", "16.61%", "31쪽, 32쪽, 33쪽", "rcpNo=20261030000113"):
            self.assertIn(part, response.answer)
        self.assertNotIn("편집 메모", response.answer)
        self.assertNotIn("30쪽", response.answer)

    def test_wrong_value_excludes_its_sources_and_preserves_other_metrics(self):
        self.analysis.commitment_ratio.value = 61.6
        response = self.response()
        self.assertEqual(response.decision.outcome, "partial_block")
        self.assertIsNone(response.analysis.commitment_ratio)
        self.assertIn("검증에 실패", response.answer)
        self.assertIn("840.86대 1", response.answer)
        self.assertIn("26,500원/주", response.answer)
        self.assertIn("30쪽, 31쪽", response.answer)
        for part in ("61.6", "32쪽", "33쪽", "편집 메모"):
            self.assertNotIn(part, repr(response))

    def test_wrong_target_discloses_no_analysis_or_link(self):
        self.analysis.receipt_no = "20261030999999"
        response = self.response()
        self.assertEqual(response.decision.outcome, "full_block")
        self.assertIsNone(response.analysis)
        self.assertIn("일치하지 않아", response.answer)
        for part in ("동원파츠", "2026", "840.86", "DART", "26,500"):
            self.assertNotIn(part, response.answer)

    def test_hold_explains_missing_basis_separately_from_mismatch(self):
        self.reference["commitment"]["total"]["shares"] = 0
        self.reference.pop("participation")
        response = self.response()
        self.assertEqual(response.decision.allowed_fields, ("offer_price",))
        for text in ("원본 표", "계산할 수 없습니다", "26,500원/주", "PDF 30쪽"):
            self.assertIn(text, response.answer)
        self.assertNotIn("검증에 실패", response.answer)

    def test_no_verified_value_or_missing_target_yields_only_a_notice(self):
        for result in (FilingValidation(None, {"receipt_no": "missing_target"}),
                       FilingValidation(FilingAnalysis(company="예시", receipt_no="20260101000001",
                                                       competition_ratio=None, commitment_ratio=None,
                                                       offer_price=None), {})):
            response = build_filing_response(result)
            self.assertEqual(response.decision.outcome, "hold")
            self.assertIsNone(response.analysis)
            self.assertTrue(response.answer)
            self.assertNotIn("DART", response.answer)

    def test_different_company_and_price_require_no_policy_changes(self):
        analysis = FilingAnalysis(
            company="예시기업", receipt_no="20260101000001", competition_ratio=None, commitment_ratio=None,
            offer_price={"value": 41500, "unit": "원/주", "source_ids": ["p78-100000000000"]},
        )
        response = build_filing_response(FilingValidation(analysis, {}))
        self.assertIn("예시기업", response.answer)
        self.assertIn("41,500원/주", response.answer)
        self.assertIn("PDF 78쪽", response.answer)
        self.assertNotIn("경쟁률", response.answer)
        self.assertNotIn("청약 마감", response.answer)
