from datetime import date, timedelta

from agents import function_tool
from pydantic import BaseModel

from filing_index import indexed_receipts
from kis import KisError, is_regular_offer, kis_client, kis_date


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


@function_tool(output_type=SubscriptionSchedule)
def find_subscription_candidates(
    start: date, end: date, first_closing_only: bool = False,
) -> SubscriptionSchedule:
    """기간과 겹치는 일반 공모주 청약 일정과 공시 검색용 receipt_no를 조회한다.

    Args:
        start: 조회 시작일 (포함).
        end: 조회 종료일 (포함).
        first_closing_only: 가장 먼저 마감하는 한 종목을 요청하면 True. 마감일이 같으면 회사명순으로 선택한다.
    """
    schedule = SubscriptionSchedule(start=start, end=end, candidates=[], issues=[])
    if start > end:
        schedule.issues.append("조회 시작일이 종료일보다 늦습니다.")
        return schedule
    try:
        # KIS는 청약 시작일로 조회하므로 이미 시작한 청약도 가져온다.
        rows = kis_client().offers(start - timedelta(days=31), end)
    except KisError as exc:
        schedule.issues.append(str(exc))
        return schedule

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
