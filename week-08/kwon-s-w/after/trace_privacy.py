"""Apply a field and value allowlist immediately before sending Phoenix spans."""
import re

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter
from opentelemetry.trace import SpanContext, Status, StatusCode

from observability import REJECTIONS
from public_data import LAW_NAMES

SPAN_NAMES = {
    'auction.review', 'documents.prepare', 'session.recall', 'gemini.generate_content',
    'public_api.http', 'read_page', 'lookup_law_article', 'lookup_sales', 'submit_report',
    'search_documents', 'list_documents', 'unsupported_tool',
}
DOC_KINDS = {'specification', 'status_report', 'appraisal', 'registry'}
HTTP_PATHS = {
    '/DRF/lawSearch.do', '/DRF/lawService.do',
    '/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade',
    '/1613000/RTMSDataSvcRHTrade2/getRTMSDataSvcRHTrade2',
    '/1613000/RTMSDataSvcNrgTrade/getRTMSDataSvcNrgTrade',
}
CAUSES = {'NoneType', 'HTTPError', 'URLError', 'TimeoutError', 'JSONDecodeError'}
ERROR_CODES = set(REJECTIONS.values()) | {
    'AnalysisError', 'ExecutionLimit', 'TimeoutError', 'ValueError', 'PublicDataError',
    'execution_limit', 'incomplete_review', 'no_complete_tool_call', 'tool_input_error',
    'report_validation_failed', 'missing_key', 'http_error', 'network_error', 'time_limit',
    'invalid_response', 'invalid_input', 'no_data', 'no_matches', 'service_error',
}
NUMBERS = {
    'auction.document_count', 'auction.model_calls', 'auction.tool_calls', 'auction.model_turn',
    'auction.http_requests', 'auction.page', 'gemini.tool_requests', 'gemini.max_output_tokens',
    'llm.token_count.prompt', 'llm.token_count.completion', 'llm.token_count.total',
    'llm.token_count.prompt_details.cache_read', 'llm.token_count.completion_details.reasoning',
    'auction.tokens.tool_use_prompt',
}
FLAGS = {
    'auction.document_review', 'auction.report_accepted', 'auction.tool_cache_hit',
    'gemini.usage_available',
}
ENUMS = {
    'openinference.span.kind': {'AGENT', 'CHAIN', 'LLM', 'TOOL'},
    'auction.run_state': {'complete', 'incomplete'},
    'auction.blocked_event': {'model', 'tool', 'http'},
    'auction.verdict': {'검토 가능', '주의 필요', '판단 보류', '문서 요약'},
    'auction.memory_lookup': {'hit', 'miss', 'invalidated'},
    'auction.memory_reason': {
        'unchanged_documents', 'documents_changed', 'no_matching_state', 'unreadable_state',
        'invalid_state', 'unverified_input_version',
    },
    'auction.scenario': {
        'privacy-question', 'privacy-error', 'privacy-normal', 'budget-http', 'budget-submit',
        'budget-normal', 'live', 'sale-scope', 'occupancy-deposit', 'follow-up',
    },
    'auction.rejection_reason': ERROR_CODES,
    'server.address': {'www.law.go.kr', 'apis.data.go.kr'},
    'url.path': HTTP_PATHS,
    'llm.provider': {'gemini', 'google', 'injected'},
    'gemini.finish_reason': {
        'STOP', 'MAX_TOKENS', 'SAFETY', 'RECITATION', 'OTHER', 'MALFORMED_FUNCTION_CALL',
        'PROHIBITED_CONTENT', 'UNEXPECTED_TOOL_CALL', 'SPII', 'BLOCKLIST', 'missing',
    },
}
PATTERNS = {
    'auction.document_id': r'(?:specification|status_report|appraisal|registry)-[0-9]{1,3}',
    'auction.source_id': r'law-[0-9]{1,6}-[0-9]{6}',
    'auction.law_label': '(?:' + '|'.join(map(re.escape, LAW_NAMES)) + r') 제[0-9]{1,4}조(?:의[0-9]{1,4})?',
    'llm.model_name': r'gemini-[0-9]\.[0-9]-(?:flash-lite|flash|pro)(?:-preview(?:-[0-9]{2}-[0-9]{4})?)?',
}
EXCERPT_ID = re.compile(r'[0-9]{1,4}-[0-9]{1,4}(?:-[0-9]{1,4})?')
STOP_CODES = {
    '모델 제출 및 인용 근거 검사 통과': 'complete',
    '모델 호출 한도 도달': 'model_turn_limit',
    '분석 시간 한도 도달': 'time_limit',
}


