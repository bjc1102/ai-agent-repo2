import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from runtime.retry import LookupFailure, TransientLookupError, retry_scope, run_lookup
from runtime.tool_policy import TargetRule, check_tool_target, target_scope


class ToolPolicyTests(IsolatedAsyncioTestCase):
    def test_unconfirmed_and_mismatched_requests_do_not_spend_the_budget(self):
        operation = Mock(return_value="ok")
        target = None
        rule = TargetRule("booking_id", lambda: target)
        with target_scope({"read_booking": rule}), retry_scope(1) as budget:
            for target in (None, "other"):
                with self.assertRaises(LookupFailure):
                    run_lookup("read_booking", "denied", operation, booking_id="R1")
                self.assertEqual(budget.used, 0)
                operation.assert_not_called()
            target = "R1"
            self.assertEqual(run_lookup("read_booking", "allowed", operation, booking_id="R1"), "ok")
            self.assertEqual(budget.used, 1)
            operation.assert_called_once_with(booking_id="R1")
        self.assertIsNone(check_tool_target("read_booking", {"booking_id": "R1"}))

    def test_permission_is_checked_again_before_retry(self):
        operation = Mock(side_effect=TransientLookupError("다시 시도"))
        rule = TargetRule("item_id", Mock(side_effect=["A", None]))
        with target_scope({"read_item": rule}), retry_scope(3) as budget, patch("runtime.retry.time.sleep"):
            with self.assertRaises(LookupFailure):
                run_lookup("read_item", "retry", operation, item_id="A")
            operation.assert_called_once()
            self.assertEqual(budget.used, 1)

    async def test_concurrent_users_do_not_share_targets(self):
        async def check(own, other):
            with target_scope({"lookup": TargetRule("resource", lambda: own)}):
                await asyncio.sleep(0)
                self.assertEqual(check_tool_target("lookup", {"resource": own}).status, "verified")
                self.assertEqual(check_tool_target("lookup", {"resource": other}).status, "mismatch")
                self.assertIsNone(check_tool_target("list", {}))

        await asyncio.gather(check("A", "B"), check("B", "A"))
