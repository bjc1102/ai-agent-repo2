from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from runtime.memory import MemoryStore


def partial_analysis():
    return {
        "company": "예시기업",
        "receipt_no": "20260101000001",
        "as_of": "2026-01-02T10:00:00+09:00",
        "evidence": [{"page": 8, "quote": "확정 공모가 10,000원"}],
        "pending": ["참여 건수는 조회한 공시 조각에서 확인하지 못했습니다."],
    }


class MemoryTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "memory.sqlite3"
        self.store = MemoryStore(self.path)

    def test_restores_partial_analysis_after_reopen(self):
        first, before = self.store.begin("user-a")
        self.assertIsNone(before)
        analysis = partial_analysis()
        status, after = self.store.finish("user-a", first, analysis)
        self.assertEqual(status, "saved")

        reopened = MemoryStore(self.path)
        second, restored = reopened.begin("user-a")
        self.assertGreater(second, first)
        self.assertEqual(restored, analysis)
        self.assertEqual(restored, after)

    def test_new_user_starts_without_another_users_analysis(self):
        first, _ = self.store.begin("user-a")
        self.store.finish("user-a", first, partial_analysis())

        _, before = self.store.begin("user-b")
        self.assertIsNone(before)

    def test_unresolved_request_keeps_last_analysis(self):
        first, _ = self.store.begin("user-a")
        self.store.finish("user-a", first, partial_analysis())

        second, before = self.store.begin("user-a")
        status, after = self.store.finish("user-a", second, None)
        self.assertEqual(status, "unchanged")
        self.assertEqual(after, before)
        self.assertEqual(after, partial_analysis())

    def test_late_completion_cannot_overwrite_newer_analysis(self):
        older, _ = self.store.begin("user-a")
        newer, _ = self.store.begin("user-a")
        latest = {
            **partial_analysis(),
            "company": "다른기업",
            "receipt_no": "20260101000002",
            "evidence": [],
            "pending": ["공시 조회 대기"],
        }
        self.store.finish("user-a", newer, latest)

        status, after = self.store.finish("user-a", older, partial_analysis())
        self.assertEqual(status, "superseded")
        self.assertEqual(after, latest)
        _, restored = MemoryStore(self.path).begin("user-a")
        self.assertEqual(restored, latest)
