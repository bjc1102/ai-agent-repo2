"""Offline consistency checks for the submitted OTLP and result pairs. No API keys needed."""
from base64 import b64decode
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
CASES = ('privacy-question', 'privacy-error', 'privacy-normal',
         'budget-http', 'budget-submit', 'budget-normal')


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def attributes(span):
    return {a['key']: next(iter(a['value'].values()), None) for a in span['attributes']}


def check(folder, build, case):
    result = load(folder / 'result.json')
    trace = load(folder / 'trace.json')
    spans = [span for batch in trace for resource in batch['resource_spans']
             for scope in resource['scope_spans'] for span in scope['spans']]
    assert len(spans) == result['trace_span_count'] > 0
    assert {b64decode(s['trace_id']).hex() for s in spans} == {result['trace_id']}
    ids = {s['span_id'] for s in spans}
    assert len(ids) == len(spans)
    assert all(not s.get('parent_span_id') or s['parent_span_id'] in ids for s in spans)
    top, = [s for s in spans if s['name'] == 'auction.review']
    a = attributes(top)
    assert a['auction.run_state'] == result['state']
    assert a['auction.scenario'] == case
    if build == 'baseline' or case == 'live':
        assert a['auction.stop_reason'] == result['stop_reason']
    elif result['state'] == 'complete':
        assert a['auction.stop_reason'] == 'complete'
    expected_files = {'analysis_agent.py', 'public_data.py', 'run_controls.py', 'observability.py'}
    if build == 'after':
        expected_files.add('trace_privacy.py')
    assert set(result['code_sha256']) == expected_files
    for name in expected_files:
        assert sha256((ROOT / build / name).read_bytes()).hexdigest() == result['code_sha256'][name], name

    def fields(name):
        return [attributes(s) for s in spans if s['name'] == name]

    calls = result['tool_requests']
    models, http = fields('gemini.generate_content'), fields('public_api.http')
    assert len(calls) == int(a['auction.tool_calls'])
    assert len(models) == result['model_calls'] == int(a['auction.model_calls'])
    assert len(http) == result['external_http_count'] == sum(c['http_requests'] for c in calls)
    assert all(int(entry['http.response.status_code']) == 200 for entry in http)
    budget = result['budget']
    counts = dict(model=len(models), tool=sum(c['entered_tool'] for c in calls), http=len(http))
    assert budget['used_by_event'] == counts
    assert sum(counts.values()) == budget['used'] <= budget['limit']
    assert budget['blocked_event'] == a.get('auction.blocked_event')
    assert not result['phoenix_forward_error']
    assert result['trace_test_contact_occurrences'] == int(case == 'privacy-error' and build == 'baseline')
    assert '@example.invalid' not in json.dumps([result, trace])
    if case == 'privacy-error':
        assert not calls and not http and result['state'] == 'incomplete'
        if build == 'after':
            assert a['auction.stop_reason'] == 'model_error'
            assert '[test-contact-redacted]' not in json.dumps(trace)
        else:
            assert '[test-contact-redacted]' in a['auction.stop_reason']
    elif case in ('budget-http', 'budget-submit'):
        assert result['state'] == 'incomplete' and budget['used'] == budget['limit']
        assert calls[-1]['status'] == 'execution_limit'
        if build == 'after':
            assert a['auction.stop_reason'] == 'execution_limit'
        if case == 'budget-http':
            assert budget['blocked_event'] == 'http' and len(http) == 2
            assert [c['input']['article'] for c in calls] == [91, 105]
            assert [c['http_requests'] for c in calls] == [2, 0]
            assert [int(x['auction.http_requests']) for x in fields('lookup_law_article')] == [2, 0]
        else:
            assert budget['blocked_event'] == 'tool' and not http
            assert [c['entered_tool'] for c in calls if c['tool'] == 'submit_report'] == [True, False]
            assert fields('submit_report')[-1]['auction.rejection_reason'] == 'execution_limit'
    else:
        assert result['state'] == 'complete' and calls[-1]['status'] == 'accepted'
        assert fields('submit_report')[-1]['auction.report_accepted'] is True
        assert any(c['law_source'] == '민사집행법 제91조' and c['http_statuses'] == [200, 200] for c in calls)
        # The original mock summaries predate the separate verdict key.
        assert a['auction.verdict'] == '판단 보류'
        if case == 'live' or 'verdict' in result:
            assert a['auction.verdict'] == result['verdict']
        if case == 'live':
            assert result['mock_transport'] is None and result['final_response'] is None
            assert all(int(x['http.response.status_code']) == 200 for x in models)
            assert {x['llm.model_name'] for x in models} == {'gemini-3.1-flash-lite'}
            assert {x['server.address'] for x in http} == {'www.law.go.kr'}
            assert all(result['read_pages'].get(k+'-1') for k in ('specification','status_report','appraisal'))
        else:
            assert '5.10' in result['final_response'] and len(result['mock_transport']) == 2
    print(f'PASS  {build:8} {folder.name:19} {len(spans):2} spans  {result["state"]}')
    return result


def main():
    if not __debug__:
        raise SystemExit('Run without -O so assertions remain enabled.')
    rerun = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    for build in ('baseline', 'after'):
        for case in CASES:
            old = check(ROOT / 'runs' / build / case, build, case)
            if rerun:
                new = check(rerun / build / case, build, case)
                for key in ('state','final_response','stop_reason','tool_requests','budget',
                            'trace_test_contact_occurrences','trace_span_count','code_sha256','read_pages'):
                    assert old[key] == new[key], (build, case, key)
    for label in ('live', 'live-synthetic'):
        check(ROOT / 'runs' / 'after' / label, 'after', 'live')
    print('OK: 14 saved result/trace pairs' + (' and 12 matching reruns' if rerun else ''))


if __name__ == '__main__':
    main()
