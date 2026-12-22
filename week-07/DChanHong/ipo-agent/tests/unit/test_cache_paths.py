from pathlib import Path
from unittest import TestCase

from runtime.run_record import COMPARISON_STAGES, RunRecord, run_output_dir
from tools.filing_index import DB_DIR
from tools.kis import CACHE_DIR


class CachePathTests(TestCase):
    def test_package_modules_use_the_harness_cache(self):
        cache = Path(__file__).resolve().parents[2] / ".cache"
        self.assertEqual(DB_DIR, cache / "chroma")
        self.assertEqual(CACHE_DIR, cache / "kis")

    def test_runs_use_week_seven_output_by_stage(self):
        output = Path(__file__).resolve().parents[3] / "output"
        self.assertEqual(run_output_dir("manual"), output / "manual")
        self.assertEqual(run_output_dir("smoke"), output / "smoke")
        for stage in COMPARISON_STAGES:
            with self.subTest(stage=stage):
                record = RunRecord("예시 질문", "test", "first-timeout",
                                   stage=stage, comparison_id="comparison-01")
                self.assertEqual(record.path.parent, output / "comparison-01" / stage)
                self.assertEqual(record.path.name, f"first-timeout-{record.report['run_id']}.json")
                self.assertEqual(record.report["stage"], stage)

    def test_comparison_id_is_required_and_kept_inside_output(self):
        for invalid in (None, "", "../comparison-01", "nested/path"):
            with self.subTest(comparison_id=invalid), self.assertRaises(ValueError):
                run_output_dir("baseline", invalid)
