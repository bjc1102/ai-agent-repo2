from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from agents import ModelSettings, OpenAIResponsesModel

from main import ModelCostResponsesModel, agent
from runtime.call_cost import estimate_cost


class ModelCostTests(IsolatedAsyncioTestCase):
    async def test_lookup_then_answer(self):
        record = SimpleNamespace(report={"stage": "model-cost", "state_before": None,
                                         "request": "다음 주 청약 중 하나를 골라줘. 수요예측은 어때?"},
                                 events=[])
        model = ModelCostResponsesModel(None, record)
        settings = ModelSettings(preserve_raw_usage=True)
        schedule = {"event": "tool_call", "name": "find_subscription_candidates", "status": "completed",
                    "result": {"candidates": [{"receipt_no": "20261201000001"}]}}
        with patch.object(OpenAIResponsesModel, "get_response", new_callable=AsyncMock) as send:
            async def call_settings(tools):
                await model.get_response(None, "test", settings, tools)
                resolved = send.await_args.args[2]
                self.assertEqual(resolved.extra_args["service_tier"], "default")
                return resolved.tool_choice, resolved.verbosity

            self.assertEqual(await call_settings([]), (None, "low"))
            self.assertEqual(await call_settings(agent.tools), ("required", None))
            record.events.append(schedule)
            self.assertEqual(await call_settings(agent.tools), ("required", None))
            record.events.append({"event": "tool_call", "name": "search_filing"})
            self.assertEqual(await call_settings(agent.tools), (None, "low"))
            record.events.clear()
            record.report["request"] = "다음 주 청약 일정 조회 방법을 알려줘"
            self.assertEqual(await call_settings(agent.tools), (None, "low"))
            record.report["request"] = "그 종목의 확정 공모가는 얼마야?"
            self.assertEqual(await call_settings(agent.tools), (None, "low"))
            record.report["state_before"] = {"company": "예시기업"}
            self.assertEqual(await call_settings(agent.tools), (None, "low"))

    def test_reported_tier_prices_cached_and_uncached_usage(self):
        usage = dict(service="model", model="gpt-6-luna", input_tokens=2000,
                     cached_input_tokens=500, cache_write_tokens=600, cache_write_12h_tokens=100,
                     output_tokens=100)
        standard = estimate_cost(**usage, service_tier="default")
        flex = estimate_cost(**usage, service_tier="flex")
        self.assertEqual(flex["amount"], standard["amount"] / 2)
        self.assertEqual(estimate_cost(**usage, service_tier=None)["status"], "unknown")
