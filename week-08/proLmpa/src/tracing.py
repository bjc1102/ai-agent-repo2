"""
tracing.py -- Arize Phoenix 관측 초기화 (week-07 그대로).
"""

from opentelemetry import trace


def setup_tracing(project_name: str):
    """Phoenix register() + LangChainInstrumentor를 초기화하고 (tracer, provider)를 반환한다."""
    tracer_provider = None
    try:
        from phoenix.otel import register
        from openinference.instrumentation.langchain import LangChainInstrumentor

        tracer_provider = register(
            project_name=project_name,
            endpoint="http://localhost:6006/v1/traces",
        )
        LangChainInstrumentor().instrument(tracer_provider=tracer_provider)
        print(f"[tracing] Phoenix 연결 완료 -- 프로젝트: {project_name}")
    except Exception as e:
        print(f"[tracing] Phoenix 연결 실패 (비필수): {e}")

    return trace.get_tracer(__name__), tracer_provider
