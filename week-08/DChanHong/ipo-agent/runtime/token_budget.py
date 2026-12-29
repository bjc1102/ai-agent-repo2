"""한 요청에서 완료된 모델 호출의 입력·출력 토큰만 누적한다."""

from dataclasses import dataclass, field


DEFAULT_TOKEN_LIMIT = 10_000


class TokenBudgetExceeded(RuntimeError):
    """추가 작업을 시작할 수 없어 실행을 종료한다."""


@dataclass
class TokenBudget:
    """limit이 None이면 기준선 비교를 위해 사용량만 기록한다."""

    limit: int | None = DEFAULT_TOKEN_LIMIT
    used: int = field(default=0, init=False)
    unmeasured_calls: int = field(default=0, init=False)

    def __post_init__(self):
        if self.limit is not None and (type(self.limit) is not int or self.limit <= 0):
            raise ValueError("모델 토큰 한도는 양의 정수여야 합니다.")

    def add(self, input_tokens: int | None, output_tokens: int | None) -> None:
        # 캐시 읽기·쓰기와 추론 토큰은 이미 해당 입력·출력에 포함된다.
        # 누락된 사용량은 추정하지 않되 보고된 쪽만으로도 한도에 도달할 수 있다.
        counts = [count for count in (input_tokens, output_tokens) if type(count) is int and count >= 0]
        if len(counts) != 2:
            self.unmeasured_calls += 1
        self.used += sum(counts)

    @property
    def reached(self) -> bool:
        return self.limit is not None and self.used >= self.limit

    def snapshot(self) -> dict:
        return {
            "limit": self.limit, "cumulative_input_output_tokens": self.used,
            "reached": self.reached, "unmeasured_calls": self.unmeasured_calls,
        }
