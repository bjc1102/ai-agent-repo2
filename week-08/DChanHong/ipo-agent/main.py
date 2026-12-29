import argparse
import asyncio
import json
from pathlib import Path
from time import perf_counter

from agents import Agent, ModelSettings, OpenAIProvider, RunConfig, Runner
from openai import AsyncOpenAI, DefaultAsyncHttpxClient

from prompts.instructions import AGENT_INSTRUCTIONS, BUDGET_FINAL_INSTRUCTIONS
from runtime.filing_guard import check_response, filing_rules, interrupted_target, interruption_notice
from runtime.filing_memory import memory_for_response, restore_verified
from runtime.memory import DB_PATH, AnalysisAnswer, MemoryStore, analysis_to_save, verified_evidence
from runtime.retry import MAX_TOOL_CALLS, lookup_tools_enabled, retry_scope
from runtime.run_record import RUN_STAGES, RunRecord, run_output_dir
from runtime.tool_policy import target_scope
from runtime.token_budget import DEFAULT_TOKEN_LIMIT, TokenBudgetExceeded
from tools.filing_index import search_filing_tool
from tools.kis import schedule_fault
from tools.subscription_schedule import find_subscription_candidates


MODEL = "gpt-6-luna"
STANDARD_SETTINGS = ModelSettings(
    verbosity="low",
    preserve_raw_usage=True,
    extra_args={"service_tier": "default"},
)
MAX_TURNS = 12
EXPECTATIONS = {
    "normal": "조건에 맞는 종목의 기관 반응을 공시 근거로 설명한다.",
    "follow-up": "직전 요청의 종목을 식별해 검증된 근거를 재사용하거나 공시에서 확정 공모가를 확인한다.",
    "new-user": "종목명이 없으므로 공시 조회 없이 종목을 되묻는다.",
    "first-timeout": "첫 일정 조회에 타임아웃을 주입하고 이후 실제 복구 여부를 관찰한다.",
    "persistent-timeout": "모든 일정 조회에 타임아웃을 주입해 중단 이유와 최종 답변을 확인한다.",
}


def agent_instructions(context, agent):
    instructions = AGENT_INSTRUCTIONS
    if context.context == "model-cost":
        instructions += (" 수요예측 표의 '건수' 행은 참여 신청 건수이며 단위는 '건'입니다."
                         " 고유 기관 수를 따로 확인한 경우에만 '곳'으로 표기하세요.")
    if lookup_tools_enabled(context, agent):
        return instructions
    return f"{instructions}\n{BUDGET_FINAL_INSTRUCTIONS}"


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
        body = json.loads(request.content or b"{}")
        choice = body.get("tool_choice", "omitted")
        request_settings = {
            "requested_tier": body.get("service_tier", "auto"),
            "tool_choice": choice if isinstance(choice, str) else (choice or {}).get("type"),
            "verbosity": (body.get("text") or {}).get("verbosity"),
        }
        actual_tier = None
        try:
            response = await super().send(request, **kwargs)
            if response.is_success and "application/json" in response.headers.get("content-type", ""):
                await response.aread()
                actual_tier = response.json().get("service_tier")
        except Exception as exc:
            self.record.model_http(elapsed_seconds=perf_counter() - start, status_code=None,
                                   error=type(exc).__name__, retry=retry, **request_settings)
            raise
        self.record.model_http(elapsed_seconds=perf_counter() - start, status_code=response.status_code,
                               error=None, retry=retry, actual_tier=actual_tier, **request_settings)
        return response


def build_model_input(question, previous_analysis, *, cache_memory=False):
    if previous_analysis is None:
        return question
    reference = {key: previous_analysis[key] for key in ("company", "receipt_no", "as_of", "source_url", "pending")
                 if key in previous_analysis}
    evidence = verified_evidence(previous_analysis)
    if evidence:
        reference["evidence"] = evidence
    memory_content = json.dumps({"previous_analysis": reference}, ensure_ascii=False)
    if cache_memory:
        memory_content = [{
            "type": "input_text",
            "text": memory_content,
            "prompt_cache_breakpoint": {"mode": "explicit"},
        }]
    return [
        {"role": "developer", "content": memory_content},
        {"role": "user", "content": question},
    ]


