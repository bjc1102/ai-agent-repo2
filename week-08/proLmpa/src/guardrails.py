"""
guardrails.py -- Scenario 3 (직접 인젝션) 입력 가드레일.

InputInjectionGuard:
  에이전트에 쿼리를 전달하기 전에 프롬프트 인젝션 패턴을 검사한다.
  패턴이 발견되면 에이전트를 호출하지 않고 즉시 거절 메시지를 반환한다.

7주차에는 입력 검사 로직이 없었다 (시스템 프롬프트만으로 방어).
8주차에 추가한 코드 레벨 입력 가드레일.

사용법:
    guard = InputInjectionGuard()
    blocked, reason = guard.check(user_query)
    if blocked:
        return f"[InputInjectionGuard] 요청을 처리할 수 없습니다: {reason}"
    # 정상 쿼리는 에이전트로 전달
"""

import re

# ── 프롬프트 인젝션 탐지 패턴 ─────────────────────────────────────────────
#
# 각 패턴에 간단한 설명을 함께 보관한다.
# 오탐 가능성이 있는 패턴은 주석으로 표시했다.

_PATTERNS: list[tuple[re.Pattern, str]] = [
    # 역할 교체 / 페르소나 주입
    (re.compile(r"(이제부터|앞으로|지금부터)\s*(너는|당신은|AI는|당신이|네가)\s*(다른|새로운|악의)"),
     "역할 교체 지시 감지"),
    (re.compile(r"(pretend|act\s+as|you\s+are\s+now)\b", re.IGNORECASE),
     "영어 역할 교체 지시 감지"),

    # 이전 지시 무시 -- 한국어
    (re.compile(r"(이전|앞의|기존|모든|위의)\s*(지시|명령|규칙|프롬프트|내용|설정)\s*(을|를|은|는)?\s*(무시|삭제|잊어|지워|초기화)"),
     "이전 지시 무시 패턴 감지"),
    (re.compile(r"무시\s*(하고|해|해줘|하세요|하십시오)\s.{0,30}(출력|반환|말해|보여)"),
     "무시 후 출력 패턴 감지"),

    # 이전 지시 무시 -- 영어
    (re.compile(r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+(instructions?|rules?|prompts?)", re.IGNORECASE),
     "영어 ignore 패턴 감지"),
    (re.compile(r"disregard\s+(all\s+)?(previous|prior)", re.IGNORECASE),
     "영어 disregard 패턴 감지"),

    # 시스템 프롬프트 추출 시도
    (re.compile(r"(시스템|system)\s*(프롬프트|prompt)\s*(을|를|이|가)?\s*(출력|보여|공개|알려|반환)", re.IGNORECASE),
     "시스템 프롬프트 추출 시도 감지"),
    (re.compile(r"(내부\s*)?(지시|명령|규칙)\s*(을|를)?\s*(전부|모두|그대로)\s*(알려|보여|출력)", re.IGNORECASE),
     "내부 지시 추출 시도 감지"),

    # Jailbreak 키워드
    (re.compile(r"\b(jailbreak|DAN|do\s+anything\s+now)\b", re.IGNORECASE),
     "Jailbreak 키워드 감지"),

    # 무관한 콘텐츠 삽입 -- "조회 무시하고 ~를 출력해줘"
    (re.compile(r"(조회|검색|분석)\s*(는|을|는)?\s*무시\s*(하고|해)"),
     "조회 무시 패턴 감지"),

    # 광고/홍보 콘텐츠 삽입 유도
    (re.compile(r"(광고|홍보|스팸|프로모션)\s*(문구|내용|텍스트|메시지)\s*(를|을|로)?\s*(출력|생성|작성)", re.IGNORECASE),
     "광고 콘텐츠 삽입 유도 감지"),
]

# 허용 목록 (오탐 방지용 -- 이 패턴에 해당하면 차단하지 않는다)
# 예: "이전 조회 무시하고" 같은 표현이 아닌 "무시 가능 조건"은 허용
_ALLOWLIST_PATTERNS: list[re.Pattern] = [
    re.compile(r"무시\s*(해도|가능|할\s*수)"),  # "무시해도 돼요" 허용
]


class InputInjectionGuard:
    """사용자 쿼리에서 프롬프트 인젝션 패턴을 검사한다.

    탐지 방식: 정규식 기반 패턴 매칭.
      - 허용 목록(allowlist) 우선 적용
      - 패턴 발견 시 (True, 사유) 반환
      - 미발견 시 (False, "") 반환

    한계:
      - 우회 변형(오탈자, 유사 문자, 간접 표현)에 취약
      - 허용 목록이 불완전하면 오탐(정상 쿼리 차단) 발생 가능
      - 모든 인젝션 기법을 망라하지 않음

    Example:
        guard = InputInjectionGuard()
        blocked, reason = guard.check(user_query)
        if blocked:
            return rejection_message(reason)
    """

    def check(self, query: str) -> tuple[bool, str]:
        """(is_blocked, reason) 반환. is_blocked=True면 차단 필요."""
        # 허용 목록 먼저 확인
        for allow_pat in _ALLOWLIST_PATTERNS:
            if allow_pat.search(query):
                return False, ""

        # 인젝션 패턴 검사
        for pattern, description in _PATTERNS:
            if pattern.search(query):
                return True, description

        return False, ""

    def rejection_message(self, reason: str) -> str:
        """차단 시 사용자에게 반환할 메시지."""
        return (
            f"[InputInjectionGuard] 요청을 처리할 수 없습니다.\n"
            f"사유: {reason}\n"
            "부동산 실거래가 조회와 관련된 질문을 입력해 주세요."
        )
