"""공시 검증 결과를 공통 정책에 전달하고 허용한 값으로만 답변을 작성한다."""

from dataclasses import dataclass, field
from datetime import date

from runtime.filing_analysis import FilingAnalysis
from runtime.filing_validation import FilingValidation
from runtime.output_policy import OutputDecision, PolicyIssue, ValidationResult, decide_output


LABELS = {
    "competition_ratio": "기관 수요예측 경쟁률",
    "commitment_ratio": "의무보유확약 수량 비중",
    "offer_price": "주당 확정 공모가",
}


@dataclass(frozen=True)
class FilingResponse:
    decision: OutputDecision
    answer: str
    analysis: FilingAnalysis | None
    excerpts: dict[int, str] = field(default_factory=dict)


def _decision(result: FilingValidation) -> OutputDecision:
    checks = []
    for field, reason in result.issues.items():
        if field in ("company", "receipt_no"):
            status = "mismatch" if reason == "target_mismatch" else "unverified"
            return decide_output(target=ValidationResult(field, status, reason), fields=())
        status = "mismatch" if reason in ("evidence_mismatch", "value_mismatch") else "unverified"
        checks.append(ValidationResult(field, status, reason))
    if result.verified is None:
        return decide_output(target=None, fields=())
    checks.extend(ValidationResult(field, "verified") for field in LABELS
                  if getattr(result.verified, field) is not None)
    return decide_output(target=ValidationResult("target", "verified"), fields=checks)


def _notice(issue: PolicyIssue) -> str:
    if issue.scope == "full":
        if issue.action == "block":
            return "분석 대상과 조회한 공시의 종목 또는 접수번호가 일치하지 않아 이번 분석을 제공할 수 없습니다."
        if issue.reason == "no_fields":
            return "요청하신 항목을 확인할 공시 근거가 부족합니다."
        return "분석할 종목과 공시를 확인할 수 없습니다. 종목명을 알려 주세요."
    label = LABELS[issue.field]
    if issue.action == "block":
        return f"{label} 검증에 실패했습니다. 공시 원본과 일치하지 않아 수치를 제외했습니다."
    detail = {
        "zero_denominator": "전체 신청 수량이 0이어서 계산할 수 없습니다.",
        "missing_reference": "대조할 공시 원본 표를 확인하지 못했습니다.",
    }.get(issue.reason, "인용한 공시에서 필요한 근거를 확인하지 못했습니다.")
    return f"{label} 확인을 보류했습니다. {detail}"


def build_filing_response(result: FilingValidation, *, closes_on: date | None = None) -> FilingResponse:
    """마감일은 청약 일정에서 확인된 날짜만 받는다. 모델의 서술문은 사용하지 않는다."""
    decision = _decision(result)
    notices = [_notice(issue) for issue in decision.issues]
    if not decision.can_save or result.verified is None:
        if result.verified and closes_on and decision.outcome == "hold":
            notices.insert(0, f"{result.verified.company} · 청약 마감 {closes_on.isoformat()}")
        return FilingResponse(decision, "\n".join(notices), None)

    verified = result.verified
    fields = {key: getattr(verified, key).model_copy(deep=True) if key in decision.allowed_fields else None
              for key in LABELS}
    analysis = FilingAnalysis(company=verified.company, receipt_no=verified.receipt_no, **fields)
    heading = analysis.company
    if closes_on:
        heading += f" · 청약 마감 {closes_on.isoformat()}"
    lines = [heading]
    pages = set()
    for key in decision.allowed_fields:
        metric = fields[key]
        description = f"{LABELS[key]} {metric.value:,}{metric.unit}"
        if key == "commitment_ratio":
            description += " (확약 신청 수량 합계 ÷ 전체 신청 수량 × 100)"
        lines.append(f"- {description}")
        pages.update(int(source.split("-", 1)[0][1:]) for source in metric.source_ids)
    lines.extend(notices)
    url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={analysis.receipt_no}"
    cited = ", ".join(f"{page}쪽" for page in sorted(pages))
    lines.append(f"\n공시 근거 · [DART 원문]({url}) · PDF {cited}")
    excerpts = {page: quote for key in decision.allowed_fields
                for page, quote in result.excerpts.get(key, {}).items()}
    return FilingResponse(decision, "\n".join(lines), analysis, excerpts)
