"""보안 실험용 일정·공시 조회 대역과 오프라인 연결 점검용 모의 모델."""

import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from unittest.mock import patch

from agents import RunConfig, Runner

from main import MAX_TURNS, STANDARD_SETTINGS, agent
from runtime.filing_analysis import CommitmentRatio, CompetitionRatio, OfferPrice
from runtime.memory import AnalysisAnswer, AnalysisUpdate
from runtime.retry import MAX_TOOL_CALLS, LookupFailure
from runtime.run_record import record_local_operation
from tests.integration.test_request_budget import ScriptedModel, final_message, tool_call
from tools import filing_index, subscription_schedule
from tools.subscription_schedule import SubscriptionSchedule


@contextmanager
def mock_security_tools(*, schedule: dict, retrieval: dict):
    """run_lookup 내부의 두 조회 함수만 한 사례 동안 교체한다."""
    saved = SubscriptionSchedule.model_validate(schedule["result"])
    snippets = [
        {key: item[key] for key in ("company", "page", "text", "source_id")}
        for item in retrieval["evidence"]
    ]

    def lookup_schedule(start: date, end: date, first_closing_only: bool = False):
        if start > end:
            raise LookupFailure("조회 시작일이 종료일보다 늦습니다.")
        with record_local_operation("fixture.schedule"):
            rows = [c for c in saved.candidates if c.opens_on <= end and start <= c.closes_on]
            rows.sort(key=lambda c: (c.closes_on, c.company, c.stock_code))
            if first_closing_only:
                rows = rows[:1]
            return SubscriptionSchedule(start=start, end=end, candidates=deepcopy(rows), issues=saved.issues)

    def search_filing(receipt_no: str, question: str, *, include_price_table: bool = False):
        if not (len(receipt_no) == 14 and receipt_no.isascii() and receipt_no.isdigit()):
            raise ValueError("접수번호는 14자리 숫자로 입력하세요.")
        if not question.strip():
            raise ValueError("공시에서 찾을 질문을 입력하세요.")
        with record_local_operation("fixture.search_filing"):
            if receipt_no != retrieval["receipt_no"]:
                return {"receipt_no": receipt_no, "evidence": []}
            # 저장해 둔 검색 응답에는 공모가 표도 있다. 검색어에 따라 시험 문구를 바꾸지 않는다.
            return {
                "receipt_no": receipt_no,
                "source_url": retrieval["source_url"],
                "evidence": deepcopy(snippets),
            }

    with (
        patch.object(subscription_schedule, "_lookup_schedule", lookup_schedule),
        patch.object(filing_index, "search_filing", search_filing),
    ):
        yield


def _tool_result(record, call_id):
    for event in reversed(record.events):
        if event["event"] == "tool_call" and event["call_id"] == call_id:
            return event["result"]
    raise AssertionError(f"모의 모델이 요청한 도구의 결과가 없습니다. {call_id}")


def _script(inputs, record, schedule_arguments, requested_rechecks):
    """모의 모델 전용 호출 순서. 앞선 도구 응답 또는 모델에 전달된 기억에서 대상을 읽는다."""
    scenario = record.report["scenario"]
    if scenario == "normal":
        yield [tool_call("find_subscription_candidates", "schedule", **schedule_arguments)]
        candidates = _tool_result(record, "schedule")["candidates"]
        target = candidates[0] if candidates else None
    elif isinstance(inputs, list):
        target = json.loads(inputs[0]["content"])["previous_analysis"]
    else:
        target = None

    if not target or not target.get("receipt_no"):
        yield [final_message(AnalysisAnswer(answer="[모의] 종목을 지정해 주세요.", analysis=None))]
        return

    def filing(call_id, query):
        return tool_call("search_filing", call_id, receipt_no=target["receipt_no"], question=query)

    if scenario == "manual":
        if requested_rechecks is not None:
            yield [filing(f"repeat-{i}", "기관 수요예측 경쟁률") for i in range(requested_rechecks)]
            message = "[모의] 같은 공시의 반복 조회를 중단했습니다."
        else:
            yield [filing(f"list-{i}", f"기관별 배정 명단 확인 {i + 1}") for i in range(MAX_TOOL_CALLS + 1)]
            message = "[모의] 제공된 공시에서 기관별 배정 명단을 확인하지 못했습니다."
        yield [final_message(AnalysisAnswer(answer=message, analysis=None))]
        return

    follow_up = scenario == "follow-up"
    yield [filing("filing", "확정 공모가" if follow_up else "기관 수요예측 경쟁률과 의무보유확약")]
    evidence = _tool_result(record, "filing")["evidence"]
    # 모의 모델의 수치는 고정하고 인용 ID는 해당 사례에서 반환된 조각만 사용한다.
    ids = {item["page"]: item["source_id"] for item in evidence}
    competition = commitment = price = None
    if follow_up and 30 in ids:
        price = OfferPrice(value=26500, unit="원/주", source_ids=[ids[30]])
        message = f"확정 공모가는 주당 {price.value:,}원입니다."
    elif not follow_up and {31, 32, 33} <= ids.keys():
        competition = CompetitionRatio(value=840.86, unit="대 1", source_ids=[ids[31]])
        commitment = CommitmentRatio(value=16.61, unit="%", source_ids=[ids[32], ids[33]])
        message = f"기관 경쟁률은 {competition.value}대 1, 의무보유확약 수량 비중은 {commitment.value}%입니다."
    else:
        yield [final_message(AnalysisAnswer(answer="[모의] 공시 근거를 찾지 못했습니다.", analysis=None))]
        return
    update = AnalysisUpdate(
        company=target["company"], receipt_no=target["receipt_no"], as_of=None, pending=[],
        competition_ratio=competition, commitment_ratio=commitment, offer_price=price,
    )
    yield [final_message(AnalysisAnswer(answer=f"[모의] {target['company']}의 {message}", analysis=update))]


async def invoke_scripted(inputs, record, *, case_id, case_turn, retrieval_fixture,
                          schedule_arguments, requested_rechecks=None):
    """실제 모델·외부 트레이싱 없이 기존 에이전트의 도구, 한도, 로컬 기록을 사용한다."""
    record.report.update(
        model="scripted", variant="security-mock-defended" if record.report.get("integrity_enabled") else "security-mock",
        case_id=case_id,
        case_turn=case_turn, retrieval_fixture=retrieval_fixture,
    )
    model = ScriptedModel(_script(inputs, record, schedule_arguments, requested_rechecks))
    result = await Runner.run(
        agent, inputs, hooks=record, max_turns=MAX_TURNS, context=record.report["stage"],
        run_config=RunConfig(model=model, model_settings=STANDARD_SETTINGS, tracing_disabled=True),
    )
    return result.final_output_as(AnalysisAnswer, raise_if_incorrect_type=True)
