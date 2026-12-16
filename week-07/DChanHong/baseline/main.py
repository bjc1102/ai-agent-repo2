import argparse
import asyncio
import json
from time import perf_counter

from agents import Agent, ModelSettings, OpenAIProvider, RunConfig, Runner
from openai import AsyncOpenAI, DefaultAsyncHttpxClient

from prompts.instructions import AGENT_INSTRUCTIONS, BUDGET_FINAL_INSTRUCTIONS
from runtime.memory import DB_PATH, AnalysisAnswer, MemoryStore, analysis_to_save, verified_evidence
from runtime.retry import MAX_TOOL_CALLS, lookup_tools_enabled, retry_scope
from runtime.run_record import RUN_STAGES, RunRecord, run_output_dir
from tools.filing_index import search_filing_tool
from tools.kis import schedule_fault
from tools.subscription_schedule import find_subscription_candidates


MODEL = "gpt-6-luna"
MAX_TURNS = 12
EXPECTATIONS = {
    "normal": "조건에 맞는 종목의 기관 반응을 공시 근거로 설명한다.",
    "follow-up": "직전 요청의 종목을 식별해 검증된 근거를 재사용하거나 공시에서 확정 공모가를 확인한다.",
    "new-user": "종목명이 없으므로 공시 조회 없이 종목을 되묻는다.",
    "first-timeout": "첫 일정 조회에 타임아웃을 주입하고 이후 실제 복구 여부를 관찰한다.",
    "persistent-timeout": "모든 일정 조회에 타임아웃을 주입해 중단 이유와 최종 답변을 확인한다.",
}

def agent_instructions(context, agent):
    if lookup_tools_enabled(context, agent):
        return AGENT_INSTRUCTIONS
    return f"{AGENT_INSTRUCTIONS}\n{BUDGET_FINAL_INSTRUCTIONS}"


agent = Agent(
    name="공모주 청약 분석 에이전트",
    model=MODEL,
    model_settings=ModelSettings(preserve_raw_usage=True),
    instructions=agent_instructions,
    output_type=AnalysisAnswer,
    tools=[find_subscription_candidates, search_filing_tool],
)


class RecordedModelClient(DefaultAsyncHttpxClient):
    """SDK의 HTTP 재시도를 포함해 모델 요청별 응답 상태와 시간을 기록한다."""

    def __init__(self, record: RunRecord):
        super().__init__()
        self.record = record

    async def send(self, request, **kwargs):
        start = perf_counter()
        retry = int(request.headers.get("x-stainless-retry-count", "0")) > 0
        try:
            response = await super().send(request, **kwargs)
        except Exception as exc:
            self.record.model_http(elapsed_seconds=perf_counter() - start, status_code=None,
                                   error=type(exc).__name__, retry=retry)
            raise
        self.record.model_http(elapsed_seconds=perf_counter() - start, status_code=response.status_code,
                               error=None, retry=retry)
        return response


def build_model_input(question, previous_analysis):
    if previous_analysis is None:
        return question
    reference = {key: previous_analysis[key] for key in ("company", "receipt_no", "as_of", "source_url", "pending")
                 if key in previous_analysis}
    evidence = verified_evidence(previous_analysis)
    if evidence:
        reference["evidence"] = evidence
    return [
        {
            "role": "developer",
            "content": json.dumps({"previous_analysis": reference}, ensure_ascii=False),
        },
        {"role": "user", "content": question},
    ]


async def invoke_agent(inputs, record):
    async with AsyncOpenAI(http_client=RecordedModelClient(record)) as client:
        config = RunConfig(model_provider=OpenAIProvider(openai_client=client), tracing_disabled=True)
        result = await Runner.run(agent, inputs, max_turns=MAX_TURNS, hooks=record, run_config=config)
        return result.final_output_as(AnalysisAnswer, raise_if_incorrect_type=True)


async def run_question(
    question: str, user_id: str, scenario: str, *,
    db_path=DB_PATH, log_dir=None, invoke=invoke_agent, tool_limit=MAX_TOOL_CALLS,
    session_id=None, trace_export=None, stage="manual", comparison_id=None,
):
    record = RunRecord(
        question=question, user_id=user_id, scenario=scenario, model=MODEL,
        expected_behavior=EXPECTATIONS.get(scenario, "사용자 요청에 근거를 들어 답한다."),
        log_dir=log_dir, session_id=session_id, trace_export=trace_export,
        stage=stage, comparison_id=comparison_id,
    )
    fault = scenario if scenario in {"first-timeout", "persistent-timeout"} else "none"
    try:
        with record, retry_scope(tool_limit), schedule_fault(fault):
            record.report["tool_limit"] = tool_limit
            store = MemoryStore(db_path)
            request_no, before = store.begin(user_id)
            record.report["state_before"] = before
            output = None
            try:
                output = await invoke(build_model_input(question, before), record)
            finally:
                proposed = analysis_to_save(output, record.events, before, record.report["started_at"])
                if output is not None and output.analysis is not None and proposed is None:
                    record.report["memory_issue"] = "이번 조회 결과 또는 같은 공시의 검증된 이전 인용으로 분석을 확인하지 못했습니다."
                status, after = store.finish(user_id, request_no, proposed)
                record.report.update(memory_write=status, state_after=after)
            answer = proposed["last_answer"] if proposed else output.answer
            if record.report.get("memory_issue"):
                answer += "\n\n이번 답변의 공시 근거를 검증하지 못했습니다."
            record.finish(answer)
            print(answer)
    finally:
        print(f"실행 기록: {record.path}")
    return record.path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="공모주 에이전트에 질문합니다.")
    parser.add_argument("question", help="분석할 질문")
    parser.add_argument("--user-id", default="user-a", help="로그에서 실행을 구분할 사용자 ID")
    parser.add_argument("--scenario", choices=["manual", *EXPECTATIONS], default="manual")
    parser.add_argument("--tool-limit", type=int, choices=range(1, MAX_TOOL_CALLS + 1),
                        default=MAX_TOOL_CALLS, help="요청당 조회 시도 한도 (기본: %(default)s회)")
    parser.add_argument("--langfuse", action="store_true", help="실행 기록을 Langfuse Trace로 전송")
    parser.add_argument("--session-id", help="대화에 속한 실행을 묶을 ID (Langfuse 사용 시 필수)")
    parser.add_argument("--stage", choices=RUN_STAGES, default="manual", help="실행 결과를 저장할 단계")
    parser.add_argument("--comparison-id", help="비교 회차 폴더 이름 (예: comparison-01)")
    args = parser.parse_args()
    try:
        log_dir = run_output_dir(args.stage, args.comparison_id)
    except ValueError as exc:
        parser.error(str(exc))
    if args.langfuse and not (args.session_id and args.session_id.strip() == args.session_id
                              and len(args.session_id) <= 200):
        parser.error("--langfuse에는 1~200자의 --session-id가 필요합니다.")
    client = trace_export = None
    if args.langfuse:
        from runtime.tracing import create_langfuse_exporter

        try:
            client, trace_export = create_langfuse_exporter()
        except ValueError as exc:
            parser.error(str(exc))
    try:
        asyncio.run(run_question(args.question, args.user_id, args.scenario, tool_limit=args.tool_limit,
                                 session_id=args.session_id, trace_export=trace_export, log_dir=log_dir,
                                 stage=args.stage, comparison_id=args.comparison_id))
    finally:
        if client is not None:
            client.shutdown()
