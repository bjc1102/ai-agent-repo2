"""Verify that rebuilding a span removes free text across export surfaces."""
import unittest

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.trace import Link, SpanContext, Status, StatusCode, TraceFlags, TraceState

from trace_privacy import TracePrivacyExporter


class CaptureExporter:
    def export(self, spans):
        self.spans = spans
        return SpanExportResult.SUCCESS


class PrivacyExporterTest(unittest.TestCase):
    def test_export_preserves_review_signals_and_discards_private_text(self):
        marker = 'synthetic-contact@example.invalid'
        context = SpanContext(1, 2, False, TraceFlags(1), TraceState((('case', 'fixture-contact'),)))
        parent = SpanContext(1, 3, False)
        incoming = ReadableSpan(
            'auction.review', context=context, parent=parent,
            resource=Resource({'fixture.metadata': marker}),
            attributes={
                'openinference.span.kind': 'AGENT',
                'auction.run_state': 'incomplete',
                'auction.stop_reason': marker,
                'auction.blocked_event': 'http',
                'auction.scenario': marker,
                'session.id': marker,
                'auction.law_label': '민사집행법 제91조',
                'auction.source_id': 'law-009290-009100',
                'auction.excerpt_ids': ('1-2', marker),
                'auction.rejection_reason': marker,
                'llm.token_count.prompt': 120,
                'fixture.text': marker,
            },
            events=[
                Event('gemini.attempt_failed', {'auction.model_turn': 1, 'auction.cause': marker}),
                Event('fixture.event', {'fixture.text': marker}),
            ],
            links=[Link(parent, {'fixture.link': marker})],
            status=Status(StatusCode.ERROR, marker),
        )
        capture = CaptureExporter()
        exporter = TracePrivacyExporter(capture, 'auction-rights-week08')
        self.assertIs(exporter.export((incoming,)), SpanExportResult.SUCCESS)
        result, = capture.spans
        self.assertEqual((result.context.trace_id, result.parent.span_id), (1, 3))
        self.assertEqual(len(result.context.trace_state), 0)
        self.assertEqual(result.status.description, 'error')
        self.assertEqual(result.attributes['auction.stop_reason'], 'execution_limit')
        self.assertEqual(result.attributes['auction.blocked_event'], 'http')
        self.assertEqual(result.attributes['auction.law_label'], '민사집행법 제91조')
        self.assertEqual(result.attributes['auction.excerpt_ids'], ('1-2',))
        self.assertEqual(result.attributes['llm.token_count.prompt'], 120)
        self.assertNotIn('session.id', result.attributes)
        self.assertNotIn('auction.scenario', result.attributes)
        self.assertNotIn('auction.rejection_reason', result.attributes)
        self.assertNotIn('fixture.text', result.attributes)
        self.assertNotIn('fixture.metadata', result.resource.attributes)
        self.assertEqual(len(result.links), 0)
        event, = result.events
        self.assertEqual(event.name, 'gemini.attempt_failed')
        self.assertEqual(dict(event.attributes), {'auction.model_turn': 1})


if __name__ == '__main__':
    unittest.main()
