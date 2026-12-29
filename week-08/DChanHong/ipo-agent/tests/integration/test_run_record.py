import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from main import agent
from runtime.run_record import RunRecord


class RunRecordTests(TestCase):
    def test_entrypoint_registers_schedule_and_filing_tools(self):
        tool_names = {tool.name for tool in agent.tools}
        self.assertIn("find_subscription_candidates", tool_names)
        self.assertIn("search_filing", tool_names)

    def test_record_fingerprints_moved_sources(self):
        with TemporaryDirectory() as log_dir:
            with RunRecord("테스트", "offline", "manual", log_dir=log_dir) as record:
                record.finish("완료")
            report = json.loads(record.path.read_text(encoding="utf-8"))

        self.assertEqual(report["stop_reason"], "final_answer")
        self.assertEqual(report["actual_api_calls"], {})
        root = Path(__file__).resolve().parents[2]
        for name in (
            "main.py",
            "runtime/call_cost.py",
            "runtime/citations.py",
            "runtime/filing_analysis.py",
            "runtime/run_record.py",
            "tools/filing_index.py",
            "tools/kis.py",
            "tools/subscription_schedule.py",
        ):
            with self.subTest(name=name):
                expected = hashlib.sha256((root / name).read_bytes()).hexdigest()
                self.assertEqual(report["source_sha256"][name], expected)
