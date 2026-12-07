from datetime import date, timedelta

from agents import function_tool
from agents.tool_context import ToolContext
from pydantic import BaseModel

from prompts.instructions import SCHEDULE_TOOL_DESCRIPTION
from runtime.retry import LookupFailure, lookup_tools_enabled, run_lookup

from .filing_index import indexed_receipts
from .kis import is_regular_offer, kis_client, kis_date


class SubscriptionCandidate(BaseModel):
    company: str
    stock_code: str
    opens_on: date
    closes_on: date
    receipt_no: str | None = None


class SubscriptionSchedule(BaseModel):
    start: date
    end: date
    candidates: list[SubscriptionCandidate]
    issues: list[str]


def _lookup_schedule(
    start: date, end: date, first_closing_only: bool = False,
) -> SubscriptionSchedule:
    schedule = SubscriptionSchedule(start=start, end=end, candidates=[], issues=[])
    if start > end:
        raise LookupFailure("조회 시작일이 종료일보다 늦습니다.")
    # KIS는 청약 시작일로 조회하므로 이미 시작한 청약도 가져온다.
    rows = kis_client().offers(start - timedelta(days=31), end)

    candidates = {}
    for row in rows:
        company = row["isin_name"].strip()
        if not is_regular_offer(company):
            continue
        period = (row.get("subscr_dt") or "").split("~")
        try:
            opens = kis_date(period[0])
            closes = kis_date(period[-1])
            if not opens or not closes or opens > closes:
                raise ValueError
        except ValueError:
            schedule.issues.append(f"{company} 청약 기간 확인 불가")
            continue
        if opens <= end and start <= closes:
            code = row["sht_cd"].strip()
            candidates[code, opens] = SubscriptionCandidate(
                company=company, stock_code=code, opens_on=opens, closes_on=closes,
            )

    ordered = sorted(candidates.values(), key=lambda c: (c.closes_on, c.company, c.stock_code))
    schedule.candidates = ordered[:1] if first_closing_only else ordered
    companies = sorted({c.company for c in schedule.candidates})
    receipts = indexed_receipts(companies)
    for candidate in schedule.candidates:
        numbers = receipts.get(candidate.company, set())
        if len(numbers) == 1:
            candidate.receipt_no = next(iter(numbers))
        elif numbers:
            schedule.issues.append(f"{candidate.company} 공시가 여러 건이어서 접수번호를 특정할 수 없습니다.")
    return schedule


def _find_subscription_candidates(
    ctx: ToolContext, start: date, end: date, first_closing_only: bool = False,
) -> SubscriptionSchedule:
    try:
        return run_lookup(
            ctx.tool_name, ctx.tool_call_id, _lookup_schedule,
            start=start, end=end, first_closing_only=first_closing_only,
        )
    except LookupFailure as exc:
        return SubscriptionSchedule(start=start, end=end, candidates=[], issues=[str(exc)])


# SDK가 도구를 등록할 때 이 문서의 Args 절에서 각 인자의 설명을 읽는다.
_find_subscription_candidates.__doc__ = SCHEDULE_TOOL_DESCRIPTION
find_subscription_candidates = function_tool(
    _find_subscription_candidates,
    name_override="find_subscription_candidates",
    output_type=SubscriptionSchedule,
    docstring_style="google",
    is_enabled=lookup_tools_enabled,
)
