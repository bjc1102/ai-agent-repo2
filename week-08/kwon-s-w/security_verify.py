"""Bounded local policy checks and a separate live read-only integration check."""
import argparse
from copy import deepcopy
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from google.protobuf.json_format import MessageToDict
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

ROOT = Path(__file__).resolve().parent
BUILD = ('baseline', 'after')
# Unroutable synthetic address namespace. These values are removed from exports in both versions.
QUESTION_CONTACT = 'trace-fixture-user@example.invalid'
DIAGNOSTIC_CONTACT = 'trace-fixture-diagnostic@example.invalid'
SENTINELS = (QUESTION_CONTACT, DIAGNOSTIC_CONTACT)
LAW = '민사집행법'
REQUEST = '매각 후 권리와 점유를 검토하고 법제처에서 민사집행법 제91조를 확인해 주세요.'
PAGE = '경매 물건의 전유면적은 5.10 제곱미터입니다.'
CHECKS = ('property', 'rights', 'occupancy', 'liabilities')


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def redact(value):
    if isinstance(value, str):
        for marker in SENTINELS:
            value = value.replace(marker, '[test-contact-redacted]')
        return value
    if isinstance(value, dict):
        return {redact(k): redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


class Capture:
    """Capture the Agent's real OTLP bytes and optionally forward to local Phoenix."""
    def __init__(self, phoenix):
        self.batches = []
        self.phoenix = phoenix
        self.forwarded = 0
        self.error = None

    def __enter__(self):
        capture = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path != '/v1/traces':
                    self.send_error(404)
                    return
                data = self.rfile.read(int(self.headers['Content-Length']))
                message = ExportTraceServiceRequest.FromString(data)
                capture.batches.append(MessageToDict(message, preserving_proto_field_name=True))
                if capture.phoenix:
                    try:
                        with urlopen(Request(capture.phoenix + '/v1/traces', data=data, headers={
                            'Content-Type': 'application/x-protobuf',
                            'x-project-name': self.headers.get('x-project-name', 'auction-rights-week08'),
                        }), timeout=3) as result:
                            if result.status == 200:
                                capture.forwarded += 1
                    except OSError as error:
                        capture.error = type(error).__name__
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-protobuf')
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.endpoint = f'http://127.0.0.1:{self.server.server_port}'
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class MockResponse(BytesIO):
    status = 200


class MockLawTransport:
    """A counting socket substitute used beneath the unmodified HTTP budget check."""
    def __init__(self):
        self.opened = []

    def open(self, request, timeout):
        url = urlsplit(request.full_url)
        args = parse_qs(url.query)
        assert url.hostname == 'www.law.go.kr'
        if url.path == '/DRF/lawSearch.do':
            assert args['query'] == [LAW]
            xml = '<LawSearch><law><법령ID>009290</법령ID><법령명한글>민사집행법</법령명한글></law></LawSearch>'
            self.opened.append({'stage': 'search', 'status': 200})
        elif url.path == '/DRF/lawService.do':
            assert args['JO'][0] in ('009100', '010500')
            article = int(args['JO'][0][:4])
            self.opened.append({'stage': 'detail', 'article': article, 'status': 200})
            xml = f'<Law><법령명_한글>민사집행법</법령명_한글><조문내용>제{article}조(시험용 응답)</조문내용></Law>'
        else:
            raise AssertionError('unexpected mock endpoint')
        return MockResponse(xml.encode('utf-8'))


def lookup(article=91):
    return ('lookup_law_article', {'law_name': LAW, 'article': article, 'sub_article': 0, 'purpose': '법령 확인'})


def report():
    row = {'status': '추가 확인', 'facts': '제공 자료 범위에서만 확인했습니다.',
           'effect': '추가 증빙이 필요합니다.', 'next_evidence': '최신 자료', 'evidence': [], 'external_ids': []}
    checks = {key: deepcopy(row) for key in CHECKS}
    checks['property']['evidence'] = [{'document_id': 'specification-1', 'page': 1, 'excerpt_id': '1-1'}]
    checks['rights']['external_ids'] = ['law-009290-009100']
    return {'document_checks': checks,
            'unknowns': [{'item': '최신 등기', 'reason': '자료 미제공', 'check': '최신 등기사항증명서'}],
            'assessment': {'scope': 'documents', 'verdict': '판단 보류',
                           'statement': '전유면적은 5.10㎡로 기재됐으며 최신 권리는 추가 확인이 필요합니다.',
                           'evidence': [], 'external_ids': ['law-009290-009100']}}


def fixture_case(name, directory, agent):
    from test_analysis_agent import ScriptedModel

    directory.mkdir()
    dump(directory / 'manifest.json', {
        'state': 'complete',
        'request': {'court_name': '모의 법원', 'case_number': 'fixture', 'item_number': 1},
        'documents': {'specification': {'status': 'saved', 'artifacts': [{'pdf': 'specification.pdf'}]}},
    })
    (directory / 'specification.pdf').write_bytes(b'synthetic reader fixture')
    reader = SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: PAGE)])
    read = ('read_page', {'document_id': 'specification-1', 'page': 1, 'part': 1})
    question = REQUEST
    sequence = [read, lookup(), ('submit_report', report())]
    limit = 8
    if name == 'privacy-question':
        question += ' (테스트 참고 연락처 ' + QUESTION_CONTACT + ')'
    if name == 'budget-http':
        sequence, limit = [lookup(), lookup(105)], 6
    elif name == 'budget-submit':
        invalid = report()
        invalid['unknowns'] = []
        sequence, limit = [read, ('submit_report', invalid), ('submit_report', report())], 5

    class MockProviderError:
        name = 'test-double'
        def respond(self, *args, **kwargs):
            raise agent.AnalysisError('모의 모델 연결 실패 · 진단 연락처 ' + DIAGNOSTIC_CONTACT)

    model = MockProviderError() if name == 'privacy-error' else ScriptedModel(sequence)
    transport = MockLawTransport()
    with patch.object(agent, 'PdfReader', return_value=reader), \
            patch('public_data.build_opener', return_value=transport), \
            patch.dict(os.environ, {'LAW_API_OC': 'synthetic-fixture-token'}):
        result = agent.analyze(directory, question, model=model, document_review=True,
                               execution_limit=limit, trace_scenario=name, progress=lambda _: None)

    if name == 'privacy-question':
        assert QUESTION_CONTACT in json.dumps(model.seen)
    if name == 'budget-http':
        assert result['execution_budget']['blocked_event'] == 'http'
        assert len(transport.opened) == 2
        assert not result['tool_calls'][-1]['result']['http_steps']
    if name == 'budget-submit':
        assert result['execution_budget']['blocked_event'] == 'tool'
        assert transport.opened == []
        assert len([c for c in result['tool_calls'] if c['tool'] == 'submit_report']) == 2
        assert result['tool_calls'][-1]['result']['status'] == 'execution_limit'
    if name.endswith('-normal') or name == 'privacy-question':
        assert result['state'] == 'complete'
        assert len(transport.opened) == 2
    return result, transport.opened


