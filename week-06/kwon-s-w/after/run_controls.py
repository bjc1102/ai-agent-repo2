"""Local session checkpoints and an execution budget shared by all call boundaries."""
from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID, uuid4

from collector import ROOT, write_json

DEFAULT_EXECUTION_LIMIT = 64
EVENT_LABELS = {'model': '모델 요청', 'tool': 'Tool 실행', 'http': '외부 HTTP 요청'}
STATE_ROOT = ROOT / '.rights-state'


class ExecutionLimit(Exception):
    pass


class ExecutionBudget:
    def __init__(self, limit=DEFAULT_EXECUTION_LIMIT):
        if type(limit) is not int or not 1 <= limit <= 512:
            raise ValueError('전체 실행 한도는 1~512 사이의 정수로 입력하세요.')
        self.limit = limit
        self.counts = dict.fromkeys(EVENT_LABELS, 0)
        self.blocked = None

    def charge(self, kind):
        if sum(self.counts.values()) >= self.limit:
            self.blocked = kind
            raise ExecutionLimit(f'전체 실행 한도 {self.limit}회 도달 · {EVENT_LABELS[kind]} 실행 전 차단')
        self.counts[kind] += 1

    def summary(self):
        return {'limit': self.limit, 'used': sum(self.counts.values()),
                'used_by_event': self.counts.copy(), 'blocked_event': self.blocked}


def session_key(value):
    try:
        if not isinstance(value, str) or len(value) != 36:
            raise ValueError()
        key = UUID(value)
        if key.version != 4 or str(key) != value:
            raise ValueError()
    except ValueError:
        raise ValueError('유효한 로컬 검토 세션 ID가 필요합니다.') from None
    return value


class ReviewMemory:
    def __init__(self, session_id, case, root=None):
        self.scope = {key: case[key] for key in ('court_name', 'case_number', 'item_number')}
        token = session_key(session_id)
        identifier = sha256(json.dumps([token, self.scope], sort_keys=True).encode()).hexdigest()
        self.directory = Path(root) if root is not None else STATE_ROOT
        self.path = self.directory / f'{identifier}.json'

    def recall(self):
        try:
            record = json.loads(self.path.read_text(encoding='utf-8'))
            if record['case'] == self.scope and record['version'] == 1:
                return record['review']
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            pass
        return None

    def remember(self, run):
        if run['state'] != 'complete' or run['case'] != self.scope:
            raise ValueError('완료된 같은 물건의 검토만 세션에 저장할 수 있습니다.')
        report = run['report']
        review = {
            'report_id': run['file'],
            'finished_at': run['finished_at'],
            'verdict': report['assessment']['verdict'],
            'checks': {
                key: {
                    'status': row['status'],
                    'next_evidence': row['next_evidence'][:500],
                    'pages': [{'document_id': ref['document_id'], 'page': ref['page']}
                              for ref in row['evidence'][:8]],
                }
                for key, row in report['document_checks'].items()
            },
        }
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(f'.{uuid4().hex}.tmp')
        write_json(temporary, {'version': 1, 'case': self.scope, 'review': review})
        temporary.replace(self.path)
