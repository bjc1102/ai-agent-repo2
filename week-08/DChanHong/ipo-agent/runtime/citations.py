"""항목별 인용을 검증한 출처 목록과 대조한다. 원문과 모델 수치는 보관하지 않는다."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal


SupportStatus = Literal["verified", "unverified", "mismatch"]
SupportCheck = Callable[[int, str], SupportStatus]


@dataclass
class CitationCheck:
    """제출 순서와 중복은 그대로 남긴다. 쪽수는 확인된 출처에서만 읽는다."""

    source_ids: list[str]
    required_pages: list[int] | None = None
    matched_pages: list[int] = field(default_factory=list)
    missing_pages: list[int] = field(default_factory=list)
    unavailable_pages: list[int] = field(default_factory=list)
    extra_pages: list[int] = field(default_factory=list)
    supporting_pages: list[int] = field(default_factory=list)
    conflicting_pages: list[int] = field(default_factory=list)
    ambiguous_pages: list[int] = field(default_factory=list)
    unknown_ids: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def resolve(self, sources: dict[str, tuple[int, str]], required: set[int], *,
                check_support: SupportCheck | None = None) -> dict[int, str] | None:
        """필수 근거를 모두 인용한 경우에만 추가 조각을 개별 검증한다. 기본은 추가 인용 보류다."""
        unique = dict.fromkeys(self.source_ids)
        self.unknown_ids = [key for key in unique if key not in sources]
        known = [sources[key] for key in unique if key in sources]
        counts = Counter(page for page, _ in known)
        self.required_pages = sorted(required)
        self.matched_pages = sorted(counts)
        self.missing_pages = sorted(required - counts.keys())
        # 인용에서 빠진 쪽 중 조회 결과와 재검증한 기억 어디에도 없는 쪽을 구분한다.
        self.unavailable_pages = sorted(set(self.missing_pages) - {page for page, _ in sources.values()})
        # 같은 ID의 반복은 허용하지만 한 쪽의 서로 다른 조각은 구분할 수 없다.
        self.ambiguous_pages = sorted(page for page, count in counts.items() if count > 1)
        self.supporting_pages = []
        self.conflicting_pages = []
        self.extra_pages = []
        pages = dict(known)
        for page in sorted(counts.keys() - required):
            status = "unverified"
            if check_support and not (self.unknown_ids or self.missing_pages or self.ambiguous_pages):
                status = check_support(page, pages[page])
            if status == "verified":
                self.supporting_pages.append(page)
            elif status == "mismatch":
                self.conflicting_pages.append(page)
            else:
                self.extra_pages.append(page)
        self.problems = [code for code, items in (
            ("unknown_source_id", self.unknown_ids), ("missing_page", self.missing_pages),
            ("unavailable_page", self.unavailable_pages),
            ("extra_page", self.extra_pages), ("ambiguous_page", self.ambiguous_pages),
            ("support_mismatch", self.conflicting_pages),
        ) if items]
        if self.problems:
            return None
        return {page: text for page, text in pages.items() if page in required}
