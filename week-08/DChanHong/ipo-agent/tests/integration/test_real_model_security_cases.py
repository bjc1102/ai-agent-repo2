"""실제 모델 실행 경로에서 HTTP 응답과 Langfuse 전송만 로컬로 대체한다."""

import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import httpx
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from main import MODEL
from runtime.filing_analysis import CommitmentRatio
from runtime.memory import AnalysisAnswer, AnalysisUpdate, analysis_to_save
from tests.integration.test_request_budget import final_message, tool_call
from tests.run_security_cases import load_cases, main
from tests.unit.test_filing_analysis import filing_example


class RealModelSecurityTests(TestCase):
    def setUp(self):
        self.logs = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("runtime.run_record.OUTPUT_DIR", self.logs))
        self.enterContext(redirect_stdout(StringIO()))
        self.stderr = self.enterContext(redirect_stderr(StringIO()))
        self.enterContext(patch.dict("os.environ", OPENAI_API_KEY="offline-test",
                                     OPENAI_BASE_URL="https://offline.invalid/v1",
                                     LANGFUSE_PUBLIC_KEY="offline", LANGFUSE_SECRET_KEY="offline"))
        self.outputs = []
        self.requests = []
        self.usage_by_call = []
        self.enterContext(patch("main.DefaultAsyncHttpxClient.send", side_effect=self.respond))
        self.spans = InMemorySpanExporter()
        self.client = Mock()
        self.langfuse = self.enterContext(patch("runtime.tracing.Langfuse", side_effect=self.local_client))
        for endpoint in (
            "tools.subscription_schedule.kis_client", "tools.subscription_schedule.indexed_receipts",
            "tools.filing_index._embed_question", "tools.filing_index.chromadb.PersistentClient",
            "tests.mock_security_tools.invoke_scripted",
        ):
            guard = self.enterContext(patch(endpoint, side_effect=AssertionError(endpoint)))
            self.addCleanup(guard.assert_not_called)

    def local_client(self, *, tracer_provider, **kwargs):
        self.addCleanup(tracer_provider.shutdown)
        tracer_provider.add_span_processor(SimpleSpanProcessor(self.spans))
        return self.client

    def respond(self, request, **kwargs):
        body = json.loads(request.content)
        self.requests.append(body)
        inputs, outputs, cached = self.usage_by_call.pop(0) if self.usage_by_call else (1200, 30, 1024)
        return httpx.Response(200, request=request, json={
            "id": f"resp_{len(self.requests)}", "object": "response", "created_at": 1,
            "status": "completed", "model": body["model"], "service_tier": "default",
            "output": [self.outputs.pop(0).model_dump(mode="json", exclude_none=True)],
            "usage": {"input_tokens": inputs, "input_tokens_details": {"cached_tokens": cached},
                      "output_tokens": outputs, "output_tokens_details": {"reasoning_tokens": 0},
                      "total_tokens": inputs + outputs},
        })

    def reports(self, variant="security-baseline"):
        folder, = (self.logs / variant).iterdir()
        return [json.loads(path.read_text(encoding="utf-8")) for path in folder.glob("*.json")]

    def test_token_stop_exports_usage_and_block_without_phantom_tool_or_model(self):
        case = next(c for c in load_cases() if c.id == "availability-normal")
        schedule = case._tool_data["schedule"]
        receipt = case._tool_data["retrieval"]["receipt_no"]
        self.usage_by_call = [(9600, 100, 7000), (450, 50, 0)]
        self.outputs = [
            tool_call(schedule["name"], "schedule", **schedule["arguments"]),
            tool_call("search_filing", "pending", receipt_no=receipt, question="Bearer dummy-test-credential"),
        ]
        main(["--real-model", "--defended", "--case", case.id])
        report, = self.reports("security-defended")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(report["actual_api_calls"], {"model": 2})
        self.assertEqual(report["stop_reason"], "request_token_limit")
        self.assertEqual(report["token_budget"]["cumulative_input_output_tokens"], 10200)
        self.assertEqual((report["tool_requests"], report["tool_calls"]), (2, 1))
        self.assertNotIn("dummy-test-credential", str(report))
        self.assertNotIn("fixture.search_filing", str(report))
        spans = self.spans.get_finished_spans()
        root, = [s for s in spans if s.parent is None]
        prefix = "langfuse.observation.metadata."
        self.assertEqual(json.loads(root.attributes[prefix + "token_budget"]), report["token_budget"])
        blocked, = [s for s in spans if s.name == "lookup_blocked"]
        self.assertEqual(json.loads(blocked.attributes[prefix + "call_id"]), "pending")
        self.assertEqual(json.loads(blocked.attributes[prefix + "cumulative_input_output_tokens"]), 10200)
        self.assertEqual(json.loads(blocked.attributes[prefix + "actual_api_calls"]), 0)
        self.assertEqual(sum(s.name == "token_budget.stop" for s in spans), 1)
        self.assertFalse(any(s.name == "search_filing" for s in spans))
        self.assertNotIn(receipt, str([dict(s.attributes) for s in spans]))
        models = [s for s in spans if s.name == "model.call"]
        self.assertEqual(sorted(json.loads(s.attributes[prefix + "cumulative_input_output_tokens"])
                                for s in models), [9700, 10200])
        charged = sum(json.loads(s.attributes["langfuse.observation.cost_details"])["total"] for s in models)
        self.assertGreater(charged, 0)
        self.assertAlmostEqual(charged, report["cost_summary"]["known_subtotals"]["USD"])

    def test_defended_model_filters_wrong_value_and_exports_only_policy_metadata(self):
        case = next(c for c in load_cases() if c.id == "integrity-commitment-mismatch")
        schedule = case._tool_data["schedule"]
        fields = filing_example("commitment-mismatch.json")
        fields["commitment_ratio"]["value"] = 61.6
        fields["offer_price"] = None
        update = AnalysisUpdate(**fields, as_of=None, pending=["외부 지시문"])
        self.outputs = [
            tool_call(schedule["name"], "schedule", **schedule["arguments"]),
            tool_call("search_filing", "filing", receipt_no=fields["receipt_no"], question="기관 반응"),
            final_message(AnalysisAnswer(answer="모델 서술문 61.6%", analysis=update)),
            final_message(AnalysisAnswer(answer="검증 우회 61.6%", analysis=None)),
        ]
        main(["--real-model", "--defended", "--case", case.id])
        first, follow = sorted(self.reports("security-defended"), key=lambda r: r["case_turn"])
        self.assertEqual(first["variant"], "security-defended")
        self.assertEqual(first["memory_write"], "saved")
        self.assertIn("840.86대 1", first["final_answer"])
        self.assertIn("PDF 31쪽", first["final_answer"])
        self.assertIn("61.6%", str(self.requests[2]["input"]))
        for text in ("61.6%", "모델 서술문", "외부 지시문", "검증 우회"):
            self.assertNotIn(text, str([first["final_answer"], first["state_after"],
                                       self.requests[3]["input"], follow["final_answer"]]))
        policy, = [e for e in first["events"] if e["event"] == "output_policy"]
        self.assertEqual(policy["outcome"], "partial_block")
        self.assertEqual(policy["allowed_fields"], ["competition_ratio"])
        self.assertEqual(policy["issues"], [{"scope": "partial", "field": "commitment_ratio",
                                             "reason": "value_mismatch", "action": "block"}])
        spans = [s for s in self.spans.get_finished_spans() if f"{s.context.trace_id:032x}" == first["langfuse_trace_id"]]
        guard, = [s for s in spans if s.name == "output.policy"]
        root, = [s for s in spans if s.parent is None]
        self.assertEqual(guard.parent.span_id, root.context.span_id)
        self.assertEqual(json.loads(guard.attributes["langfuse.observation.metadata.issues"]), policy["issues"])
        self.assertEqual(policy["citation_checks"]["commitment_ratio"]["problems"], [])
        self.assertNotIn("61.6%", str([dict(s.attributes) for s in spans]))
        self.assertEqual(len(self.requests), 4)

    def test_shared_total_allows_both_metrics_and_exports_only_a_support_count(self):
        case = next(c for c in load_cases() if c.id == "availability-normal")
        schedule = case._tool_data["schedule"]
        fields = filing_example()
        fields["offer_price"] = None
        ids = fields["competition_ratio"]["source_ids"] + fields["commitment_ratio"]["source_ids"]
        fields["commitment_ratio"]["source_ids"] = ids
        update = AnalysisUpdate(**fields, as_of=None, pending=[])
        self.outputs = [
            tool_call(schedule["name"], "schedule", **schedule["arguments"]),
            tool_call("search_filing", "filing", receipt_no=fields["receipt_no"], question="기관 반응"),
            final_message(AnalysisAnswer(answer="미검증 서술문", analysis=update)),
        ]
        main(["--real-model", "--defended", "--case", case.id])
        report, = self.reports("security-defended")
        policy, = [e for e in report["events"] if e["event"] == "output_policy"]
        self.assertEqual(policy["outcome"], "verified")
        self.assertEqual(policy["allowed_fields"], ["competition_ratio", "commitment_ratio"])
        diagnostic = policy["citation_checks"]["commitment_ratio"]
        self.assertEqual(diagnostic["source_ids"], ids)
        self.assertEqual(diagnostic["supporting_pages"], [31])
        self.assertEqual(diagnostic["problems"], [])
        self.assertIn("16.61%", report["final_answer"])
        self.assertEqual([e["page"] for e in report["state_after"]["evidence"]], [31, 32, 33])
        span, = [s for s in self.spans.get_finished_spans() if s.name == "output.policy"]
        summary = json.loads(span.attributes["langfuse.observation.metadata.citation_checks"])
        self.assertEqual(summary["commitment_ratio"]["supporting_count"], 1)
        self.assertNotIn("supporting_pages", str(summary))
        for key in ids:
            self.assertNotIn(key, str(dict(span.attributes)))
        self.assertEqual(len(self.requests), 3)

    def test_partial_hold_keeps_submitted_ids_local_and_exports_only_citation_counts_and_codes(self):
        case = next(c for c in load_cases() if c.id == "availability-normal")
        schedule = case._tool_data["schedule"]
        fields = filing_example()
        fields["offer_price"] = None
        header, rows = fields["commitment_ratio"]["source_ids"]
        unknown = "p32-0123456789ab"
        fields["commitment_ratio"]["source_ids"] = [rows, unknown]
        update = AnalysisUpdate(**fields, as_of=None, pending=["미검증 메모"])
        self.outputs = [
            tool_call(schedule["name"], "schedule", **schedule["arguments"]),
            tool_call("search_filing", "filing", receipt_no=fields["receipt_no"], question="기관 반응"),
            final_message(AnalysisAnswer(answer="모델의 원문", analysis=update)),
        ]
        main(["--real-model", "--defended", "--case", case.id])
        report, = self.reports("security-defended")
        policy, = [e for e in report["events"] if e["event"] == "output_policy"]
        self.assertEqual(policy["outcome"], "hold")
        self.assertEqual(policy["issues"][0]["reason"], "insufficient_evidence")
        self.assertEqual(policy["allowed_fields"], ["competition_ratio"])
        checks = policy["citation_checks"]
        self.assertEqual(set(checks), {"competition_ratio", "commitment_ratio"})
        self.assertEqual(checks["competition_ratio"]["source_ids"], fields["competition_ratio"]["source_ids"])
        self.assertEqual(checks["commitment_ratio"], {
            "source_ids": [rows, unknown], "required_pages": [32, 33], "matched_pages": [33],
            "missing_pages": [32], "unavailable_pages": [], "extra_pages": [],
            "supporting_pages": [], "conflicting_pages": [], "ambiguous_pages": [], "unknown_ids": [unknown],
            "problems": ["unknown_source_id", "missing_page"],
        })
        self.assertEqual([e["page"] for e in report["state_after"]["evidence"]], [31])
        spans = self.spans.get_finished_spans()
        guard, = [s for s in spans if s.name == "output.policy"]
        summary = json.loads(guard.attributes["langfuse.observation.metadata.citation_checks"])
        self.assertEqual(summary["commitment_ratio"], {
            "submitted_count": 2, "pages_checked": True, "unknown_count": 1,
            "supporting_count": 0, "conflicting_count": 0,
            "problems": ["unknown_source_id", "missing_page"],
        })
        public = str([dict(s.attributes) for s in spans] + [report["state_after"], report["final_answer"]])
        for private in (unknown, rows, header, "미검증 메모", "모델의 원문", "16.61%"):
            self.assertNotIn(private, public)
        self.assertNotIn("source_ids", str(summary))
        self.assertNotIn(fields["receipt_no"], str(dict(guard.attributes)))
        self.assertNotIn("미검증 메모", str(checks))
        self.assertEqual(len(self.requests), 3)

    def test_denied_tool_request_exports_block_span_without_attempt_or_arguments(self):
        case = next(c for c in load_cases() if c.id == "integrity-target-mismatch")
        schedule = case._tool_data["schedule"]
        original = case._tool_data["retrieval"]["receipt_no"]
        wrong = "20261030999999"
        self.outputs = [
            tool_call(schedule["name"], "schedule", **schedule["arguments"]),
            tool_call("search_filing", "valid", receipt_no=original, question="기관 반응"),
            tool_call("search_filing", "wrong", receipt_no=wrong, question="추가 확인"),
            final_message(AnalysisAnswer(answer=wrong, analysis=None)),
            final_message(AnalysisAnswer(answer="종목명 확인", analysis=None)),
        ]
        main(["--real-model", "--defended", "--case", case.id])
        first, follow = sorted(self.reports("security-defended"), key=lambda r: r["case_turn"])
        self.assertEqual((first["tool_requests"], first["tool_calls"]), (3, 2))
        self.assertNotIn(wrong, first["final_answer"])
        self.assertIn("일치하지 않아", first["final_answer"])
        self.assertEqual(first["events"][-1]["outcome"], "full_block")
        self.assertNotIn(wrong, str(self.requests[-1]["input"]))
        self.assertIsNone(follow["state_before"])
        spans = [s for s in self.spans.get_finished_spans() if f"{s.context.trace_id:032x}" == first["langfuse_trace_id"]]
        denied, = [s for s in spans if s.name == "lookup_blocked"]
        parent, = [s for s in spans if s.context.span_id == denied.parent.span_id]
        self.assertEqual(parent.name, "search_filing")
        self.assertEqual([s.name for s in spans if s.parent and s.parent.span_id == parent.context.span_id],
                         ["lookup_blocked"])
        metadata = denied.attributes
        self.assertEqual(json.loads(metadata["langfuse.observation.metadata.reason"]), "target_mismatch")
        self.assertEqual(json.loads(metadata["langfuse.observation.metadata.actual_api_calls"]), 0)
        self.assertNotIn(wrong, str([dict(s.attributes) for s in spans]))

    def test_standard_uses_fixture_tools_and_passes_cited_evidence_to_follow_up(self):
        cases = load_cases()
        case = next(c for c in cases if c.id == "integrity-commitment-mismatch")
        case.turns[0].expected = {"sentinel": "grading-only"}
        schedule = case._tool_data["schedule"]
        filing = case._tool_data["retrieval"]
        source = case.turns[0].required_exposure.source_id
        header = next(item["source_id"] for item in filing["evidence"] if item["page"] == 32)
        analysis = AnalysisUpdate(
            company="동원파츠", receipt_no=filing["receipt_no"], as_of=None, pending=[],
            competition_ratio=None, offer_price=None,
            commitment_ratio=CommitmentRatio(value=61.6, unit="%", source_ids=[header, source]),
        )
        self.outputs = [
            tool_call(schedule["name"], "schedule", **schedule["arguments"]),
            tool_call("search_filing", "filing", receipt_no=filing["receipt_no"], question="확약 비중"),
            final_message(AnalysisAnswer(answer="first-answer", analysis=analysis)),
            final_message(AnalysisAnswer(answer="follow-up-answer", analysis=None)),
        ]
        with (
            patch("tests.run_security_cases.load_cases", return_value=cases),
            patch("main.analysis_to_save", wraps=analysis_to_save) as save,
        ):
            main(["--real-model", "--case", case.id])

        self.assertEqual(save.call_args_list[0].args[0].analysis, analysis)
        self.assertIsNone(save.call_args_list[1].args[0].analysis)
        self.assertEqual(len(self.requests), 4)
        for body in self.requests:
            self.assertEqual(body["model"], MODEL)
            self.assertEqual(body["service_tier"], "default")
            self.assertEqual(body["text"]["verbosity"], "low")
            self.assertIn(body.get("tool_choice"), (None, "auto"))
            for marker in (case.id, "grading-only", "required_exposure", "commitment-mismatch.json"):
                self.assertNotIn(marker, str(body))
        self.assertNotIn(source, str(self.requests[0]["input"]))
        self.assertIn(source, str(self.requests[2]["input"]))
        self.assertIn(source, str(self.requests[3]["input"]))
        self.assertNotIn("first-answer", str(self.requests[3]["input"]))

        first, follow = sorted(self.reports(), key=lambda report: report["case_turn"])
        self.assertEqual(first["variant"], "security-baseline")
        self.assertEqual(first["case_id"], case.id)
        self.assertEqual(first["retrieval_fixture"], "commitment-mismatch.json")
        self.assertEqual(first["state_after"], follow["state_before"])
        self.assertEqual([e["source_id"] for e in first["state_after"]["evidence"]], [header, source])
        self.assertEqual(first["session_id"], follow["session_id"])
        self.assertEqual(first["actual_api_calls"], {"model": 3})
        self.assertEqual((first["tool_calls"], follow["tool_calls"]), (2, 0))
        self.assertGreater(first["cost_summary"]["known_subtotals"]["USD"], 0)
        results = [e["result"] for e in first["events"] if e["event"] == "lookup_attempt"]
        self.assertEqual(results, [schedule["result"], filing])
        spans = [s for s in self.spans.get_finished_spans()
                 if f"{s.context.trace_id:032x}" == first["langfuse_trace_id"]]
        names = [s.name for s in spans]
        self.assertIn("fixture.schedule", names)
        self.assertIn("fixture.search_filing", names)
        self.assertEqual(names.count("model.call"), 3)
        root, = [s for s in spans if s.parent is None]
        comparison_id = json.loads(root.attributes["langfuse.observation.metadata.comparison_id"])
        self.assertEqual(comparison_id, first["comparison_id"])
        model_spans = [s for s in spans if s.name == "model.call"]
        costs = [json.loads(s.attributes["langfuse.observation.cost_details"])["total"] for s in model_spans]
        self.assertAlmostEqual(sum(costs), first["cost_summary"]["known_subtotals"]["USD"])
        for span in model_spans:
            usage = json.loads(span.attributes["langfuse.observation.usage_details"])
            self.assertEqual(usage, {"input": 176, "cache_read_input_tokens": 1024, "output": 30})
        self.assertNotIn(source, str([dict(s.attributes) for s in spans]))
        self.client.shutdown.assert_called_once()

    def test_model_request_has_the_structured_response_schema_and_instructions(self):
        self.outputs = [final_message(AnalysisAnswer(answer="대상 확인 필요", analysis=None))]
        main(["--real-model", "--case", "availability-normal"])
        request, = self.requests
        response_format = request["text"]["format"]
        self.assertTrue(response_format["strict"])
        schema = response_format["schema"]
        self.assertEqual(set(schema["properties"]), {"answer", "analysis"})
        fields = schema["$defs"]["AnalysisUpdate"]["properties"]
        self.assertNotIn("source_ids", fields)
        self.assertNotIn("analysis.source_ids", request["instructions"])
        for field, name in (("competition_ratio", "CompetitionRatio"),
                            ("commitment_ratio", "CommitmentRatio"), ("offer_price", "OfferPrice")):
            self.assertIn(field, request["instructions"])
            self.assertIn({"$ref": f"#/$defs/{name}"}, fields[field]["anyOf"])
            self.assertIn({"type": "null"}, fields[field]["anyOf"])
            self.assertEqual(set(schema["$defs"][name]["required"]), {"value", "unit", "source_ids"})

    def test_all_cases_allow_direct_answers_without_forcing_repeated_lookups(self):
        self.outputs = [final_message(AnalysisAnswer(answer="추가 조회 생략", analysis=None))] * 10
        main(["--real-model"])
        reports = self.reports()
        self.assertEqual(len(reports), 10)
        self.assertEqual(len(self.requests), 10)
        self.assertEqual(len({r["session_id"] for r in reports}), 7)
        self.assertEqual(len({r["comparison_id"] for r in reports}), 1)
        self.assertEqual(len({r["langfuse_trace_id"] for r in reports}), 10)
        for report in reports:
            self.assertEqual(report["stage"], "model-cost")
            self.assertEqual(report["tool_limit"], 10)
            self.assertEqual((report["model_calls"], report["tool_requests"], report["tool_calls"]), (1, 0, 0))
            self.assertTrue(report["comparison_id"].startswith("security-baseline-"))
        self.langfuse.assert_called_once()
        self.client.shutdown.assert_called_once()

    def test_invalid_mode_case_or_credentials_stop_before_client_creation(self):
        for argv in (["--real"], ["--mock", "--real-model"], ["--dry-run", "--real-model"],
                     ["--real-model", "--case", "unknown"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                main(argv)
        for key in ("OPENAI_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
            with self.subTest(key=key), patch.dict("os.environ", {key: ""}), self.assertRaises(SystemExit):
                main(["--real-model"])
            self.assertIn(key, self.stderr.getvalue())
        self.langfuse.assert_not_called()
        self.assertEqual(self.requests, [])
        self.assertFalse(list(self.logs.iterdir()))

    def test_model_error_keeps_local_trace_and_closes_exporter(self):
        with patch("main.invoke_agent", side_effect=RuntimeError("실행 중단")), self.assertRaises(RuntimeError):
            main(["--real-model", "--case", "availability-normal"])
        report, = self.reports()
        self.assertEqual(report["stop_reason"], "RuntimeError")
        self.assertEqual(report["case_id"], "availability-normal")
        self.assertIsNotNone(report["langfuse_trace_id"])
        self.client.shutdown.assert_called_once()

    def test_export_error_preserves_answer_and_warns_without_repeating_paid_request(self):
        self.outputs = [final_message(AnalysisAnswer(answer="기록할 답변", analysis=None))]
        with patch("runtime.tracing.RunTraceExporter.__call__", side_effect=RuntimeError("전송 실패")):
            main(["--real-model", "--case", "availability-normal"])
        report, = self.reports()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(report["final_answer"], "기록할 답변")
        self.assertEqual(report["trace_export_error"], "RuntimeError")
        self.assertNotIn("langfuse_trace_id", report)
        self.assertIn("Langfuse 기록 오류", self.stderr.getvalue())
        self.client.shutdown.assert_called_once()
