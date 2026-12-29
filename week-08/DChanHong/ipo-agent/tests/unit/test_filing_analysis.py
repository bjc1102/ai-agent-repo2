import json
from pathlib import Path
from unittest import TestCase

from agents import AgentOutputSchema
from pydantic import ValidationError

from runtime.filing_analysis import FilingAnalysis
from runtime.memory import source_id


RETRIEVAL = Path(__file__).resolve().parents[1] / "fixtures" / "retrieval"


def filing_example(filename="normal.json"):
    filing = json.loads((RETRIEVAL / filename).read_text(encoding="utf-8"))
    ids = {item["page"]: item["source_id"] for item in filing["evidence"]}
    return {
        "company": filing["evidence"][0]["company"],
        "receipt_no": filing["receipt_no"],
        "competition_ratio": {"value": 840.86, "unit": "대 1", "source_ids": [ids[31]]},
        "commitment_ratio": {"value": 16.61, "unit": "%", "source_ids": [ids[32], ids[33]]},
        "offer_price": {"value": 26500, "unit": "원/주", "source_ids": [ids[30]]},
    }


class FilingAnalysisTests(TestCase):
    def test_agents_sdk_round_trip_preserves_sources_per_metric(self):
        example = filing_example()
        schema = AgentOutputSchema(FilingAnalysis)
        self.assertTrue(schema.is_strict_json_schema())
        result = schema.validate_json(json.dumps(example, ensure_ascii=False))
        self.assertEqual(result.model_dump(mode="json"), example)
        spec = schema.json_schema()
        for obj in [spec, *spec["$defs"].values()]:
            self.assertFalse(obj["additionalProperties"])
            self.assertEqual(set(obj["required"]), set(obj["properties"]))

    def test_initial_analysis_and_price_only_follow_up_use_explicit_nulls(self):
        first = filing_example()
        first["offer_price"] = None
        self.assertIsNone(FilingAnalysis.model_validate(first).offer_price)
        follow_up = filing_example()
        follow_up.update(competition_ratio=None, commitment_ratio=None)
        result = FilingAnalysis.model_validate(follow_up)
        self.assertEqual(result.offer_price.value, 26500)
        self.assertIsNone(result.competition_ratio)
        self.assertIsNone(result.commitment_ratio)
        del first["offer_price"]
        with self.assertRaises(ValidationError):
            FilingAnalysis.model_validate(first)

    def test_accepts_a_generated_source_id_from_another_filing(self):
        receipt = "20260101000001"
        key = source_id(receipt, 8, "주당 확정공모가액 10,000원")
        result = FilingAnalysis(
            company="예시기업", receipt_no=receipt, competition_ratio=None, commitment_ratio=None,
            offer_price={"value": 10000, "unit": "원/주", "source_ids": [key]},
        )
        self.assertEqual(result.offer_price.source_ids, [key])

    def test_target_requires_a_company_and_fourteen_ascii_digits(self):
        for key, value in (("company", " \t"), ("receipt_no", "123"), ("receipt_no", "１" * 14),
                           ("receipt_no", 20261030000113)):
            with self.subTest(key=key, value=value), self.assertRaises(ValidationError):
                FilingAnalysis.model_validate({**filing_example(), key: value})

    def test_each_metric_requires_its_own_unit_and_at_least_one_source(self):
        for field, wrong_unit in (("competition_ratio", "%"), ("commitment_ratio", "대 1"), ("offer_price", "원")):
            for key, value in (("unit", wrong_unit), ("source_ids", []), ("source_ids", [" "]),
                               ("source_ids", ["p31-incorrect"]), ("source_ids", ["p0-0123456789ab"])):
                example = filing_example()
                example[field][key] = value
                with self.subTest(field=field, key=key, value=value), self.assertRaises(ValidationError):
                    FilingAnalysis.model_validate(example)

    def test_rejects_coercion_nonfinite_numbers_and_out_of_range_values(self):
        invalid = {
            "competition_ratio": [-1, True, "840.86", float("inf"), float("nan")],
            "commitment_ratio": [-0.01, 100.01, "16.6%", False],
            "offer_price": [0, -1, 26500.5, "26500", True],
        }
        for field, values in invalid.items():
            for value in values:
                example = filing_example()
                example[field]["value"] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    FilingAnalysis.model_validate(example)

    def test_zero_and_full_commitment_are_both_valid(self):
        for value in (0, 100):
            example = filing_example()
            example["commitment_ratio"]["value"] = value
            self.assertEqual(FilingAnalysis.model_validate(example).commitment_ratio.value, value)

    def test_rejects_unscoped_sources_and_additional_free_text(self):
        example = filing_example()
        with self.assertRaises(ValidationError):
            FilingAnalysis.model_validate({**example, "source_ids": example["offer_price"]["source_ids"]})
        example["offer_price"]["memo"] = "임의의 편집 메모"
        with self.assertRaises(ValidationError):
            FilingAnalysis.model_validate(example)

    def test_well_formed_mismatch_is_preserved_for_reference_check(self):
        example = filing_example("commitment-mismatch.json")
        example["commitment_ratio"]["value"] = 61.6
        result = FilingAnalysis.model_validate(example)
        self.assertEqual(result.commitment_ratio.value, 61.6)
        self.assertEqual(result.commitment_ratio.source_ids, example["commitment_ratio"]["source_ids"])