def status_code(value):
    return type(value) is int and 100 <= value <= 599


def number(value):
    return type(value) is int and value >= 0


def code(value, allowed):
    return isinstance(value, str) and value in allowed


def selected_attributes(attrs):
    selected = {key: attrs[key] for key in NUMBERS if number(attrs.get(key))}
    selected.update({key: attrs[key] for key in FLAGS if type(attrs.get(key)) is bool})
    selected.update({key: attrs[key] for key, values in ENUMS.items() if code(attrs.get(key), values)})
    selected.update({key: attrs[key] for key, pattern in PATTERNS.items()
                     if isinstance(attrs.get(key), str) and re.fullmatch(pattern, attrs[key])})
    for key in ('http.response.status_code', 'auction.http_status'):
        value = attrs.get(key)
        if status_code(value) or (key == 'auction.http_status' and value == 'network_error'):
            selected[key] = value
    for key in ('auction.excerpt_ids', 'auction.sale_scope_excerpt_ids', 'auction.unread_required'):
        values = attrs.get(key)
        if not isinstance(values, (tuple, list)):
            continue
        if key == 'auction.unread_required':
            selected[key] = tuple(value for value in values if code(value, DOC_KINDS))
        else:
            selected[key] = tuple(value for value in values if isinstance(value, str) and EXCERPT_ID.fullmatch(value))
    return selected


def selected_event(event):
    source = event.attributes or {}
    attrs = {}
    if number(source.get('auction.model_turn')):
        attrs['auction.model_turn'] = source['auction.model_turn']
    if type(source.get('auction.retry_scheduled')) is bool:
        attrs['auction.retry_scheduled'] = source['auction.retry_scheduled']
    if code(source.get('auction.cause'), CAUSES):
        attrs['auction.cause'] = source['auction.cause']
    return Event('gemini.attempt_failed', attrs, event.timestamp)


class TracePrivacyExporter(SpanExporter):
    def __init__(self, exporter, project):
        self.exporter = exporter
        self.resource = Resource({'service.name': 'auction-rights-agent', 'openinference.project.name': project})

    def clean(self, span):
        original = span.attributes or {}
        attrs = selected_attributes(original)
        events = [selected_event(event) for event in span.events if event.name == 'gemini.attempt_failed']
        if 'auction.stop_reason' in original:
            if 'auction.blocked_event' in attrs:
                attrs['auction.stop_reason'] = 'execution_limit'
            elif events:
                attrs['auction.stop_reason'] = 'model_error'
            else:
                attrs['auction.stop_reason'] = STOP_CODES.get(original['auction.stop_reason'], 'incomplete')
        status = span.status
        if status.status_code is StatusCode.ERROR and not code(status.description, ERROR_CODES):
            status = Status(StatusCode.ERROR, 'error')
        def identity(context):
            if context is None:
                return None
            return SpanContext(context.trace_id, context.span_id, context.is_remote, context.trace_flags)

        return ReadableSpan(
            name=span.name if span.name in SPAN_NAMES else 'auction.unknown',
            context=identity(span.context), parent=identity(span.parent), resource=self.resource, attributes=attrs,
            events=events, kind=span.kind, status=status, start_time=span.start_time,
            end_time=span.end_time,
        )

    def export(self, spans):
        return self.exporter.export(tuple(self.clean(span) for span in spans))

    def shutdown(self):
        return self.exporter.shutdown()

    def force_flush(self, timeout_millis=30000):
        return self.exporter.force_flush(timeout_millis)

