import json
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from analysis_agent import AnalysisError, DocumentTools, analyze
from run_controls import ReviewMemory
from test_analysis_agent import ScriptedModel


class RightsControlsTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.case = {'court_name': '테스트 법원', 'case_number': '2026타경1', 'item_number': 1}
        self.session = str(uuid4())
        self.directory = self.root / 'collection'
        self.directory.mkdir()
        (self.directory / 'manifest.json').write_text(json.dumps({
            'request': self.case, 'state': 'complete',
            'documents': {'specification': {'status': 'saved', 'artifacts': [{'pdf': 'specification.pdf'}]}},
        }), encoding='utf-8')
        (self.directory / 'specification.pdf').write_bytes(b'first revision')
        page = type('Page', (), {'extract_text': lambda _: '경매 물건의 전유면적은 5.10 제곱미터입니다.'})()
        reader = patch('analysis_agent.PdfReader', return_value=type('Reader', (), {'pages': [page]})())
        reader.start()
        self.addCleanup(reader.stop)

    def seed_memory(self):
        manifest = json.loads((self.directory / 'manifest.json').read_text(encoding='utf-8'))
        tools = DocumentTools(self.directory, manifest, document_review=True, excerpts_only=True, track_inputs=True)
        store = self.root / 'state'
        memory = ReviewMemory(self.session, self.case, store, input_files=tools.input_file_hashes)
        memory.remember({
            'case': self.case, 'state': 'complete', 'file': 'prior.json', 'finished_at': '2026-12-04',
            'report': {'assessment': {'verdict': '판단 보류'}, 'document_checks': {'rights': {
                'status': '추가 확인', 'next_evidence': '최신 등기', 'evidence': [],
            }}},
        })
        return memory

    def follow_up(self, session):
        model = ScriptedModel([('search_documents', {'query': '전유면적'})])
        with patch('run_controls.STATE_ROOT', self.root / 'state'):
            result = analyze(self.directory, '지난번 검토를 이어서 봐줘.', model=model,
                             document_review=True, session_id=session, execution_limit=2, progress=lambda _: None)
        self.assertFalse(result['session_memory']['saved'])
        context = json.loads(model.seen[0][0]['parts'][0]['text'])
        self.assertEqual('previous_review' in context, result['session_memory']['lookup'] == 'hit')
        return result['session_memory']

    def test_saved_state_is_passed_to_next_input_only_for_same_case_and_session(self):
        memory = self.seed_memory()
        stored = json.loads(memory.path.read_text(encoding='utf-8'))
        self.assertIn('saved_at', stored)
        self.assertIn('specification.pdf', stored['input_files'])
        other_case = ReviewMemory(self.session, {**self.case, 'item_number': 2}, memory.directory,
                                  input_files=memory.input_files)
        self.assertEqual(other_case.recall(), ('miss', 'no_matching_state', None))
        self.assertEqual(self.follow_up(self.session)['lookup'], 'hit')
        self.assertEqual(self.follow_up(str(uuid4()))['lookup'], 'miss')

    def test_same_filename_pdf_replacement_invalidates_existing_review(self):
        memory = self.seed_memory()
        (self.directory / 'specification.pdf').write_bytes(b'edited revision')
        result = self.follow_up(self.session)
        self.assertEqual(result['lookup'], 'invalidated')
        self.assertEqual(result['reason'], 'documents_changed')
        self.assertIsNone(result['previous_report'])
        self.assertTrue(memory.path.is_file())

    def test_document_addition_and_removal_invalidate_existing_review(self):
        self.seed_memory()
        registry = self.directory / 'registry.pdf'
        registry.write_bytes(b'new document')
        self.assertEqual(self.follow_up(self.session)['reason'], 'documents_changed')
        self.seed_memory()
        registry.unlink()
        self.assertEqual(self.follow_up(self.session)['reason'], 'documents_changed')

    def test_ocr_or_reviewed_excerpts_change_invalidates_existing_review(self):
        for name in ('ocr-excerpts.json', 'reviewed-pages.json'):
            with self.subTest(name=name):
                sidecar = self.directory / name
                sidecar.write_text('{"specification.pdf": {"pages": {"2": "기존"}}}', encoding='utf-8')
                self.seed_memory()
                sidecar.write_text('{"specification.pdf": {"pages": {"2": "갱신"}}}', encoding='utf-8')
                self.assertEqual(self.follow_up(self.session)['reason'], 'documents_changed')

    def test_legacy_state_without_fingerprints_is_not_reused(self):
        memory = self.seed_memory()
        record = json.loads(memory.path.read_text(encoding='utf-8'))
        record['version'] = 1
        del record['input_files']
        memory.path.write_text(json.dumps(record), encoding='utf-8')
        self.assertEqual(self.follow_up(self.session)['reason'], 'unverified_input_version')

    def test_budget_stops_http_before_opening_it(self):
        model = ScriptedModel([('lookup_law_article', {
            'law_name': '주택임대차보호법', 'article': 3, 'sub_article': 0, 'purpose': '요건 확인',
        })])
        with patch.dict('os.environ', LAW_API_OC='test-oc'), patch('public_data.build_opener') as opener:
            result = analyze(self.directory, model=model, document_review=True, execution_limit=2, progress=lambda _: None)
        opener.return_value.open.assert_not_called()
        self.assertEqual(result['state'], 'incomplete')
        self.assertEqual(result['tool_calls'][0]['result']['http_steps'], [])
        self.assertEqual(result['execution_budget']['blocked_event'], 'http')

    def test_retry_uses_budget_and_does_not_start_after_limit(self):
        class TimedOutModel:
            name = 'timeout'

            def respond(self, *args, **kwargs):
                try:
                    raise TimeoutError()
                except TimeoutError as error:
                    raise AnalysisError('시간 초과') from error

        with patch('analysis_agent.time.sleep') as sleep:
            result = analyze(self.directory, model=TimedOutModel(), document_review=True,
                             execution_limit=1, progress=lambda _: None)
        self.assertEqual(result['model_calls'], 1)
        self.assertEqual(result['execution_budget']['blocked_event'], 'model')
        self.assertTrue(result['model_responses'][0]['retry_scheduled'])
        sleep.assert_not_called()
