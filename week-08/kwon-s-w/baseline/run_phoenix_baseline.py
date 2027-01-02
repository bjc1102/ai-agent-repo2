"""Run the three week-07 baseline requests and match them to Phoenix trace IDs."""
import argparse
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile
from urllib.request import urlopen
from uuid import uuid4

from analysis_agent import DocumentTools, analyze
from collector import KST, ROOT, write_json
from local_config import load_local_environment
import observability
import run_controls
from run_rights_baseline import digest, freeze_code, initial_state


SCENARIOS = {
    'sale-scope': '집 전체를 사는 건가요? 매각 범위를 확인해 주세요.',
    'occupancy-deposit': '점유와 보증금 때문에 제가 떠안을 부담이 있나요?',
    'follow-up': '지난번에 확인하지 못한 점유 문제부터 이어서 봐 주세요.',
}
LAW_SCENARIOS = {
    'sale-scope': '집 전체를 사는 건가요? 매각 범위를 문서 근거로 확인하고 법제처 API로 민사집행법 제91조를 찾아 매각 뒤 남는 권리도 구분해 주세요.',
    'occupancy-deposit': '점유와 보증금 때문에 제가 떠안을 부담이 있나요? 법제처 API로 주택임대차보호법 제3조를 조회하고 이 물건에 더 필요한 증빙을 알려주세요.',
    'follow-up': '지난번에 확인하지 못한 점유 문제부터 이어서 봐 주세요. 법제처 API로 주택임대차보호법 제3조를 확인하고 이번 문서에서 확인한 것과 미확인 사항을 알려주세요.',
}
FIXTURE = ROOT / 'output' / 'fixtures'


def summarize(report):
    reports = [call['result'] for call in report['tool_calls'] if call['tool'] == 'submit_report']
    http = [step for call in report['tool_calls'] if call['tool'] == 'lookup_law_article'
            for step in call['result'].get('http_steps', [])]
    usage = {key: 0 for key in ('promptTokenCount', 'candidatesTokenCount', 'cachedContentTokenCount',
                                'thoughtsTokenCount', 'toolUsePromptTokenCount', 'totalTokenCount')}
    unknown = 0
    for attempt in report['model_responses']:
        payload = attempt.get('usage')
        if not payload:
            unknown += 1
        else:
            for field in usage:
                usage[field] += payload.get(field) or 0
    return {
        'trace_id': report['trace_id'], 'status': report['state'], 'stop_reason': report['stop_reason'],
        'verdict': report['report']['assessment']['verdict'] if report['report'] else None,
        'model_calls': report['model_calls'], 'tool_calls': len(report['tool_calls']),
        'report_rejections': sum(not step.get('accepted') for step in reports),
        'law_http': http, 'seconds': report['elapsed_seconds'], 'usage': usage, 'unknown_usage_calls': unknown,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collection', type=Path, default=FIXTURE / 'apartment-a')
    parser.add_argument('--prior-report', type=Path, default=FIXTURE / 'apartment-a-prior.json')
    parser.add_argument('--phoenix', default='http://127.0.0.1:6006')
    parser.add_argument('--project', default=observability.PROJECT)
    parser.add_argument('--model', default='gemini-3.1-flash-lite')
    parser.add_argument('--output-root', type=Path, default=ROOT / 'output' / 'phoenix-baseline')
    parser.add_argument('--request-set', choices=('original', 'law'), default='original')
    parser.add_argument('--send-to-gemini', action='store_true')
    args = parser.parse_args()
    if not args.send_to_gemini:
        parser.error('실제 모델로 문서 발췌를 전송하려면 --send-to-gemini를 지정하세요.')
    os.environ['GEMINI_MODEL'] = args.model
    os.environ['AUCTION_PHOENIX_ENDPOINT'] = args.phoenix
    os.environ['AUCTION_PHOENIX_PROJECT'] = args.project
    observability.provider()
    with urlopen(args.phoenix.rstrip('/') + '/healthz', timeout=5) as health:
        if health.status != 200:
            raise RuntimeError('Phoenix가 준비되지 않았습니다.')
    missing = set(load_local_environment()) & {'GEMINI_API_KEY', 'LAW_API_OC'}
    if missing:
        parser.error('필수 환경변수 설정 필요 ' + ', '.join(sorted(missing)))

    scenarios = SCENARIOS if args.request_set == 'original' else LAW_SCENARIOS
    source = args.collection.resolve()
    initial_files = initial_state(source)
    seed = json.loads(args.prior_report.read_text(encoding='utf-8'))
    batch = args.output_root.resolve() / f'{datetime.now(KST):%Y%m%d-%H%M%S}-{uuid4().hex[:8]}'
    batch.mkdir(parents=True)
    frozen = freeze_code(batch)
    for name in ('observability.py', 'run_phoenix_baseline.py', 'requirements-observability.txt'):
        copyfile(ROOT / name, batch / 'code' / name)
        frozen[name] = digest(batch / 'code' / name)

    index = {
        'project': args.project, 'model': args.model, 'external_mode': 'live', 'request_set': args.request_set, 'requests': scenarios,
        'source_files': frozen, 'initial_files': initial_files, 'seed_report_sha256': digest(args.prior_report),
        'code_sha256': sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest(), 'runs': {},
    }
    index_file = batch / 'baseline.json'
    write_json(index_file, index)
    print(f'기준선 폴더 {batch.as_posix()}', flush=True)
    for name, question in scenarios.items():
        trial = batch / name
        collection = trial / 'collection'
        collection.mkdir(parents=True)
        for filename in initial_files:
            copyfile(source / filename, collection / filename)
        if initial_state(collection) != initial_files:
            raise ValueError('복사한 비교 입력의 지문이 다릅니다.')

        session = None
        if name == 'follow-up':
            session = str(uuid4())
            run_controls.STATE_ROOT = trial / 'session-state'
            manifest = json.loads((collection / 'manifest.json').read_text(encoding='utf-8'))
            tools = DocumentTools(collection, manifest, excerpts_only=True, document_review=True, track_inputs=True)
            run_controls.ReviewMemory(session, seed['case'], input_files=tools.input_file_hashes).remember(seed)
        print(f'실행 {name}', flush=True)
        report = analyze(collection, question, document_review=True, session_id=session, trace_scenario=name,
                         progress=lambda line: print(line, flush=True))
        write_json(trial / 'run.json', report)
        index['runs'][name] = summarize(report)
        index['runs'][name]['flushed'] = observability.flush()
        write_json(index_file, index)
        print(name, report['state'], report['model_calls'], report['trace_id'], flush=True)


if __name__ == '__main__':
    main()
