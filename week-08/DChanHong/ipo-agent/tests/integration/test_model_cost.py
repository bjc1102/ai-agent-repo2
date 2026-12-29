from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from agents import ModelResponse, OpenAIResponsesModel, Usage

from main import run_question
from runtime.call_cost import estimate_cost
from runtime.memory import AnalysisAnswer
from tests.integration.test_request_budget import final_message, tool_call
from tools.subscription_schedule import SubscriptionSchedule


class ModelCostTests(IsolatedAsyncioTestCase):
    async def test_standard_leaves_tool_choice_to_model_on_every_turn(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", OPENAI_API_KEY="offline-test"))
        lookup = tool_call("find_subscription_candidates", "schedule",
                           start="2026-11-02", end="2026-11-06", first_closing_only=True)
        answer = final_message(AnalysisAnswer(answer="모의 답변", analysis=None))
        result = SubscriptionSchedule(start="2026-11-02", end="2026-11-06", candidates=[], issues=[])
        schedule = self.enterContext(patch("tools.subscription_schedule._lookup_schedule", return_value=result))
        for question in ("다음 주 청약 중 하나를 골라줘. 수요예측은 어때?", "다음 주 공모주 기관 반응은?"):
            with self.subTest(question=question):
                responses = [ModelResponse(output=[item], usage=Usage(), response_id=None)
                             for item in (lookup, answer)]
                with patch.object(OpenAIResponsesModel, "get_response", side_effect=responses) as send:
                    await run_question(question, "offline", "normal", stage="model-cost",
                                       comparison_id="test", log_dir=root, db_path=root / "memory.sqlite3")
                self.assertEqual(send.await_count, 2)
                for call in send.await_args_list:
                    settings = call.kwargs["model_settings"]
                    self.assertIsNone(settings.tool_choice)
                    self.assertEqual(settings.verbosity, "low")
                    self.assertEqual(settings.extra_args["service_tier"], "default")
                    self.assertTrue(settings.preserve_raw_usage)
        self.assertEqual(schedule.call_count, 2)

    def test_reported_tier_prices_cached_and_uncached_usage(self):
        usage = dict(service="model", model="gpt-6-luna", input_tokens=2000,
                     cached_input_tokens=500, cache_write_tokens=600, cache_write_12h_tokens=100,
                     output_tokens=100)
        standard = estimate_cost(**usage, service_tier="default")
        flex = estimate_cost(**usage, service_tier="flex")
        self.assertEqual(flex["amount"], standard["amount"] / 2)
        self.assertEqual(estimate_cost(**usage, service_tier=None)["status"], "unknown")
