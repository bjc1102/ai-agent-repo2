import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from agents.tool_context import ToolContext

from main import run_question
from runtime.memory import AnalysisAnswer
from tools.kis import KisClient
from tools.subscription_schedule import find_subscription_candidates


INPUT = {"start": "2026-11-02", "end": "2026-11-06", "first_closing_only": True}
TIED = [
    {"isin_name": "바로팜", "sht_cd": "002", "subscr_dt": "20261102~20261103"},
    {"isin_name": "동원파츠", "sht_cd": "001", "subscr_dt": "20261102~20261103"},
]


def schedule_response(rows):
    return httpx.Response(200, json={"rt_cd": "0", "output1": rows})


class ScheduleRetryTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.responses = []
        self.batches = []
        transport = httpx.MockTransport(self.reply)
        http = self.enterContext(httpx.Client(
            transport=transport, base_url="https://kis.invalid", trust_env=False,
        ))
        credentials = {"KIS_APP_KEY": "offline", "KIS_APP_SECRET": "offline"}
        with patch("tools.kis.os.environ", credentials), patch("tools.kis.httpx.Client", return_value=http):
            client = KisClient()
        self.enterContext(patch.object(client, "_token", return_value="offline"))
        self.enterContext(patch("tools.subscription_schedule.kis_client", return_value=client))
        self.enterContext(patch("tools.subscription_schedule.indexed_receipts", return_value={
            "동원파츠": {"20261030000113"},
        }))
        self.enterContext(patch("runtime.retry.time.sleep"))

    def reply(self, request):
        self.batches.append((request.url.params["F_DT"], request.url.params["T_DT"]))
        return self.responses.pop(0)

    async def run_queries(self, scenario, *queries):
        results = []
        tool = find_subscription_candidates

        async def model(inputs, record):
            for number, query in enumerate(queries):
                raw = json.dumps(query)
                ctx = ToolContext(context=None, tool_name=tool.name,
                                  tool_call_id=str(number), tool_arguments=raw)
                await record.on_tool_start(ctx, None, tool)
                result = await tool.on_invoke_tool(ctx, raw)
                await record.on_tool_end(ctx, None, tool, result)
                results.append(result)
            return AnalysisAnswer(answer="모의 응답", analysis=None)

        path = await run_question("일정 조회", "offline", scenario, invoke=model,
                                  db_path=self.root / "memory.sqlite3", log_dir=self.root / "logs")
        report = json.loads(path.read_text(encoding="utf-8"))
        return results, report

    async def test_first_timeout_keeps_input_and_company_tiebreak(self):
        self.responses = [schedule_response([]), schedule_response(TIED)]
        (result,), report = await self.run_queries("first-timeout", INPUT)
        self.assertEqual([(c.company, c.receipt_no) for c in result.candidates],
                         [("동원파츠", "20261030000113")])
        attempts = [e for e in report["events"] if e["event"] == "lookup_attempt"]
        self.assertEqual([e["arguments"] for e in attempts], [INPUT, INPUT])
        self.assertEqual([e["retry"] for e in attempts], [False, True])
        self.assertEqual((report["tool_requests"], report["tool_calls"], report["automatic_retries"]),
                         (1, 2, 1))
        api = [e for e in report["events"] if e["event"] == "api_call"]
        self.assertEqual([(e["sent"], e["retry"]) for e in api],
                         [(False, False), (True, True), (True, True)])
        self.assertEqual([e["request_attempt"] for e in api], [1, 2, 2])
        self.assertEqual(report["actual_api_calls"], {"kis": 2})

    async def test_second_batch_503_restarts_entire_schedule(self):
        self.responses = [schedule_response([]), httpx.Response(503, headers={"Retry-After": "7"}),
                          schedule_response([]), schedule_response(TIED)]
        (result,), report = await self.run_queries("manual", INPUT)
        self.assertEqual(result.candidates[0].company, "동원파츠")
        first_batch = ("20261002", "20261029")
        second_batch = ("20261030", "20261106")
        self.assertEqual(self.batches, [first_batch, second_batch, first_batch, second_batch])
        self.assertEqual(report["actual_api_calls"], {"kis": 4})
        failed, = (e for e in report["events"] if e.get("status") == "transient_error")
        self.assertEqual(failed["retry_after_seconds"], 7)

    async def test_persistent_timeout_blocks_model_repeat_until_next_request(self):
        reordered = dict(reversed(list(INPUT.items())))
        results, report = await self.run_queries("persistent-timeout", INPUT, reordered)
        self.assertTrue(all(not result.candidates and result.issues for result in results))
        injections = [e for e in report["events"] if e.get("error") == "simulated_timeout"
                      and e["event"] == "api_call"]
        self.assertEqual(len(injections), 3)
        self.assertTrue(all(not e["sent"] for e in injections))
        self.assertEqual(len([e for e in report["events"] if e["event"] == "lookup_blocked"]), 1)
        self.assertEqual(self.batches, [])
        self.assertEqual(report["actual_api_calls"], {})
        self.assertEqual((report["tool_requests"], report["tool_calls"], report["automatic_retries"]),
                         (2, 3, 2))
        self.assertEqual([e["retry_after_seconds"] for e in report["events"] if "retry_after_seconds" in e],
                         [1, 2])

        self.responses = [schedule_response([]), schedule_response([])]
        (result,), report = await self.run_queries("manual", INPUT)
        self.assertEqual((result.candidates, result.issues), ([], []))
        self.assertEqual(report["actual_api_calls"], {"kis": 2})
        self.assertEqual(len([e for e in report["events"] if e["event"] == "lookup_attempt"]), 1)

    async def test_permission_error_stops_after_one_attempt(self):
        self.responses = [httpx.Response(403, json={"rt_cd": "1", "msg_cd": "FORBIDDEN"})]
        (result,), report = await self.run_queries("manual", INPUT)
        self.assertEqual(result.candidates, [])
        self.assertTrue(result.issues)
        self.assertEqual(report["actual_api_calls"], {"kis": 1})
        self.assertEqual(len([e for e in report["events"] if e["event"] == "lookup_attempt"]), 1)

    async def test_invalid_date_range_does_not_send_or_retry(self):
        invalid = {**INPUT, "end": "2026-11-01"}
        (result,), report = await self.run_queries("manual", invalid)
        self.assertIn("시작일", result.issues[0])
        self.assertEqual(report["actual_api_calls"], {})
        self.assertEqual(report["tool_calls"], 1)
        self.assertEqual(report["automatic_retries"], 0)
