"""Opt-in Phoenix traces with only explicitly selected, non-document metadata."""
from contextlib import contextmanager
from functools import lru_cache
import os
import re
from urllib.parse import urlsplit


PROJECT = 'auction-rights-week08'
REJECTIONS = {
    '아직 읽지 않은 문서 유형': 'unread_required_documents',
    '페이지 근거를 바탕으로 확인한 항목': 'missing_document_finding',
    '매각 대상 행에 명세서의 매각 단서': 'missing_sale_scope_citation',
    '매각 범위 확인에는 범위가 명시된': 'unsupported_sale_scope',
    '매각 범위 단정에는 범위가 명시된': 'unsupported_sale_scope',
    '실제 조문 또는 거래 후보를 반환한': 'invalid_external_source',
    '조회한 조문의 검토 내용 또는 적용 한계': 'unlinked_law_source',
    '등기 권리가 미해결이면 권리 안전성을': 'unresolved_rights_as_advantage',
    '개별 임차인의 대항력 결론을 단정하지': 'unsupported_tenant_conclusion',
    '등기 권리 또는 인수 부담에 추가 확인이': 'unresolved_rights_or_liabilities',
    '배당요구': 'invalid_distribution_evidence',
    '인용': 'invalid_citation',
}


@lru_cache
def _provider(endpoint, project):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from trace_privacy import TracePrivacyExporter

    project = project if project in {'auction-rights-week07', PROJECT} else PROJECT

    address = urlsplit(endpoint)
    if (address.scheme != 'http' or address.hostname not in {'localhost', '127.0.0.1', '::1'}
            or address.username or address.password or address.query or address.fragment or address.path):
        raise ValueError('Phoenix 주소에는 로컬 HTTP 원본 주소만 지정하세요.')
    provider = TracerProvider(resource=Resource({
        'service.name': 'auction-rights-agent',
        'openinference.project.name': project,
    }))
    provider.add_span_processor(BatchSpanProcessor(TracePrivacyExporter(OTLPSpanExporter(
        endpoint=f'{endpoint}/v1/traces', headers={'x-project-name': project}, timeout=4,
    ), project)))
    return provider


def provider():
    endpoint = os.environ.get('AUCTION_PHOENIX_ENDPOINT', '').strip().rstrip('/')
    return _provider(endpoint, os.environ.get('AUCTION_PHOENIX_PROJECT', PROJECT)) if endpoint else None


def flush():
    active_provider = provider()
    return active_provider.force_flush(timeout_millis=10000) if active_provider is not None else False


@contextmanager
def span(name, kind, **attributes):
    active_provider = provider()
    if active_provider is None:
        yield None
        return
    attrs = {'openinference.span.kind': kind, **{key: val for key, val in attributes.items() if val is not None}}
    tracer = active_provider.get_tracer('auction_agent')
    with tracer.start_as_current_span(name, attributes=attrs, record_exception=False,
                                      set_status_on_exception=False) as active:
        try:
            yield active
        except Exception as error:
            fail(active, type(error).__name__)
            raise


def fail(active, code):
    if active is not None:
        from opentelemetry.trace import Status, StatusCode

        active.set_status(Status(StatusCode.ERROR, code))


def current_attributes(**attributes):
    if provider() is not None:
        from opentelemetry.trace import get_current_span

        get_current_span().set_attributes({key: val for key, val in attributes.items() if val is not None})


def record_model(active, response):
    if active is None:
        return
    usage = response.get('usageMetadata') or {}
    active.set_attribute('gemini.usage_available', bool(usage))
    mapping = {
        'promptTokenCount': 'llm.token_count.prompt',
        'candidatesTokenCount': 'llm.token_count.completion',
        'cachedContentTokenCount': 'llm.token_count.prompt_details.cache_read',
        'thoughtsTokenCount': 'llm.token_count.completion_details.reasoning',
        'totalTokenCount': 'llm.token_count.total',
        'toolUsePromptTokenCount': 'auction.tokens.tool_use_prompt',
    }
    for key, attribute in mapping.items():
        if type(usage.get(key)) is int:
            active.set_attribute(attribute, usage[key])
        elif usage and key in ('cachedContentTokenCount', 'thoughtsTokenCount'):
            active.set_attribute(attribute, 0)
    candidates = response.get('candidates') or []
    candidate = candidates[0] if candidates else {}
    finish = candidate.get('finishReason') or (response.get('promptFeedback') or {}).get('blockReason')
    parts = (candidate.get('content') or {}).get('parts', [])
    active.set_attribute('gemini.finish_reason', finish or 'missing')
    active.set_attribute('gemini.tool_requests', sum('functionCall' in part for part in parts))
    if finish != 'STOP' or not any('functionCall' in part for part in parts):
        fail(active, 'no_complete_tool_call')


def record_tool(active, name, args, output, turn):
    if active is None:
        return
    active.set_attribute('auction.model_turn', turn)
    if name == 'read_page':
        doc = output.get('document_id')
        if isinstance(doc, str) and re.fullmatch(r'(specification|status_report|appraisal|registry)-[0-9]+', doc):
            active.set_attribute('auction.document_id', doc)
            active.set_attribute('auction.page', output['page'])
            active.set_attribute('auction.excerpt_ids', output.get('excerpt_ids', []))
            if 'sale_scope_excerpt_ids' in output:
                active.set_attribute('auction.sale_scope_excerpt_ids', output['sale_scope_excerpt_ids'])
    if name == 'lookup_law_article':
        active.set_attribute('auction.http_requests', len(output.get('http_steps', [])))
        if source := output.get('source'):
            active.set_attribute('auction.source_id', source['id'])
            active.set_attribute('auction.law_label', source['label'])
    if progress := output.get('document_progress'):
        active.set_attribute('auction.unread_required', progress['unread_required'])
    if name == 'submit_report':
        accepted = output.get('accepted') is True
        active.set_attribute('auction.report_accepted', accepted)
        if not accepted:
            error = output.get('error', '')
            code = output.get('error_code') or next(
                (reason for text, reason in REJECTIONS.items() if text in error), 'report_validation_failed',
            )
            if output.get('status') == 'execution_limit':
                code = 'execution_limit'
            active.set_attribute('auction.rejection_reason', code)
            fail(active, code)
    elif 'error' in output or output.get('status') not in (None, 'ok', 'read', 'no_available_excerpt'):
        fail(active, output.get('status') or 'tool_input_error')
    if output.get('cached') is True:
        active.set_attribute('auction.tool_cache_hit', True)


def finish_run(active, result):
    if active is None:
        return
    state = result['state']
    budget = result.get('execution_budget', {})
    active.set_attributes({
        'auction.run_state': state,
        'auction.model_calls': result['model_calls'],
        'auction.tool_calls': len(result['tool_calls']),
        'auction.stop_reason': result['stop_reason'],
    })
    if budget.get('blocked_event'):
        active.set_attribute('auction.blocked_event', budget['blocked_event'])
    if memory := result.get('session_memory'):
        active.set_attributes({'auction.memory_lookup': memory['lookup'], 'auction.memory_reason': memory['reason']})
    if state == 'complete':
        active.set_attribute('auction.verdict', result['report']['assessment']['verdict'])
    else:
        fail(active, 'incomplete_review')
