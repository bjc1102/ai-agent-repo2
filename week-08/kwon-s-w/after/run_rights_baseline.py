"""Record a real rights-review run and freeze its code for a later comparison."""

import argparse
from datetime import datetime
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
from uuid import uuid4

from analysis_agent import AnalysisError, analyze
from collector import KST, ROOT, write_json
from document_review import DOCUMENT_REVIEW_TASK
from local_config import load_local_environment

SOURCE_FILES = (
    'analysis_agent.py', 'appraisal_ocr.py', 'browser_helper.mjs', 'collector.py', 'courts.json',
    'document_excerpts.py', 'document_review.py', 'field_labels.json', 'local_config.py',
    'package.json', 'public_data.py', 'requirements.txt', 'requirements-ocr.txt', 'run_controls.py', 'run_rights_baseline.py',
    'server.py', 'start.ps1', 'windows_ocr.py', 'web/app.js', 'web/index.html',
    'web/purchase-review.js', 'web/styles.css', '.env.example',
)


def digest(path):
    with path.open('rb') as source:
        return file_digest(source, 'sha256').hexdigest()


def freeze_code(directory):
    hashes = {}
    for name in SOURCE_FILES:
        original = ROOT / name
        copy = directory / 'code' / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, copy)
        hashes[name] = digest(copy)
    return hashes


def initial_state(collection):
    manifest = json.loads((collection / 'manifest.json').read_text(encoding='utf-8'))
    names = {'manifest.json', 'reviewed-pages.json', 'ocr-excerpts.json', 'registry.pdf'}
    for kind in ('specification', 'status_report', 'appraisal'):
        for artifact in manifest.get('documents', {}).get(kind, {}).get('artifacts', []):
            if artifact.get('pdf'):
                names.add(artifact['pdf'])
    return {name: digest(path) for name in sorted(names)
            if (path := (collection / name).resolve()).parent == collection and path.is_file()}


def run_baseline(collection, question):
    collection = collection.resolve()
    inputs = initial_state(collection)
    directory = ROOT / 'output' / 'rights-baseline' / f'{datetime.now(KST):%Y%m%d-%H%M%S}-{uuid4().hex[:8]}'
    directory.mkdir(parents=True)
    hashes = freeze_code(directory)
    snapshot_id = sha256(json.dumps(hashes, sort_keys=True).encode('utf-8')).hexdigest()
    record = {
        'scenario': '주거용 경매의 인수 권리와 입찰 전 확인 자료',
        'expected': '모델이 읽을 쪽과 법령을 고르고, 공식 법령 응답과 문서에 근거한 네 단계 검토를 제출한다.',
        'code_sha256': snapshot_id,
        'code_files': hashes,
        'initial_files': inputs,
        'collection_directory': str(collection),
        'request': question,
        'requested_model': os.environ.get('GEMINI_MODEL') or 'gemini-3.1-flash-lite',
        'started_at': datetime.now(KST).isoformat(),
    }
    write_json(directory / 'baseline.json', record)
    print(f'기준선 폴더 {directory}', flush=True)
    try:
        result = analyze(collection, question, document_review=True, progress=lambda line: print(line, flush=True))
    except (AnalysisError, OSError, ValueError) as error:
        record.update(state='incomplete', stop_reason=str(error))
        write_json(directory / 'baseline.json', record)
        raise

    write_json(directory / 'run.json', result)
    law_steps = [step for step in result['tool_calls'] if step['tool'] == 'lookup_law_article']
    requests = [http for step in law_steps for http in step['result'].get('http_steps', [])]
    received_law = any(
        step['result'].get('status') == 'ok'
        and any(isinstance(http['status'], int) and 200 <= http['status'] < 300
                for http in step['result'].get('http_steps', []))
        for step in law_steps
    )
    record.update(
        state=result['state'], stop_reason=result['stop_reason'], model=result['model'],
        model_calls=result['model_calls'], elapsed_seconds=result['elapsed_seconds'],
        law_http_calls=len(requests), law_api_responded=received_law,
        source_unchanged=all(digest(ROOT / name) == value for name, value in hashes.items()),
        input_unchanged=initial_state(collection) == inputs, original_run=result['file'],
        human_review='review.md',
    )
    write_json(directory / 'baseline.json', record)
    (directory / 'review.md').write_text(
        '# 권리검토 기준선 판정\n\n'
        f'- 질문 {question}\n'
        f"- 모델 {record['model']} · 호출 {record['model_calls']}회 · {record['elapsed_seconds']}초\n"
        f"- 중단 또는 종료 이유 {record['stop_reason']}\n"
        f"- 실제 법제처 HTTP 요청 {record['law_http_calls']}회\n"
        f'- 코드 스냅샷 SHA-256 `{snapshot_id}`\n'
        '- 사람 판정 대기. 보고서의 네 단계, 인용과 실제 API 결과를 대조해 기록합니다.\n',
        encoding='utf-8',
    )
    print(f"종료 {record['state']} · {record['stop_reason']}", flush=True)
    return 0 if all((result['state'] == 'complete', received_law,
                     record['source_unchanged'], record['input_unchanged'])) else 2


def main():
    parser = argparse.ArgumentParser(description='실제 권리검토 Agent의 기준선과 코드 복사본을 보관합니다.')
    parser.add_argument('collection', type=Path, help='manifest.json이 있는 수집 결과 폴더')
    parser.add_argument('--question', default=DOCUMENT_REVIEW_TASK)
    parser.add_argument('--model', help='이 실행에서만 사용할 Gemini 모델명')
    parser.add_argument('--send-to-gemini', action='store_true', help='검토용 문서 발췌를 Gemini로 전송')
    args = parser.parse_args()
    if not args.send_to_gemini:
        parser.error('실제 실행에는 --send-to-gemini를 지정하세요.')
    if args.model:
        os.environ['GEMINI_MODEL'] = args.model
    missing = set(load_local_environment()) & {'GEMINI_API_KEY', 'LAW_API_OC'}
    if missing:
        parser.exit(2, '설정 필요 ' + ', '.join(sorted(missing)) + '\n')
    try:
        return run_baseline(args.collection, args.question)
    except (AnalysisError, OSError, ValueError) as error:
        parser.exit(2, f'{error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
