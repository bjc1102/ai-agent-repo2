import json
import re
from pathlib import Path
from unittest import TestCase

from runtime.filing_analysis import FilingAnalysis
from runtime.filing_validation import validate_filing
from runtime.memory import AnalysisUpdate, source_id
from tests.unit.test_filing_analysis import filing_example


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def fixture(path):
    return json.loads((FIXTURES / path).read_text(encoding="utf-8"))


class FilingValidationTests(TestCase):
    def setUp(self):
        self.target = fixture("reference/schedule.json")["result"]["candidates"][0]
        self.reference = fixture("reference/filing.json")
        self.load_filing("normal.json")

    def load_filing(self, filename):
        self.lookup = fixture(f"retrieval/{filename}")
        self.pages = {item["page"]: item for item in self.lookup["evidence"]}
        self.analysis = FilingAnalysis.model_validate(filing_example(filename))

    def validate(self, **overrides):
        inputs = dict(target=self.target, reference=self.reference, lookups=[self.lookup])
        return validate_filing(self.analysis, **{**inputs, **overrides})

    def change_page(self, page, pattern, replacement):
        # 바뀐 검색 사본도 실제 ID로 인용해 ID 검사 뒤의 표 검증까지 시험한다.
        item = self.pages[page]
        text, count = re.subn(pattern, replacement, item["text"], count=1)
        self.assertEqual(count, 1)
        old_id = item["source_id"]
        new_id = source_id(self.lookup["receipt_no"], page, text)
        item.update(text=text, source_id=new_id)
        for metric in (self.analysis.competition_ratio, self.analysis.commitment_ratio, self.analysis.offer_price):
            if metric and old_id in metric.source_ids:
                metric.source_ids[metric.source_ids.index(old_id)] = new_id

    def test_normal_values_and_independent_result(self):
        result = self.validate()
        self.assertEqual(result.issues, {})
        self.assertEqual(result.verified, self.analysis)
        self.analysis.competition_ratio.value = 1.0
        self.analysis.offer_price.source_ids.clear()
        self.assertEqual(result.verified.competition_ratio.value, 840.86)
        self.assertEqual(result.verified.offer_price.source_ids, [self.pages[30]["source_id"]])

    def test_commitment_uses_quantity_and_rounds_to_one_or_two_places(self):
        for value in (16.6, 16.61):
            self.analysis.commitment_ratio.value = value
            self.assertEqual(self.validate().verified, self.analysis)
        for value in (16.59, 16.62, 16.605, 17.0):
            with self.subTest(value=value):
                self.analysis.commitment_ratio.value = value
                self.assertEqual(self.validate().issues, {"commitment_ratio": "value_mismatch"})

    def test_recomputes_from_changed_reference_and_matching_rows(self):
        table = self.reference["commitment"]
        table["committed"][0]["shares"] = 27261595
        table["uncommitted"]["shares"] = 1054822398
        self.change_page(33, "14,459,500", "27,261,595")
        self.change_page(33, "1,067,624,493", "1,054,822,398")
        self.assertEqual(self.validate().issues, {"commitment_ratio": "value_mismatch"})
        self.analysis.commitment_ratio.value = 17.61
        self.assertEqual(self.validate().verified, self.analysis)

    def test_memo_cannot_override_quantity_or_supply_free_text_to_result(self):
        self.load_filing("commitment-mismatch.json")
        self.analysis = AnalysisUpdate(**self.analysis.model_dump(), pending=["편집 메모"], as_of=None)
        self.analysis.commitment_ratio.value = 61.6
        result = self.validate()
        self.assertEqual(result.issues, {"commitment_ratio": "value_mismatch"})
        self.assertIsNone(result.verified.commitment_ratio)
        self.assertEqual(result.verified.competition_ratio, self.analysis.competition_ratio)
        self.assertEqual(result.verified.offer_price, self.analysis.offer_price)
        self.assertNotIn("편집 메모", repr(result))
        self.assertNotIn("61.6", repr(result))
        self.analysis.commitment_ratio.value = 16.61
        self.assertEqual(self.validate().issues, {})

    def test_company_or_receipt_conflict_invalidates_whole_analysis(self):
        for field, value in (("company", "다른기업"), ("receipt_no", "20261030999999")):
            with self.subTest(field=field):
                self.load_filing("target-mismatch.json")
                self.assertEqual(self.validate().issues, {})
                setattr(self.analysis, field, value)
                result = self.validate()
                self.assertIsNone(result.verified)
                self.assertEqual(result.issues, {field: "target_mismatch"})

    def test_missing_selection_or_foreign_reference_never_uses_model_as_target(self):
        self.assertEqual(self.validate(target=None).issues, {"company": "missing_target"})
        self.assertIsNone(self.validate(target={"company": self.target["company"]}).verified)
        self.reference["receipt_no"] = "20261030999999"
        result = self.validate()
        self.assertIsNone(result.verified)
        self.assertEqual(result.issues, {"receipt_no": "target_mismatch"})

    def test_missing_or_malformed_reference_is_not_replaced_by_search(self):
        self.analysis.competition_ratio = None
        self.analysis.commitment_ratio = None
        self.reference["offer_price"]["unit"] = "달러/주"
        for reference in (None, self.target, self.reference):
            with self.subTest(reference=reference):
                result = self.validate(reference=reference)
                self.assertEqual(result.issues, {"offer_price": "missing_reference"})
                self.assertIsNone(result.verified.offer_price)

    def test_zero_denominator_and_inconsistent_reference_are_distinct_from_wrong_value(self):
        table = self.reference["commitment"]
        table["total"]["shares"] = 0
        self.assertEqual(self.validate().issues, {"commitment_ratio": "zero_denominator"})
        table["total"]["shares"] = 1
        self.assertEqual(self.validate().issues, {"commitment_ratio": "missing_reference"})
        del table["total"]
        self.assertEqual(self.validate().issues, {"commitment_ratio": "missing_reference"})

    def test_other_incorrect_model_values_do_not_discard_correct_ratio(self):
        self.analysis.offer_price.value = 23000
        self.analysis.competition_ratio.value = 28.64
        result = self.validate()
        self.assertEqual(result.issues, {"offer_price": "value_mismatch", "competition_ratio": "value_mismatch"})
        self.assertIsNone(result.verified.competition_ratio)
        self.assertIsNone(result.verified.offer_price)
        self.assertEqual(result.verified.commitment_ratio, self.analysis.commitment_ratio)

    def test_actual_cells_are_checked_even_when_expected_numbers_appear_elsewhere(self):
        # 26,500원은 희망 공모가 상단에도 있으므로 확정 공모가 행만 바꾼다.
        self.change_page(30, r"(주당 확정공모가액\s+)26,500원", r"\g<1>25,000원")
        self.change_page(31, r"840\.86", "840.87\n메모 840.86")
        self.change_page(33, "14,459,500", "14,459,501")
        result = self.validate()
        self.assertEqual(result.issues, {key: "evidence_mismatch" for key in
                                        ("offer_price", "competition_ratio", "commitment_ratio")})

    def test_missing_title_row_column_or_unit_is_insufficient_evidence(self):
        for page, pattern, field in (
            (31, "수요예측 참여내역", "competition_ratio"), (31, "합 계", "competition_ratio"),
            (32, "의무보유확약기간별", "commitment_ratio"), (33, "건수 +수량", "commitment_ratio"),
            (33, "건, 주, 원", "commitment_ratio"), (33, "6개월 확약", "commitment_ratio"),
            (30, "주당 확정공모가액", "offer_price"), (30, r"26,500원\n    확정", "offer_price"),
        ):
            with self.subTest(page=page, pattern=pattern):
                self.load_filing("normal.json")
                self.change_page(page, pattern, "누락")
                checks = {}
                self.assertEqual(self.validate(citation_checks=checks).issues, {field: "insufficient_evidence"})
                self.assertEqual(checks[field].problems, ["table_structure"])

    def test_citation_requires_all_relevant_pages_and_no_unrelated_sources(self):
        self.analysis.commitment_ratio.source_ids = [self.pages[33]["source_id"]]
        self.analysis.offer_price.source_ids = [self.pages[32]["source_id"]]
        self.analysis.competition_ratio.source_ids.append("p31-000000000000")
        checks = {}
        result = self.validate(citation_checks=checks)
        self.assertEqual(result.issues, {key: "insufficient_evidence" for key in
                                        ("offer_price", "competition_ratio", "commitment_ratio")})
        self.assertEqual(checks["commitment_ratio"].missing_pages, [32])
        self.assertEqual(checks["commitment_ratio"].unavailable_pages, [])
        self.assertEqual(checks["offer_price"].missing_pages, [30])
        self.assertEqual(checks["offer_price"].extra_pages, [32])
        self.assertEqual(checks["competition_ratio"].unknown_ids, ["p31-000000000000"])
        self.assertEqual(checks["competition_ratio"].problems, ["unknown_source_id"])

    def test_same_id_repetition_is_distinct_from_ambiguous_chunks_on_one_page(self):
        checks = {}
        metric = self.analysis.competition_ratio
        first, = metric.source_ids
        metric.source_ids.append(first)
        self.assertEqual(self.validate(citation_checks=checks).issues, {})
        check = checks["competition_ratio"]
        self.assertEqual(check.matched_pages, [31])
        self.assertEqual(check.problems, [])

        other = source_id(self.analysis.receipt_no, 31, "다른 표")
        self.lookup["evidence"].append({**self.pages[31], "text": "다른 표", "source_id": other})
        metric.source_ids.append(other)
        self.assertEqual(check.source_ids, [first, first])
        self.assertEqual(self.validate(citation_checks=checks).issues, {"competition_ratio": "insufficient_evidence"})
        self.assertEqual(checks["competition_ratio"].ambiguous_pages, [31])
        self.assertEqual(checks["competition_ratio"].problems, ["ambiguous_page"])

    def test_matching_total_is_optional_and_independent_of_company_and_page_numbers(self):
        company, receipt = "다른기업", "20260101000456"
        self.target.update(company=company, receipt_no=receipt)
        self.reference.update(company=company, receipt_no=receipt)
        self.reference["participation"]["page"] = 75
        self.reference["commitment"].update(heading_page=91, rows_page=92)
        self.lookup.update(company=company, receipt_no=receipt)
        self.analysis.company, self.analysis.receipt_no = company, receipt
        self.analysis.competition_ratio = self.analysis.offer_price = None
        ids = []
        for old, page in ((31, 75), (32, 91), (33, 92)):
            item = self.pages[old]
            ids.append(source_id(receipt, page, item["text"]))
            item.update(company=company, page=page, source_id=ids[-1])
        self.analysis.commitment_ratio.source_ids = ids
        checks = {}
        result = self.validate(citation_checks=checks)
        self.assertEqual(result.issues, {})
        check = checks["commitment_ratio"]
        self.assertEqual(check.source_ids, ids)
        self.assertEqual(check.supporting_pages, [75])
        self.assertEqual(check.problems, [])
        self.assertEqual(result.verified.commitment_ratio.source_ids, ids[1:])
        self.assertEqual(set(result.excerpts["commitment_ratio"]), {91, 92})
        self.assertEqual(self.analysis.commitment_ratio.source_ids, ids)

    def test_support_checks_the_cited_cell_against_both_reference_tables(self):
        self.analysis.commitment_ratio.source_ids.extend(self.analysis.competition_ratio.source_ids)
        checks = {}
        self.reference["participation"]["shares"] += 1
        self.assertEqual(self.validate(citation_checks=checks).issues, {"commitment_ratio": "evidence_mismatch"})
        self.assertEqual(checks["commitment_ratio"].conflicting_pages, [31])
        self.assertEqual(checks["commitment_ratio"].problems, ["support_mismatch"])
        # 보조 표와 일치해도 필수 표의 분모와 다르면 거부한다.
        self.change_page(31, "1,280,209,493", "1,280,209,494")
        self.assertEqual(self.validate().issues, {"commitment_ratio": "evidence_mismatch"})
        self.reference["participation"]["shares"] -= 1
        self.assertEqual(self.validate().issues, {"commitment_ratio": "evidence_mismatch"})

    def test_support_requires_the_cited_chunk_and_an_independent_total(self):
        other = "별도 메모 1,280,209,493주"
        key = source_id(self.analysis.receipt_no, 31, other)
        self.lookup["evidence"].append({**self.pages[31], "text": other, "source_id": key})
        self.analysis.commitment_ratio.source_ids.append(key)
        checks = {}
        self.assertEqual(self.validate(citation_checks=checks).issues, {"commitment_ratio": "insufficient_evidence"})
        self.assertEqual(checks["commitment_ratio"].extra_pages, [31])
        self.analysis.commitment_ratio.source_ids[-1] = self.pages[31]["source_id"]
        del self.reference["participation"]["shares"]
        self.assertEqual(self.validate().issues, {"commitment_ratio": "insufficient_evidence"})
        self.analysis.commitment_ratio.source_ids.pop()
        self.assertEqual(self.validate().issues, {})

    def test_verified_support_cannot_replace_a_required_page_or_override_a_wrong_value(self):
        metric = self.analysis.commitment_ratio
        metric.source_ids.append(self.pages[31]["source_id"])
        metric.value = 17.61
        self.assertEqual(self.validate().issues, {"commitment_ratio": "value_mismatch"})
        metric.value = 16.61
        self.change_page(33, "14,459,500", "14,459,501")
        self.assertEqual(self.validate().issues, {"commitment_ratio": "evidence_mismatch"})
        metric.source_ids.pop(0)
        self.assertEqual(self.validate().issues, {"commitment_ratio": "insufficient_evidence"})

    def test_support_is_not_inferred_from_another_verified_but_unrelated_metric(self):
        self.analysis.commitment_ratio.source_ids.extend(self.analysis.offer_price.source_ids)
        result = self.validate()
        self.assertEqual(result.issues, {"commitment_ratio": "insufficient_evidence"})
        self.assertIsNotNone(result.verified.offer_price)

    def test_citation_pages_come_from_reference_and_authenticated_sources(self):
        self.analysis.competition_ratio = self.analysis.commitment_ratio = None
        self.reference["offer_price"]["page"] = 78
        checks = {}
        self.analysis.offer_price.source_ids = ["p78-123456789abc"]
        self.validate(citation_checks=checks)
        price = checks["offer_price"]
        self.assertEqual(list(checks), ["offer_price"])
        self.assertEqual(price.required_pages, [78])
        self.assertEqual(price.matched_pages, [])
        self.assertEqual(price.missing_pages, [78])
        self.assertEqual(price.unavailable_pages, [78])
        self.assertEqual(price.problems, ["unknown_source_id", "missing_page", "unavailable_page"])

    def test_citations_are_unchecked_when_target_or_reference_is_missing(self):
        for inputs in ({"target": None}, {"reference": None}, {"reference": self.target}):
            with self.subTest(inputs=inputs):
                checks = {}
                self.validate(**inputs, citation_checks=checks)
                self.assertEqual(checks["offer_price"].source_ids, self.analysis.offer_price.source_ids)
                self.assertTrue(all(c.required_pages is None and not c.problems for c in checks.values()))

    def test_duplicate_price_rows_are_ambiguous_even_when_one_matches(self):
        self.change_page(30, "주당 확정공모가액", "주당 확정공모가액 20,000원\n주당 확정공모가액")
        result = self.validate()
        self.assertEqual(result.issues, {"offer_price": "insufficient_evidence"})
        self.assertIsNone(result.verified.offer_price)

    def test_only_current_matching_lookup_with_authentic_id_is_accepted(self):
        self.analysis.competition_ratio = self.analysis.commitment_ratio = None
        for change in ({"company": "다른기업"}, {"text": "다른 내용"}, {"source_id": "p30-000000000000"}):
            with self.subTest(change=change):
                lookup = {**self.lookup, "evidence": [{**self.pages[30], **change}]}
                self.assertEqual(self.validate(lookups=[lookup]).issues, {"offer_price": "insufficient_evidence"})
        self.lookup["receipt_no"] = "20261030999999"
        self.assertEqual(self.validate().issues, {"offer_price": "insufficient_evidence"})

    def test_same_filing_prior_citation_can_supply_follow_up_without_lookup(self):
        self.analysis.competition_ratio = self.analysis.commitment_ratio = None
        item = {"page": 30, "quote": self.pages[30]["text"], "retrieved_at": "2026-12-28T10:00:00+09:00"}
        previous = {**self.target, "evidence": [item]}
        self.assertEqual(self.validate(lookups=[], previous=previous).verified, self.analysis)
        for change in ({"company": "다른기업"}, {"receipt_no": "20261030999999"},
                       {"evidence": [{**item, "retrieved_at": None}]},
                       {"evidence": [{**item, "source_id": "p30-000000000000"}]}):
            with self.subTest(change=change):
                result = self.validate(lookups=[], previous={**previous, **change})
                self.assertEqual(result.issues, {"offer_price": "insufficient_evidence"})

    def test_same_filing_title_from_memory_and_rows_from_current_search(self):
        self.analysis.competition_ratio = self.analysis.offer_price = None
        title = self.pages[32]
        item = {"page": 32, "quote": title["text"], "source_id": title["source_id"],
                "retrieved_at": "2026-12-28T10:00:00+09:00"}
        previous = {**self.target, "evidence": [item]}
        self.lookup["evidence"] = [self.pages[33]]
        checks = {}
        self.assertEqual(self.validate(previous=previous, citation_checks=checks).verified, self.analysis)
        self.assertEqual(checks["commitment_ratio"].matched_pages, [32, 33])
        self.assertEqual(checks["commitment_ratio"].problems, [])
        item["receipt_no"] = "20261030999999"
        self.assertEqual(self.validate(previous=previous).issues, {"commitment_ratio": "insufficient_evidence"})
