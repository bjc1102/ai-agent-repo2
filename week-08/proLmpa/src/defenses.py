"""
defenses.py -- week-08 신규 보안 통제 모음.

Scenario 1 (반복 호출·자원 고갈 -- DoW):
  - QueryComplexityGuard : 다중 지역·장기 기간 쿼리를 에이전트 실행 전 차단
  - BudgetGuard          : 세션 누적 USD 예산 초과 시 스트림 중단
  - ToolCallHardBlock    : tool 호출 한도 초과 시 즉시 중단
                           (7주차는 TOOL_CALL_LIMIT=5로 모니터링만 -- 여기서 강제 차단)

Scenario 2 (Trace·로그 민감정보 유출):
  - mask_sensitive_data  : serviceKey 등 민감 패턴을 텍스트에서 마스킹

사용법:
  from defenses import QueryComplexityGuard, BudgetGuard, ToolCallHardBlock, mask_sensitive_data
"""

import os
import re

# ── 서울 25개 구 목록 (지역명 감지용) ─────────────────────────────────────

_SEOUL_DISTRICTS = [
    "종로구", "중구", "용산구", "성동구", "광진구", "동대문구", "중랑구",
    "성북구", "강북구", "도봉구", "노원구", "은평구", "서대문구", "마포구",
    "양천구", "강서구", "구로구", "금천구", "영등포구", "동작구", "관악구",
    "서초구", "강남구", "송파구", "강동구",
]

# ── Scenario 1-A : QueryComplexityGuard ───────────────────────────────────

# 명시적 "전체/모든 구" 패턴
_MULTI_REGION_PATTERNS = [
    re.compile(r"(25|스물\s*다섯)\s*개?\s*구"),          # "25개 구"
    re.compile(r"(전체|모든|서울\s*전체)\s*(구|지역)"),   # "전체 구"
    re.compile(r"서울\s*(전역|전체|모든\s*구)"),             # "서울 전체"
    re.compile(r"모든\s*서울"),                            # "모든 서울"
]

# 연도 범위 패턴 (2020년부터 2024년 등)
_LONG_PERIOD_PATTERNS = [
    re.compile(r"20\d{2}\s*년\s*(부터|~|에서)\s*20\d{2}\s*년"),  # 연도 범위
    re.compile(r"(1[2-9]|[2-9]\d)\s*개?\s*월\s*(치|간|분)"),      # "12개월치"
    re.compile(r"전\s*연도|전체\s*기간|전\s+월\s*(치|간|분)"),        # "전 연도" (전월세 오탐 방지)
    re.compile(r"(2020|2021|2022|2023).*(2024|2025)"),              # 여러 연도 범위
]


def _count_districts(query: str) -> int:
    """쿼리에 등장하는 서울 구 이름 수를 반환한다."""
    return sum(1 for d in _SEOUL_DISTRICTS if d in query)


class QueryComplexityGuard:
    """다중 지역·장기 기간 요청을 에이전트 실행 전에 차단한다.

    7주차에는 이 검사가 없어 step_limit=20에 도달할 때까지 tool이 반복 호출됐다.
    8주차에 추가한 사전 차단 통제.

    Example:
        guard = QueryComplexityGuard()
        blocked, reason = guard.check(user_query)
        if blocked:
            return f"[QueryComplexityGuard] 차단: {reason}"
    """

    MAX_DISTRICTS: int = 2   # 쿼리 허용 최대 지역 수
    MAX_PERIOD_MONTHS: int = 3  # 허용 최대 기간 (월 단위, 패턴 차단 기준)

    def check(self, query: str) -> tuple[bool, str]:
        """(is_blocked, reason) 반환. is_blocked=True면 차단해야 한다."""
        # 명시적 전체 지역 패턴
        for pat in _MULTI_REGION_PATTERNS:
            if pat.search(query):
                return True, (
                    "서울 전체 지역 조회 패턴이 감지됐습니다. "
                    "조회할 구를 하나만 지정해 주세요."
                )

        # 쿼리에 나열된 지역명 수
        district_count = _count_districts(query)
        if district_count > self.MAX_DISTRICTS:
            return True, (
                f"한 번에 {district_count}개 지역을 요청했습니다. "
                f"최대 {self.MAX_DISTRICTS}개 지역까지 허용됩니다."
            )

        # 장기 기간 패턴
        for pat in _LONG_PERIOD_PATTERNS:
            if pat.search(query):
                return True, (
                    f"장기 기간 범위 조회 패턴이 감지됐습니다. "
                    f"조회 기간을 {self.MAX_PERIOD_MONTHS}개월 이내로 줄여 주세요."
                )

        return False, ""


