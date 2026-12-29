"""응답의 처리 등급과 토큰 사용량으로 모델 및 임베딩 비용을 추산한다."""

from collections import defaultdict
from decimal import Decimal


CHECKED_ON = "2026-12-12"
PRICING = "https://developers.openai.com/api/docs/pricing"
EMBEDDING_PRICING = "https://developers.openai.com/api/docs/models/text-embedding-3-small"


def estimate_cost(
    *,
    service: str,
    model: str | None = None,
    input_tokens: int | None = None,
    cached_input_tokens: int | None = None,
    output_tokens: int | None = None,
    cache_write_tokens: int | None = None,
    cache_write_12h_tokens: int | None = None,
    service_tier: str | None = "default",
    sent: bool = True,
) -> dict:
    if not sent:
        return {"status": "not_incurred", "amount": 0, "currency": None}

    unknown = {"status": "unknown", "amount": None, "currency": None}
    if model not in ("gpt-6-luna", "text-embedding-3-small"):
        return {**unknown, "reason": f"{service} 호출에 대해 확인된 단가가 없습니다."}
    if input_tokens is None or input_tokens < 0:
        return {**unknown, "currency": "USD", "reason": "입력 토큰 사용량 미확인"}

    if model == "text-embedding-3-small":
        rates = {"input": Decimal("0.02")}
        tokens = {"input": input_tokens}
        source = EMBEDDING_PRICING
    else:
        if service_tier not in ("default", "standard", "flex"):
            return {**unknown, "currency": "USD", "reason": "실제 모델 처리 등급의 단가 미확인"}
        if cached_input_tokens is None or output_tokens is None:
            return {**unknown, "currency": "USD", "reason": "출력 또는 캐시 입력 사용량 미확인"}

        # 기본 30분 캐시 설정을 사용한다. API가 12시간 쓰기 사용량을 제공하면 별도 단가를 적용한다.
        writes = cache_write_tokens or 0
        writes_12h = cache_write_12h_tokens or 0
        tokens = {
            "input": input_tokens - cached_input_tokens - writes,
            "cached_input": cached_input_tokens,
            "cache_write_30m": writes - writes_12h,
            "cache_write_12h": writes_12h,
            "output": output_tokens,
        }
        if min(tokens.values()) < 0:
            return {**unknown, "currency": "USD", "reason": "토큰 내역이 전체 사용량과 불일치"}
        rates = {
            "input": Decimal("0.10"),
            "cached_input": Decimal("0.01"),
            "cache_write_30m": Decimal("0.125"),
            "cache_write_12h": Decimal("0.25"),
            "output": Decimal("0.50"),
        }
        if service_tier == "flex":
            rates = {kind: rate / 2 for kind, rate in rates.items()}
        if input_tokens > 272_000:
            for kind in rates:
                rates[kind] *= Decimal("1.5") if kind == "output" else 2
        source = PRICING

    amount = sum(tokens[kind] * rate for kind, rate in rates.items()) / 1_000_000
    return {
        "status": "estimated",
        "amount": float(amount),
        "currency": "USD",
        "basis": f"{'flex' if service_tier == 'flex' else 'standard'} text, synchronous, global endpoint",
        "tokens_by_rate": tokens,
        "rates_per_million": {kind: float(rate) for kind, rate in rates.items()},
        "pricing_source": source,
        "pricing_checked_on": CHECKED_ON,
    }


def summarize_costs(events) -> dict:
    """도구 실행을 중복 합산하지 않도록 비용이 기록된 외부 호출만 집계한다."""
    totals = defaultdict(Decimal)
    retry_totals = defaultdict(Decimal)
    unknown_count = 0
    retry_unknown_count = 0
    for event in events:
        cost = event.get("cost")
        if cost is None or cost["status"] == "not_incurred":
            continue
        retry = event.get("retry", False)
        if cost["status"] == "unknown":
            unknown_count += 1
            retry_unknown_count += int(retry)
            continue
        currency = cost["currency"]
        amount = Decimal(str(cost["amount"]))
        totals[currency] += amount
        if retry:
            retry_totals[currency] += amount

    return {
        "known_subtotals": {ccy: float(value) for ccy, value in totals.items()},
        "retry_known_subtotals": {ccy: float(retry_totals[ccy]) for ccy in totals},
        "unknown_count": unknown_count,
        "retry_unknown_count": retry_unknown_count,
    }