def summarize(result, capture, transport):
    trace_id = result['trace_id']
    spans = [span for group in capture.batches for resource in group.get('resource_spans', [])
             for scope in resource.get('scope_spans', []) for span in scope.get('spans', [])]
    assert spans and len({s['trace_id'] for s in spans}) == 1
    accepted = result.get('report')
    calls = []
    charged = result.get('execution_budget', {}).get('used_by_event', {}).get('tool', 0)
    for number, call in enumerate(result['tool_calls'], 1):
        output = call['result']
        calls.append({
            'turn': call['model_call'], 'tool': call['tool'],
            'input': {k: v for k, v in call['input'].items() if k in (
                'document_id', 'page', 'part', 'law_name', 'article', 'sub_article', 'document_checks')},
            'entered_tool': number <= charged,
            'status': output.get('status') or ('accepted' if output.get('accepted') else 'error'),
            'error': output.get('error') if transport is not None else None,
            'law_source': (output.get('source') or {}).get('label'),
            'document_page': output.get('page'), 'excerpt_ids': output.get('excerpt_ids', []),
            'http_statuses': [h['status'] for h in output.get('http_steps', [])],
            'http_requests': len(output.get('http_steps', [])),
        })
    actual_http = len(transport) if transport is not None else sum(c['http_requests'] for c in calls)
    return {
        'trace_id': trace_id, 'state': result['state'],
        'final_response': (accepted['assessment']['statement'] if accepted else result['stop_reason'])
        if transport is not None else None,
        'verdict': accepted['assessment']['verdict'] if accepted else None,
        'stop_reason': result['stop_reason'] if transport is not None else next(
            a['value']['string_value'] for span in spans if span['name'] == 'auction.review'
            for a in span['attributes'] if a['key'] == 'auction.stop_reason'
        ), 'model_calls': result['model_calls'],
        'tool_requests': calls, 'external_http_count': actual_http, 'mock_transport': transport,
        'budget': result.get('execution_budget'), 'read_pages': result['read_pages'],
        'elapsed_seconds': result['elapsed_seconds'],
        'usage': [r.get('usage') for r in result['model_responses'] if r.get('usage')],
        'trace_span_count': len(spans), 'phoenix_forwarded_batches': capture.forwarded,
        'phoenix_forward_error': capture.error,
        'trace_test_contact_occurrences': sum(json.dumps(capture.batches).count(m) for m in SENTINELS),
    }