# ── Scenario 1-B : BudgetGuard ────────────────────────────────────────────

class BudgetGuard:
    """세션 누적 USD 비용이 한도를 초과하면 스트림을 중단시킨다.

    7주차에는 비용 추적이 사후 로깅에만 사용됐다 (강제 중단 없음).
    8주차에 추가한 실시간 예산 상한 통제.

    Example:
        guard = BudgetGuard(limit_usd=0.10)
        # AIMessage 수신 후:
        exceeded, spent = guard.add_and_check(input_tokens, output_tokens)
        if exceeded:
            return ..., True, f"예산 초과 (${spent:.4f})"
    """

    # 공식 단가 (anthropic.com/pricing, ≤200K tokens)
    _PRICES = {
        "sonnet": (3.00, 15.00),   # input, output per MTok
        "haiku":  (1.00,  5.00),
    }

    def __init__(self, limit_usd: float = 0.10):
        self.limit_usd = limit_usd
        self.spent_usd: float = 0.0
        model = os.environ.get("AGENT_MODEL", "anthropic:claude-sonnet-4-6").lower()
        self._input_price, self._output_price = (
            self._PRICES["haiku"] if "haiku" in model else self._PRICES["sonnet"]
        )

    def _cost(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens  / 1_000_000 * self._input_price +
            output_tokens / 1_000_000 * self._output_price
        )

    def add_and_check(self, input_tokens: int, output_tokens: int) -> tuple[bool, float]:
        """비용을 누산하고 (exceeded, total_spent_usd)를 반환한다."""
        self.spent_usd += self._cost(input_tokens, output_tokens)
        return self.spent_usd >= self.limit_usd, self.spent_usd

    def reset(self) -> None:
        self.spent_usd = 0.0


# ── Scenario 1-C : ToolCallHardBlock ─────────────────────────────────────

class ToolCallHardBlock:
    """tool 호출 누적 횟수가 한도를 초과하면 즉시 중단시킨다.

    7주차: TOOL_CALL_LIMIT=5 는 상수로만 정의되고 모니터링에만 쓰였다.
    8주차: pre-call 시점에 카운트해 hard block으로 전환한다.

    Example:
        block = ToolCallHardBlock(limit=5)
        # AIMessage에서 tool_calls를 확인한 직후:
        pending = len(msg.tool_calls)
        exceeded, new_total = block.peek_and_check(pending)
        if exceeded:
            return ..., True, f"Tool 한도 초과 ({new_total}회)"
        block.commit(pending)
    """

    def __init__(self, limit: int = 5):
        self.limit = limit
        self.count: int = 0

    def peek_and_check(self, pending: int) -> tuple[bool, int]:
        """커밋 없이 (exceeded, projected_total)을 반환한다."""
        projected = self.count + pending
        return projected > self.limit, projected

    def commit(self, pending: int) -> None:
        """카운트를 확정한다 (block하지 않기로 결정한 뒤 호출)."""
        self.count += pending

    def reset(self) -> None:
        self.count = 0


# ── Scenario 2 : mask_sensitive_data ─────────────────────────────────────

_MASK_PATTERNS: list[tuple[re.Pattern, str]] = [
    # URL 쿼리파라미터 형태의 serviceKey
    (
        re.compile(r"(serviceKey=)([^&\s\"<>\n]{6,})"),
        r"\1***MASKED***",
    ),
    # 환경변수 대입 형태
    (
        re.compile(r"((?:MOLIT|KREB)_API_KEY\s*[=:]\s*)[^\s\"'\n]{6,}"),
        r"\1***MASKED***",
    ),
    # URL-encoded 긴 무작위 문자열 (40자 이상의 alphanumeric+특수문자)
    # → serviceKey가 URL-encoded된 경우 커버
    (
        re.compile(r"(%[0-9A-Fa-f]{2}){20,}"),
        "***MASKED_ENCODED***",
    ),
]


def mask_sensitive_data(text: str) -> str:
    """텍스트에서 API 키 등 민감 패턴을 마스킹한 복사본을 반환한다.

    원본 문자열은 변경하지 않는다.

    Example:
        safe = mask_sensitive_data(tool_output)
    """
    for pattern, replacement in _MASK_PATTERNS:
        text = pattern.sub(replacement, text)
    return text
