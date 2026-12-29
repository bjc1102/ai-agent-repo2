from unittest import TestCase

from runtime.token_budget import TokenBudget


class TokenBudgetTests(TestCase):
    def test_inclusive_limit_and_observed_overshoot(self):
        budget = TokenBudget()
        budget.add(9000, 700)
        budget.add(250, 49)
        self.assertEqual(budget.used, 9999)
        self.assertFalse(budget.reached)
        budget.add(0, 1)
        self.assertTrue(budget.reached)
        over = TokenBudget(100)
        over.add(80, 35)
        self.assertEqual(over.snapshot()["cumulative_input_output_tokens"], 115)
        self.assertTrue(over.reached)

    def test_baseline_records_without_enforcing_and_requests_are_independent(self):
        baseline = TokenBudget(None)
        baseline.add(12000, 300)
        self.assertFalse(baseline.reached)
        self.assertEqual(baseline.used, 12300)
        self.assertEqual(TokenBudget().used, 0)

    def test_incomplete_or_invalid_usage_cannot_reduce_the_balance(self):
        budget = TokenBudget()
        budget.add(300, 40)
        for counts in ((None, None), (None, 20), (10, -1), (True, 20), (20.1, 11)):
            budget.add(*counts)
        self.assertEqual(budget.used, 340 + 20 + 10 + 20 + 11)
        self.assertEqual(budget.unmeasured_calls, 5)
        budget.add(10000, None)
        self.assertTrue(budget.reached)

    def test_invalid_limits_are_rejected(self):
        for value in (0, -1, False, 1.5, "10000"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                TokenBudget(value)
