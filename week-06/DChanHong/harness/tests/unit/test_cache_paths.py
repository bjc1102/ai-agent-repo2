from pathlib import Path
from unittest import TestCase

from runtime.run_record import LOG_DIR
from tools.filing_index import DB_DIR
from tools.kis import CACHE_DIR


class CachePathTests(TestCase):
    def test_package_modules_use_the_harness_cache(self):
        cache = Path(__file__).resolve().parents[2] / ".cache"
        self.assertEqual(DB_DIR, cache / "chroma")
        self.assertEqual(CACHE_DIR, cache / "kis")
        self.assertEqual(LOG_DIR, cache / "run-logs")
