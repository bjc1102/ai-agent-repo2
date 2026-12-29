"""요청마다 도구 인자와 독립적으로 확인한 대상을 대조한다."""

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from runtime.output_policy import ValidationResult


@dataclass(frozen=True)
class TargetRule:
    field: str
    resolve: Callable[[], str | None]

    def check(self, arguments: Mapping) -> ValidationResult:
        confirmed = self.resolve()
        if not confirmed:
            return ValidationResult(self.field, "unverified", "missing_target")
        if arguments.get(self.field) != confirmed:
            return ValidationResult(self.field, "mismatch", "target_mismatch")
        return ValidationResult(self.field, "verified")


_rules = ContextVar("tool_target_rules", default=None)


@contextmanager
def target_scope(rules: Mapping[str, TargetRule]):
    """동시 실행 중인 다른 사용자와 다음 요청에 규칙이나 대상이 섞이지 않도록 격리한다."""
    token = _rules.set(dict(rules))
    try:
        yield
    finally:
        _rules.reset(token)


def check_tool_target(tool_name: str, arguments: Mapping) -> ValidationResult | None:
    rule = (_rules.get() or {}).get(tool_name)
    return rule.check(arguments) if rule else None