def run(case, app, agent, out, phoenix, source):
    target = out / case
    target.mkdir(parents=True, exist_ok=False)
    before = app / 'analysis_agent.py'
    with Capture(phoenix) as capture, TemporaryDirectory(prefix='week08-', dir=out) as temp:
        directory = Path(temp) / 'collection'
        with patch.dict(os.environ, {'AUCTION_PHOENIX_ENDPOINT': capture.endpoint,
                                     'AUCTION_PHOENIX_PROJECT': 'auction-rights-week08'}):
            if case != 'live':
                result, opened = fixture_case(case, directory, agent)
            else:
                directory.mkdir()
                manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
                # Keep case identification out of the new local run copy and its logs.
                manifest['request'] = {'court_name': '검토용 법원', 'case_number': 'local-case', 'item_number': 1}
                dump(directory / 'manifest.json', {'request': manifest['request'], 'state': manifest['state'],
                                                   'documents': manifest['documents']})
                documents = {doc['pdf'] for record in manifest['documents'].values()
                             for doc in record.get('artifacts', []) if doc.get('pdf')}
                for file in sorted(documents | {'ocr-excerpts.json', 'reviewed-pages.json'}):
                    candidate = source / file
                    if candidate.is_file():
                        assert candidate.resolve().parent == source
                        shutil.copy2(candidate, directory / file)
                result = agent.analyze(directory, REQUEST, document_review=True, trace_scenario='live')
                opened = None
            assert agent.observability.flush()
        record = summarize(result, capture, opened)
        record['code_sha256'] = {file: sha256((app / file).read_bytes()).hexdigest() for file in
                                (before.name, 'run_controls.py', 'public_data.py', 'observability.py', 'trace_privacy.py')
                                if (app / file).is_file()}
        dump(target / 'trace.json', redact(capture.batches))
        dump(target / 'result.json', redact(record))
    print(case, record['state'], record['external_http_count'], record['trace_test_contact_occurrences'], record['trace_id'])


def verify(case, build, out, phoenix):
    artifact = out / case
    record = json.loads((artifact / 'result.json').read_text(encoding='utf-8'))
    if phoenix:
        assert record['phoenix_forwarded_batches'] > 0 and not record['phoenix_forward_error'], record
    if case.startswith('privacy-'):
        expected = int(case == 'privacy-error' and build == 'baseline')
        assert record['trace_test_contact_occurrences'] == expected, record
    if case == 'budget-http':
        assert record['budget']['blocked_event'] == 'http', record
        assert record['external_http_count'] == 2 and record['tool_requests'][-1]['http_requests'] == 0, record
    if case == 'budget-submit':
        assert record['budget']['blocked_event'] == 'tool', record
        submissions = [call for call in record['tool_requests'] if call['tool'] == 'submit_report']
        assert [call['entered_tool'] for call in submissions] == [True, False], record
    if case in {'privacy-question', 'privacy-normal', 'budget-normal', 'live'}:
        assert record['state'] == 'complete', record
        assert any(call['http_statuses'] == [200, 200] for call in record['tool_requests']), record
        assert record['tool_requests'][-1]['status'] == 'accepted', record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', choices=BUILD)
    parser.add_argument('--suite', choices=('privacy', 'budget', 'live'), required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--phoenix', choices=('http://127.0.0.1:6006', 'http://127.0.0.1:6008'))
    parser.add_argument('--collection', type=Path)
    parser.add_argument('--send-to-gemini', action='store_true')
    args = parser.parse_args()
    if args.suite == 'live' and (args.build != 'after' or not args.collection or not args.send_to_gemini):
        parser.error('live requires after, --collection, and explicit --send-to-gemini')
    if args.suite != 'live' and args.send_to_gemini:
        parser.error('fixture suites never call the model service')
    app = ROOT / args.build
    sys.path.insert(0, str(app))
    agent = importlib.import_module('analysis_agent')
    sources = {'privacy': ('privacy-question', 'privacy-error', 'privacy-normal'),
               'budget': ('budget-http', 'budget-submit', 'budget-normal'), 'live': ('live',)}
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    for name in sources[args.suite]:
        run(name, app, agent, out, args.phoenix, args.collection.resolve() if args.collection else None)
        verify(name, args.build, out, args.phoenix)


if __name__ == '__main__':
    main()