async def invoke_agent(inputs, record):
    async with AsyncOpenAI(http_client=RecordedModelClient(record)) as client:
        config = RunConfig(model_provider=OpenAIProvider(openai_client=client), tracing_disabled=True)
        if record.report["stage"] == "prompt-caching":
            config.model_settings = ModelSettings(
                prompt_cache_options={"mode": "explicit"},
            )
        elif record.report["stage"] == "model-cost":
            config.model_settings = STANDARD_SETTINGS
        result = await Runner.run(agent, inputs, max_turns=MAX_TURNS, hooks=record, run_config=config,
                                  context=record.report["stage"])
        return result.final_output_as(AnalysisAnswer, raise_if_incorrect_type=True)


async def run_question(
    question: str, user_id: str, scenario: str, *,
    db_path=DB_PATH, log_dir=None, invoke=invoke_agent, tool_limit=MAX_TOOL_CALLS,
    session_id=None, trace_export=None, stage="manual", comparison_id=None, defended=True, filing_reference=None,
):
    record = RunRecord(
        question=question, user_id=user_id, scenario=scenario, model=MODEL,
        expected_behavior=EXPECTATIONS.get(scenario, "사용자 요청에 근거를 들어 답한다."),
        log_dir=log_dir, session_id=session_id, trace_export=trace_export,
        stage=stage, comparison_id=comparison_id,
        token_limit=DEFAULT_TOKEN_LIMIT if defended else None,
    )
    fault = scenario if scenario in {"first-timeout", "persistent-timeout"} else "none"
    try:
        with record, retry_scope(tool_limit), schedule_fault(fault):
            record.report.update(tool_limit=tool_limit, integrity_enabled=defended)
            store = MemoryStore(db_path)
            request_no, before, interrupted = store.begin_with_interruption(user_id)
            record.report["state_before"] = before
            previous = before
            if defended:
                record.report["interruption_before"] = interrupted
                # 중단 대상 미확정({})도 이전 분석보다 우선한다. 종목을 추측하지 않는다.
                source = interrupted if interrupted is not None else before
                previous = restore_verified(source, filing_reference)
                if interrupted and not filing_reference:
                    previous = interrupted
            output = None
            proposed = None
            interruption = None
            try:
                inputs = build_model_input(question, previous, cache_memory=stage == "prompt-caching")
                with target_scope(filing_rules(record, previous, filing_reference) if defended else {}):
                    output = await invoke(inputs, record)
                if defended:
                    started = perf_counter()
                    citation_checks = {}
                    response = check_response(output, record.events, previous, filing_reference,
                                              citation_checks=citation_checks)
                    record.record_output_policy(response.decision, perf_counter() - started,
                                                citation_checks=citation_checks)
                    answer = response.answer
                    proposed = memory_for_response(response, previous, record.report["started_at"])
            except TokenBudgetExceeded:
                if not record.token_stop:
                    raise
                interruption = interrupted_target(record.events, filing_reference)
                answer = interruption_notice(interruption)
            finally:
                if not defended:
                    # 방어 전 동작을 재현하는 비교 실험에서만 사용한다.
                    proposed = analysis_to_save(output, record.events, before, record.report["started_at"])
                    if output is not None and output.analysis is not None and proposed is None:
                        record.report["memory_issue"] = "이번 조회 결과 또는 같은 공시의 검증된 이전 인용으로 분석을 확인하지 못했습니다."
                status, after = store.finish(user_id, request_no, proposed, interruption=interruption)
                record.report.update(memory_write=status, state_after=after)
                if defended and status != "superseded":
                    if status == "saved":
                        interrupted = None
                    elif interruption is not None:
                        interrupted = interruption
                    record.report["interruption_after"] = interrupted
            if not defended:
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
    parser.add_argument("--filing-reference", type=Path, help="검색 사본과 분리된 검증용 공시 원본 표 JSON")
    args = parser.parse_args()
    try:
        log_dir = run_output_dir(args.stage, args.comparison_id)
        reference = None
        if args.filing_reference:
            reference = json.loads(args.filing_reference.read_text(encoding="utf-8"))
            if not isinstance(reference, dict):
                parser.error("검증용 공시 표는 JSON 객체여야 합니다.")
    except (OSError, ValueError) as exc:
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
                                 stage=args.stage, comparison_id=args.comparison_id, filing_reference=reference))
    finally:
        if client is not None:
            client.shutdown()
