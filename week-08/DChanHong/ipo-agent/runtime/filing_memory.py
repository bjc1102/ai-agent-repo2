"""검증을 통과한 표의 발췌만 저장하고, 복원 시에도 현재 원본과 다시 대조한다."""

from datetime import datetime

from runtime.filing_response import FilingResponse
from runtime.filing_validation import recheck_excerpts
from runtime.memory import source_id


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.isoformat() if parsed.tzinfo else None


def _citation(receipt, page, quote, retrieved_at):
    # 발췌문은 원문 조각과 내용이 다르다. 새 ID를 부여해 다음 턴에서 본문과 함께 대조한다.
    return {"source_id": source_id(receipt, page, quote), "page": page,
            "quote": quote, "retrieved_at": retrieved_at}


def _state(company, receipt, evidence, as_of):
    return {
        "company": company, "receipt_no": receipt, "as_of": as_of,
        "source_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}",
        "evidence": evidence, "pending": [],
    }


def restore_verified(previous: dict | None, reference: dict | None) -> dict | None:
    """이전 답변, 임의 URL, pending, 출처를 확인하지 못한 인용은 후속 입력에 넘기지 않는다."""
    if not previous or not reference:
        return None
    company, receipt = previous.get("company"), previous.get("receipt_no")
    if (not isinstance(company, str) or not company.strip() or company != reference.get("company")
            or not isinstance(receipt, str) or len(receipt) != 14 or not receipt.isascii()
            or not receipt.isdigit() or receipt != reference.get("receipt_no")):
        return None
    citations = []
    stored = previous.get("evidence")
    for item in stored if isinstance(stored, list) else []:
        if not isinstance(item, dict) or type(item.get("page")) is not int:
            continue
        quote = item.get("quote")
        if (not isinstance(quote, str) or not quote.strip()
                or item.get("receipt_no", receipt) != receipt or item.get("company", company) != company):
            continue
        if "source_id" in item and item["source_id"] != source_id(receipt, item["page"], quote):
            continue
        timestamp = _timestamp(item.get("retrieved_at"))
        if timestamp:
            citations.append({**item, "retrieved_at": timestamp})
    excerpts = recheck_excerpts({"company": company, "receipt_no": receipt, "evidence": citations}, reference)
    times = {item["page"]: item["retrieved_at"] for item in citations}
    evidence = [_citation(receipt, page, quote, times[page]) for page, quote in excerpts.items()]
    return _state(company, receipt, evidence, _timestamp(previous.get("as_of")))


def memory_for_response(response: FilingResponse, previous: dict | None, started_at: str) -> dict | None:
    """previous는 restore_verified를 거친 같은 사용자의 상태다. 차단 시 기존 상태를 보존한다."""
    analysis = response.analysis
    if not response.decision.can_save or analysis is None or not response.excerpts:
        return None
    company, receipt = analysis.company, analysis.receipt_no
    same = previous and (previous["company"], previous["receipt_no"]) == (company, receipt)
    by_page = {item["page"]: item for item in previous["evidence"]} if same else {}
    as_of = previous.get("as_of") if same else None
    for page, quote in response.excerpts.items():
        if page not in by_page or by_page[page]["quote"] != quote:
            by_page[page] = _citation(receipt, page, quote, started_at)
            as_of = started_at
    saved = _state(company, receipt, list(by_page.values()), as_of)
    saved["last_answer"] = response.answer
    return saved
