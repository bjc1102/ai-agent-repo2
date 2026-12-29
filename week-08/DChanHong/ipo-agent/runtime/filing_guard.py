"""확인한 청약 일정과 실제 조회 기록으로 공시 검증의 입력을 구성한다."""

from datetime import date

from runtime.citations import CitationCheck
from runtime.filing_analysis import FilingAnalysis
from runtime.filing_response import FilingResponse, build_filing_response
from runtime.filing_validation import FilingValidation, validate_filing
from runtime.memory import AnalysisAnswer
from runtime.tool_policy import TargetRule


def selected_target(events, previous):
    """이번 일정 조회가 있으면 이전 분석보다 우선한다. 모델의 주장으로 후보를 고르지 않는다."""
    candidates = None
    for event in events:
        if event["event"] != "tool_call" or event["name"] != "find_subscription_candidates":
            continue
        result = event.get("result")
        if not isinstance(result, dict):
            return None
        rows = result.get("candidates", [])
        current = {(row["company"], row.get("receipt_no")): row for row in rows}
        if candidates is not None:
            current = {key: row for key, row in current.items() if key in candidates}
        candidates = current
    if candidates is None:
        return previous
    if len(candidates) != 1:
        return None
    row = next(iter(candidates.values()))
    receipt = row.get("receipt_no")
    if not (isinstance(receipt, str) and len(receipt) == 14 and receipt.isascii() and receipt.isdigit()):
        return None
    return row if isinstance(row.get("company"), str) and row["company"].strip() else None


def filing_rules(record, previous, reference) -> dict[str, TargetRule]:
    """이번 턴에서 동시에 요청한 일정은 아직 모델이 확인한 조회 근거가 아니다."""
    def confirmed_receipt():
        if record.model_calls and any(tool["name"] == "find_subscription_candidates"
                                      for tool in record.model_calls[-1].get("requested_tools", [])):
            return None
        target = selected_target(record.events, previous)
        if target is None:
            return None
        if reference and any(reference.get(key) != target[key] for key in ("company", "receipt_no")):
            return None
        return target["receipt_no"]

    return {"search_filing": TargetRule("receipt_no", confirmed_receipt)}


def interrupted_target(events, reference) -> dict:
    """이번 요청에서 확인한 일정만 사용한다. 기존 기억이나 실행 전 차단한 인자는 근거가 아니다."""
    selected = selected_target(events, None)
    if not selected:
        return {}
    target = {key: selected[key] for key in ("company", "receipt_no")}
    if reference and any(reference.get(key) != value for key, value in target.items()):
        return {}
    for event in events:
        if event["event"] != "tool_call" or event["name"] != "search_filing":
            continue
        result = event.get("result")
        if not isinstance(result, dict) or not result.get("receipt_no"):
            continue
        if (result["receipt_no"] != target["receipt_no"]
                or event["arguments"].get("receipt_no") != target["receipt_no"]
                or any(item.get("company") != target["company"] for item in result.get("evidence", []))):
            return {}
    return target


def interruption_notice(target: dict) -> str:
    if target:
        company = target["company"]
        return (f"{company}의 청약 일정을 확인했지만 요청 처리 한도에 도달해 공시 분석을 중단했습니다. "
                f"‘{company}의 기관 경쟁률을 알려줘’처럼 한 항목씩 질문해 주세요.")
    return "요청 처리 한도에 도달해 분석을 중단했습니다. 종목명과 확인할 항목 한 가지를 알려 주세요."


def _lookups(events):
    for event in events:
        if event["event"] != "tool_call" or event["name"] != "search_filing":
            continue
        result = event.get("result")
        if isinstance(result, dict) and result.get("receipt_no") == event["arguments"].get("receipt_no"):
            yield result


def check_response(output: AnalysisAnswer, events, previous, reference, *,
                   citation_checks: dict[str, CitationCheck] | None = None) -> FilingResponse:
    target = selected_target(events, previous)
    if not target and output.analysis is None:
        if citation_checks is not None:
            citation_checks.clear()
        return build_filing_response(FilingValidation(None, {"company": "missing_target"}))
    # 구조화한 항목이 없어도 모델 자유 문장으로 검증을 우회할 수 없어야 한다.
    analysis = output.analysis or FilingAnalysis(
        company=target["company"], receipt_no=target["receipt_no"],
        competition_ratio=None, commitment_ratio=None, offer_price=None,
    )
    checked = validate_filing(analysis, target=target, reference=reference,
                              lookups=_lookups(events), previous=previous, citation_checks=citation_checks)
    if not target:
        return build_filing_response(checked)
    # 잘못된 대상 조회 후에도 원래 공시에서 확인한 항목으로 복구할 수 있다.
    # 복구하지 못했다면 일반적인 근거 부족 안내로 실제 차단 사유를 가리지 않는다.
    if (not checked.excerpts and any(e["event"] == "lookup_blocked" and e.get("stop_reason") == "tool_target"
                                     and e.get("reason") == "target_mismatch" for e in events)):
        return build_filing_response(FilingValidation(None, {"receipt_no": "target_mismatch"}))
    closes_on = target.get("closes_on")
    return build_filing_response(checked, closes_on=date.fromisoformat(closes_on) if closes_on else None)
