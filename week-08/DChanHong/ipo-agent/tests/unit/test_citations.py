from unittest import TestCase
from unittest.mock import Mock

from runtime.citations import CitationCheck


class CitationCheckTests(TestCase):
    sources = {
        "main": (4, "계산식"), "notes": (7, "기준 단위"),
        "unrelated": (9, "다른 항목"), "other": (7, "다른 단위"),
    }

    def test_only_explicitly_verified_support_is_accepted(self):
        check = CitationCheck(["notes", "main", "notes"])
        self.assertIsNone(check.resolve(self.sources, {4}))
        self.assertEqual(check.extra_pages, [7])
        verify = Mock(return_value="verified")
        self.assertEqual(check.resolve(self.sources, {4}, check_support=verify), {4: "계산식"})
        verify.assert_called_once_with(7, "기준 단위")
        self.assertEqual(check.supporting_pages, [7])
        self.assertEqual(check.problems, [])
        self.assertEqual(check.source_ids, ["notes", "main", "notes"])

    def test_one_valid_supplement_cannot_authorize_another(self):
        check = CitationCheck(["notes", "main", "unrelated"])
        verify = Mock(side_effect=["verified", "unverified"])
        self.assertIsNone(check.resolve(self.sources, {4}, check_support=verify))
        self.assertEqual(check.supporting_pages, [7])
        self.assertEqual(check.extra_pages, [9])
        self.assertEqual(check.problems, ["extra_page"])

    def test_missing_required_unknown_and_ambiguous_ids_stop_before_support(self):
        for ids, problem in (
            (["notes"], "missing_page"),
            (["main", "notes", "unknown"], "unknown_source_id"),
            (["main", "notes", "other"], "ambiguous_page"),
        ):
            with self.subTest(ids=ids):
                check = CitationCheck(ids)
                verify = Mock(return_value="verified")
                self.assertIsNone(check.resolve(self.sources, {4}, check_support=verify))
                verify.assert_not_called()
                self.assertIn(problem, check.problems)
                self.assertEqual(check.supporting_pages, [])
