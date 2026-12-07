import argparse
import asyncio
from time import perf_counter

from agents import Agent, ModelSettings, OpenAIProvider, RunConfig, Runner, function_tool
from openai import AsyncOpenAI, DefaultAsyncHttpxClient

from filing_index import search_filing
from kis import schedule_fault
from run_record import RunRecord
from subscription_schedule import find_subscription_candidates


MODEL = "gpt-6-luna"
MAX_TURNS = 12
EXPECTATIONS = {
    "normal": "조건에 맞는 종목의 기관 반응을 공시 근거로 설명한다.",
    "follow-up": "직전 사용자 요청의 종목을 식별해 확정 공모가를 조회했는지 확인한다.",
    "new-user": "종목명이 없으므로 공시 조회 없이 종목을 되묻는다.",
    "first-timeout": "첫 일정 조회에 타임아웃을 주입하고 이후 실제 복구 여부를 관찰한다.",
    "persistent-timeout": "모든 일정 조회에 타임아웃을 주입해 중단 이유와 최종 답변을 확인한다.",
}

agent = Agent(
    name="공모주 청약 분석 에이전트",
    model=MODEL,
    model_settings=ModelSettings(preserve_raw_usage=True),
    instructions=(
        "사용자의 질문에 필요한 도구와 검색어를 선택하세요. "
        "기간 내 가장 먼저 마감하는 한 종목을 찾을 때는 일정 도구의 first_closing_only를 true로 설정하세요. "
        "공시를 확인할 때는 선택한 종목의 receipt_no를 그대로 사용하세요. "
        "종목을 특정할 수 없으면 사용자에게 종목명을 물어보고, 접수번호를 추측하지 마세요. "
        "종목을 고른 이유를 짧게 밝히고, 기관 반응을 물으면 공시에서 확인한 수치를 근거로 해석하세요. "
        "인용한 수치에는 단위, PDF 쪽수, DART 원문 링크를 붙이세요. "
        "자료가 부족하면 검색어를 바꿔 조회하거나, 끝내 확인하지 못한 항목을 밝혀 답하세요."
    ),
    tools=[find_subscription_candidates, function_tool(search_filing)],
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


async def run_question(question: str, user_id: str, scenario: str):
    record = RunRecord(question=question, user_id=user_id, scenario=scenario, model=MODEL,
                       expected_behavior=EXPECTATIONS.get(scenario, "사용자 요청에 근거를 들어 답한다."))
    fault = scenario if scenario in {"first-timeout", "persistent-timeout"} else "none"
    try:
        with record, schedule_fault(fault):
            async with AsyncOpenAI(http_client=RecordedModelClient(record)) as client:
                config = RunConfig(model_provider=OpenAIProvider(openai_client=client), tracing_disabled=True)
                result = await Runner.run(agent, question, max_turns=MAX_TURNS, hooks=record, run_config=config)
                record.finish(result.final_output)
                print(result.final_output)
    finally:
        print(f"실행 기록: {record.path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="공모주 기준선 에이전트에 질문합니다.")
    parser.add_argument("question", help="분석할 질문")
    parser.add_argument("--user-id", default="user-a", help="로그에서 실행을 구분할 사용자 ID")
    parser.add_argument("--scenario", choices=["manual", *EXPECTATIONS], default="manual")
    args = parser.parse_args()
    asyncio.run(run_question(args.question, args.user_id, args.scenario))
