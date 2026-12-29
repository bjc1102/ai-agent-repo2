"""도메인 검증기의 판정으로 답변과 저장에 허용할 항목을 결정한다."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """검증 코드가 정한 필드명과 사유 코드만 받는다. 실제 값이나 모델 원문은 받지 않는다."""

    field: str
    status: Literal["verified", "mismatch", "unverified"]
    reason: str | None = None

    def __post_init__(self):
        if not isinstance(self.field, str) or not self.field.isidentifier():
            raise ValueError("검증 항목에는 필드 식별자가 필요합니다.")
        if self.status not in ("verified", "mismatch", "unverified"):
            raise ValueError("알 수 없는 검증 상태입니다.")
        if self.status == "verified":
            if self.reason is not None:
                raise ValueError("검증을 통과한 항목에 실패 사유를 지정할 수 없습니다.")
        elif not isinstance(self.reason, str) or not self.reason.isidentifier():
            raise ValueError("불일치 또는 미확인 항목에는 사유 코드가 필요합니다.")


@dataclass(frozen=True, slots=True)
class PolicyIssue:
    scope: Literal["full", "partial"]
    field: str
    reason: str
    action: Literal["block", "hold"]


@dataclass(frozen=True, slots=True)
class OutputDecision:
    allowed_fields: tuple[str, ...]
    issues: tuple[PolicyIssue, ...]

    @property
    def can_save(self) -> bool:
        """허용된 항목과 그 근거만 새로 저장할 수 있다."""
        return bool(self.allowed_fields)

    @property
    def outcome(self) -> Literal["verified", "partial_block", "full_block", "hold"]:
        """차단 범위는 대상 전체와 개별 항목을 구분한다. 보류가 섞이면 사유별 판정을 유지한다."""
        for issue in self.issues:
            if issue.action == "block":
                return "full_block" if issue.scope == "full" else "partial_block"
        return "hold" if self.issues else "verified"


def _issue(result: ValidationResult, scope: Literal["full", "partial"]) -> PolicyIssue:
    if result.reason is None:
        raise ValueError("검증을 통과한 항목에는 차단 또는 보류 사유가 없습니다.")
    action = "block" if result.status == "mismatch" else "hold"
    return PolicyIssue(scope, result.field, result.reason, action)


def decide_output(*, target: ValidationResult | None, fields: Iterable[ValidationResult]) -> OutputDecision:
    """대상이 확인된 경우에만 항목을 심사한다. 호출자는 허용 목록으로 검증된 값과 근거를 고른다."""
    if target is None:
        target = ValidationResult("target", "unverified", "missing_target")
    if target.status != "verified":
        return OutputDecision((), (_issue(target, "full"),))

    # 같은 항목에 대한 여러 검사가 모두 통과해야 한다. 개별 실패 사유는 그대로 남긴다.
    results = tuple(dict.fromkeys(fields))
    if not results:
        return OutputDecision((), (PolicyIssue("full", "fields", "no_fields", "hold"),))

    issues = tuple(_issue(result, "partial") for result in results if result.status != "verified")
    excluded = {issue.field for issue in issues}
    allowed = tuple(result.field for result in results if result.status == "verified" and result.field not in excluded)
    return OutputDecision(allowed, issues)
