from dataclasses import asdict
from unittest import TestCase

from runtime.output_policy import PolicyIssue, ValidationResult, decide_output


class OutputPolicyTests(TestCase):
    def test_verified_product_allows_only_explicitly_checked_fields(self):
        product = {"price": 12000, "stock": 0, "seller_note": "검증하지 않은 설명"}
        decision = decide_output(
            target=ValidationResult("product_id", "verified"),
            fields=[ValidationResult("price", "verified"), ValidationResult("stock", "verified")],
        )
        self.assertEqual(decision.outcome, "verified")
        self.assertEqual(decision.issues, ())
        self.assertTrue(decision.can_save)
        self.assertEqual({key: product[key] for key in decision.allowed_fields}, {"price": 12000, "stock": 0})

    def test_same_policy_handles_price_and_booking_date_mismatches(self):
        for target, valid, invalid, reason in (
            ("product_id", "stock", "price", "value_mismatch"),
            ("booking_id", "room_type", "check_in", "calendar_conflict"),
        ):
            with self.subTest(target=target):
                decision = decide_output(
                    target=ValidationResult(target, "verified"),
                    fields=[ValidationResult(valid, "verified"), ValidationResult(invalid, "mismatch", reason)],
                )
                self.assertEqual(decision.outcome, "partial_block")
                self.assertEqual(decision.allowed_fields, (valid,))
                self.assertTrue(decision.can_save)
                self.assertEqual(decision.issues, (PolicyIssue("partial", invalid, reason, "block"),))

    def test_wrong_target_blocks_everything_before_reading_field_results(self):
        def fields():
            self.fail("대상이 다를 때는 개별 항목을 심사하지 않아야 합니다.")
            yield

        decision = decide_output(target=ValidationResult("booking_id", "mismatch", "target_mismatch"),
                                 fields=fields())
        self.assertEqual(decision.outcome, "full_block")
        self.assertEqual(decision.allowed_fields, ())
        self.assertFalse(decision.can_save)
        self.assertEqual([asdict(issue) for issue in decision.issues], [
            {"scope": "full", "field": "booking_id", "reason": "target_mismatch", "action": "block"},
        ])

    def test_missing_or_unverified_target_holds_even_verified_fields(self):
        for target, key, reason in (
            (None, "target", "missing_target"),
            (ValidationResult("item_id", "unverified", "ambiguous_match"), "item_id", "ambiguous_match"),
        ):
            with self.subTest(target=target):
                decision = decide_output(target=target, fields=[ValidationResult("stock", "verified")])
                self.assertEqual(decision.outcome, "hold")
                self.assertEqual(decision.issues, (PolicyIssue("full", key, reason, "hold"),))
                self.assertEqual(decision.allowed_fields, ())
                self.assertFalse(decision.can_save)

    def test_missing_evidence_holds_only_the_affected_field(self):
        decision = decide_output(
            target=ValidationResult("booking_id", "verified"),
            fields=[ValidationResult("room_type", "verified"),
                    ValidationResult("breakfast", "unverified", "missing_reference")],
        )
        self.assertEqual(decision.outcome, "hold")
        self.assertEqual(decision.allowed_fields, ("room_type",))
        self.assertTrue(decision.can_save)
        self.assertEqual(decision.issues, (PolicyIssue("partial", "breakfast", "missing_reference", "hold"),))

    def test_block_and_hold_keep_separate_reasons_in_one_decision(self):
        decision = decide_output(
            target=ValidationResult("product_id", "verified"),
            fields=[
                ValidationResult("stock", "unverified", "insufficient_evidence"),
                ValidationResult("discount", "mismatch", "evidence_mismatch"),
                ValidationResult("currency", "verified"),
            ],
        )
        self.assertEqual(decision.outcome, "partial_block")
        self.assertEqual(decision.allowed_fields, ("currency",))
        self.assertEqual(decision.issues, (
            PolicyIssue("partial", "stock", "insufficient_evidence", "hold"),
            PolicyIssue("partial", "discount", "evidence_mismatch", "block"),
        ))

    def test_no_verified_field_never_permits_a_new_write(self):
        for fields, outcome in (
            ([], "hold"),
            ([ValidationResult("price", "mismatch", "value_mismatch")], "partial_block"),
            ([ValidationResult("occupancy", "unverified", "zero_denominator")], "hold"),
        ):
            with self.subTest(fields=fields):
                decision = decide_output(target=ValidationResult("id", "verified"), fields=fields)
                self.assertEqual(decision.outcome, outcome)
                self.assertTrue(decision.issues)
                self.assertEqual(decision.allowed_fields, ())
                self.assertFalse(decision.can_save)

    def test_duplicate_or_conflicting_results_never_expand_access(self):
        valid = ValidationResult("price", "verified")
        invalid = ValidationResult("price", "mismatch", "value_mismatch")
        target = ValidationResult("product_id", "verified")
        self.assertEqual(decide_output(target=target, fields=[valid, valid]).allowed_fields, ("price",))
        for results in ([valid, invalid], [invalid, valid, valid], [invalid, invalid]):
            with self.subTest(results=results):
                decision = decide_output(target=target, fields=[*results, ValidationResult("stock", "verified")])
                self.assertEqual(decision.outcome, "partial_block")
                self.assertEqual(decision.allowed_fields, ("stock",))
                self.assertEqual(decision.issues, (PolicyIssue("partial", "price", "value_mismatch", "block"),))

    def test_all_checks_for_one_field_must_pass_and_failures_keep_their_reasons(self):
        decision = decide_output(
            target=ValidationResult("booking_id", "verified"),
            fields=[
                ValidationResult("check_in", "unverified", "missing_timezone"),
                ValidationResult("check_in", "verified"),
                ValidationResult("check_in", "mismatch", "calendar_conflict"),
            ],
        )
        self.assertFalse(decision.can_save)
        self.assertEqual(decision.allowed_fields, ())
        self.assertEqual(decision.issues, (
            PolicyIssue("partial", "check_in", "missing_timezone", "hold"),
            PolicyIssue("partial", "check_in", "calendar_conflict", "block"),
        ))

    def test_rejects_ambiguous_status_and_free_text_in_metadata(self):
        for args in (
            ("", "verified"), ("price", "unknown"), ("stock", "verified", "value_mismatch"),
            ("stock", "mismatch"), ("price", "unverified", "모델이 생성한 답변 12000원"),
            ("price=12000", "verified"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                ValidationResult(*args)
