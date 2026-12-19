"""Save and verify the three baseline traces retrieved from the Phoenix server."""
import argparse
from collections import Counter
import json
from pathlib import Path
from time import sleep

from phoenix.client import Client


def verify(metadata, spans):
    roots = [span for span in spans if not span['parent_id']]
    if len(roots) != 1 or roots[0]['name'] != 'auction.review':
        raise ValueError('하나의 Agent 루트 Span이 필요합니다.')
    root = roots[0]
    root_attributes = root['attributes.auction']
    if root_attributes['run_state'] != metadata['status'] or root_attributes['stop_reason'] != metadata['stop_reason']:
        raise ValueError('Agent 종료 상태가 실행 기록과 다릅니다.')

    by_id = {span['context.span_id']: span for span in spans}
    counts = Counter(span['span_kind'] for span in spans)
    if (counts['LLM'] != metadata['model_calls'] or counts['TOOL'] != metadata['tool_calls']
            or any(span['parent_id'] not in by_id for span in spans if span is not root)):
        raise ValueError('Phoenix Span 수 또는 부모 관계가 실행 기록과 다릅니다.')
    law = [span for span in spans if span['name'] == 'public_api.http']
    if len(law) != len(metadata['law_http']) or any(by_id[s['parent_id']]['name'] != 'lookup_law_article' for s in law):
        raise ValueError('법제처의 실제 HTTP Span이 조회 Tool과 일치하지 않습니다.')
    if [span['attributes.auction']['http_status'] for span in law] != [step['status'] for step in metadata['law_http']]:
        raise ValueError('법제처 HTTP 상태가 실행 기록과 다릅니다.')
    rejects = [span for span in spans if span['name'] == 'submit_report' and span['status_code'] == 'ERROR']
    if len(rejects) != metadata['report_rejections'] or any(
        not span['attributes.auction'].get('rejection_reason') for span in rejects
    ):
        raise ValueError('보고서 반려 Span에 사유가 빠졌습니다.')
    model_spans = [span for span in spans if span['span_kind'] == 'LLM']
    token_fields = {
        'promptTokenCount': 'attributes.llm.token_count.prompt',
        'candidatesTokenCount': 'attributes.llm.token_count.completion',
        'cachedContentTokenCount': 'attributes.llm.token_count.prompt_details.cache_read',
    }
    for field, column in token_fields.items():
        if sum(span.get(column) or 0 for span in model_spans) != metadata['usage'][field]:
            raise ValueError('Phoenix LLM Span의 토큰 합계가 실행 기록과 다릅니다.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch', type=Path)
    parser.add_argument('--endpoint', default='http://127.0.0.1:6006')
    args = parser.parse_args()
    index = json.loads((args.batch / 'baseline.json').read_text(encoding='utf-8'))
    if len(index['runs']) != len(index['requests']):
        raise ValueError('기준선 실행이 아직 끝나지 않았습니다.')
    client = Client(base_url=args.endpoint)
    project = index['project']
    expected = {run['trace_id'] for run in index['runs'].values()}
    for _ in range(12):
        traces = {trace['trace_id']: trace for trace in client.traces.get_traces(project_identifier=project)}
        if expected <= traces.keys():
            break
        sleep(0.5)
    else:
        raise ValueError('일부 Trace를 Phoenix에서 찾을 수 없습니다.')

    df = client.spans.get_spans_dataframe(project_identifier=project, limit=1000)
    exported = {}
    for scenario, run in index['runs'].items():
        trace_id = run['trace_id']
        frame = df.loc[df['context.trace_id'] == trace_id].sort_values('start_time')
        spans = json.loads(frame.to_json(orient='records', date_format='iso', force_ascii=False))
        verify(run, spans)
        exported[scenario] = {'trace': traces[trace_id], 'spans': spans}
        print(f"{scenario} {trace_id} · {len(spans)} spans · {run['report_rejections']} rejections")
    archive = args.batch / 'phoenix-traces.json'
    archive.write_text(json.dumps(exported, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
