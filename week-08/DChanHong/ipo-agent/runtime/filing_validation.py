"""공시 분석의 대상, 인용된 표의 칸, 모델 수치를 독립된 원본 표와 대조한다."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, ValidationError

from runtime.citations import CitationCheck, SupportCheck, SupportStatus
from runtime.filing_analysis import FilingAnalysis
from runtime.memory import source_id


Reason = Literal[
    "missing_target", "target_mismatch", "missing_reference", "zero_denominator",
    "insufficient_evidence", "evidence_mismatch", "value_mismatch",
]


@dataclass
class FilingValidation:
    """대상이 불확실하면 verified는 None이다. 나머지는 제시한 항목별로 사유를 남긴다."""

    verified: FilingAnalysis | None
    issues: dict[str, Reason]
    excerpts: dict[str, dict[int, str]] = field(default_factory=dict)


# 원본의 한 표가 없더라도 다른 항목을 검증할 수 있도록 표별로 읽는다.
class _Table(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, hide_input_in_errors=True)


class _Participation(_Table):
    page: PositiveInt
    heading: str = Field(pattern=r"\S")
    column: Literal["합계"]
    competition_ratio: float = Field(ge=0)


class _ParticipationTotal(_Participation):
    shares: PositiveInt


class _Quantity(_Table):
    row: str = Field(pattern=r"\S")
    shares: NonNegativeInt


class _Commitment(_Table):
    heading_page: PositiveInt
    heading: str = Field(pattern=r"\S")
    rows_page: PositiveInt
    column: Literal["합계"]
    committed: list[_Quantity] = Field(min_length=1)
    uncommitted: _Quantity
    total: _Quantity


class _Price(_Table):
    page: PositiveInt
    row: Literal["주당 확정공모가액"]
    unit: Literal["원/주"]
    value: PositiveInt


def _index_sources(
    analysis: FilingAnalysis, lookups: Iterable[dict], previous: dict | None,
) -> dict[str, tuple[int, str]]:
    """이번 조회와 같은 대상의 이전 인용만 사용하고 실제 본문으로 ID를 재확인한다."""
    sources = {}

    def add(item, text, *, legacy=False):
        if (item.get("company", analysis.company) != analysis.company
                or item.get("receipt_no", analysis.receipt_no) != analysis.receipt_no):
            return
        page = item.get("page")
        if type(page) is not int or page < 1 or not isinstance(text, str) or not text.strip():
            return
        key = source_id(analysis.receipt_no, page, text)
        if item.get("source_id") == key or (legacy and "source_id" not in item):
            sources[key] = (page, text)

    if (previous and previous.get("company") == analysis.company
            and previous.get("receipt_no") == analysis.receipt_no):
        for item in previous.get("evidence") or []:
            if isinstance(item, dict) and item.get("retrieved_at"):
                add(item, item.get("quote"), legacy=True)
    for result in lookups:
        if (not isinstance(result, dict) or result.get("receipt_no") != analysis.receipt_no
                or result.get("company", analysis.company) != analysis.company):
            continue
        for item in result.get("evidence") or []:
            if isinstance(item, dict) and item.get("company") == analysis.company:
                add(item, item.get("text"))
    return sources


class _MissingEvidence(Exception):
    """인용된 조각에서 검증할 표나 칸을 유일하게 특정할 수 없다."""


def _lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def _cited_pages(citation: CitationCheck | None, sources: dict, required: set[int], *,
                 check_support: SupportCheck | None = None) -> dict[int, list[str]]:
    # 기존 기억은 항목별 ID 목록이 없으므로 원본 표의 쪽수로 후보를 제한한 뒤 다시 검증한다.
    if citation is None:
        citation = CitationCheck([key for key, (page, _) in sources.items() if page in required])
    pages = citation.resolve(sources, required, check_support=check_support)
    if pages is None:
        raise _MissingEvidence
    return {page: _lines(text) for page, text in pages.items()}


def _row_index(lines: list[str], label: str) -> int:
    matches = [i for i, line in enumerate(lines) if line == label or line.startswith(label + " ")]
    if len(matches) != 1:
        raise _MissingEvidence
    return matches[0]


def _number(cell: str) -> Decimal:
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", cell):
        raise _MissingEvidence
    return Decimal(cell.replace(",", ""))


@dataclass
class _CheckedTable:
    values: set[Decimal]
    excerpts: dict[int, str]


def _participation_cells(lines: list[str], table: _Participation) -> tuple[Decimal, str]:
    """합계 열의 경쟁률과 수량 칸을 찾는다. 이전 경쟁률 발췌에서 수량은 생략될 수 있다."""
    row = _row_index(lines, "경쟁률")
    headings = [line.replace(" ", "") for line in lines[:row]]
    if (lines[0] != table.heading or "(단위:건,주)" not in headings
            or not any(h.startswith("구분") and h.endswith(table.column) for h in headings)):
        raise _MissingEvidence
    # PDF에서 경쟁률 행 이름과 숫자가 두 줄로 나뉘기도 한다.
    rates = lines[row].split()[1:] or (lines[row + 1].split() if row + 1 < len(lines) else [])
    quantities = lines[_row_index(lines[:row], "수량")].split()[1:]
    if not rates or len(rates) != len(quantities):
        raise _MissingEvidence
    return _number(rates[-1]), quantities[-1]


def _competition(citation, sources: dict, reference: dict) -> _CheckedTable | Reason:
    table = _Participation.model_validate(reference.get("participation"))
    lines = _cited_pages(citation, sources, {table.page})[table.page]
    rate, _ = _participation_cells(lines, table)
    if rate != Decimal(str(table.competition_ratio)):
        return "evidence_mismatch"
    # 저장용 발췌는 검증한 합계 열만 남긴다. …는 생략한 칸이다.
    quote = f"{table.heading}\n(단위: 건, 주)\n구분 합계\n수량 …\n경쟁률 {table.competition_ratio}"
    return _CheckedTable({rate}, {table.page: quote})


def _commitment(citation, sources: dict, reference: dict) -> _CheckedTable | Reason:
    table = _Commitment.model_validate(reference.get("commitment"))
    committed = sum(row.shares for row in table.committed)
    rows = [*table.committed, table.uncommitted, table.total]
    if table.total.row != "계" or table.uncommitted.row != "미확약":
        return "missing_reference"
    if table.total.shares == 0:
        return "zero_denominator"
    if (committed + table.uncommitted.shares != table.total.shares
            or not all(row.row.endswith(" 확약") for row in table.committed)
            or len({row.row for row in rows}) != len(rows)):
        return "missing_reference"

    def check_total(page: int, text: str) -> SupportStatus:
        # 인용한 참여내역 표의 합계 수량이 양쪽 원본 표에서 같은 분모로 확인돼야 한다.
        try:
            participation = _ParticipationTotal.model_validate(reference.get("participation"))
            if page != participation.page:
                return "unverified"
            rate, quantity = _participation_cells(_lines(text), participation)
            shares = _number(quantity)
        except (ValidationError, _MissingEvidence):
            return "unverified"
        if (rate != Decimal(str(participation.competition_ratio))
                or shares != participation.shares or shares != table.total.shares):
            return "mismatch"
        return "verified"

    pages = _cited_pages(citation, sources, {table.heading_page, table.rows_page}, check_support=check_total)
    header, lines = pages[table.heading_page], pages[table.rows_page]
    # 합계 아래의 마지막 세 칸은 건수·수량·신청가격 순서다. 앞쪽 국내기관 표와 구분한다.
    start = _row_index(lines, table.column)
    for section in (header, lines[:start]):
        if "(단위:건,주,원)" not in [line.replace(" ", "") for line in section]:
            raise _MissingEvidence
    if (header[0] != table.heading or lines[start] != table.column
            or start + 2 >= len(lines) or not lines[start + 1].startswith("구분 ")):
        raise _MissingEvidence
    columns = lines[start + 2].split()
    if not columns or columns != ["건수", "수량", "신청가격"] * (len(columns) // 3):
        raise _MissingEvidence
    body = lines[start + 3:]
    for row in rows:
        line = body[_row_index(body, row.row)]
        cells = line[len(row.row):].split()
        if len(cells) != len(columns):
            raise _MissingEvidence
        if _number(cells[-2]) != row.shares:
            return "evidence_mismatch"

    ratio = Decimal(committed) * 100 / table.total.shares
    rounded = {ratio.quantize(precision, rounding=ROUND_HALF_UP)
               for precision in (Decimal("0.1"), Decimal("0.01"))}
    quantities = "\n".join(f"{row.row} … {row.shares:,} …" for row in rows)
    return _CheckedTable(rounded, {
        table.heading_page: f"{table.heading}\n(단위: 건, 주, 원)",
        table.rows_page: f"(단위: 건, 주, 원)\n합계\n구분 합계\n건수 수량 신청가격\n{quantities}",
    })


def _price(citation, sources: dict, reference: dict) -> _CheckedTable | Reason:
    table = _Price.model_validate(reference.get("offer_price"))
    lines = _cited_pages(citation, sources, {table.page})[table.page]
    # 검색 조각은 절 제목 다음부터 시작하므로 표 머리글과 고유한 확정가 행으로 식별한다.
    row = _row_index(lines, table.row)
    if lines[0].replace(" ", "") != "구분내용" or not lines[row].endswith("원"):
        raise _MissingEvidence
    if _number(lines[row][len(table.row):-1].strip()) != table.value:
        return "evidence_mismatch"
    return _CheckedTable({Decimal(table.value)}, {table.page: f"구분 내용\n{table.row} {table.value:,}원"})


_TABLES = {"competition_ratio": _competition, "commitment_ratio": _commitment, "offer_price": _price}


def _read_table(check, citation: CitationCheck | None, sources, reference) -> _CheckedTable | Reason:
    try:
        return check(citation, sources, reference)
    except ValidationError:
        return "missing_reference"
    except _MissingEvidence:
        if citation is not None and citation.conflicting_pages:
            return "evidence_mismatch"
        if citation is not None and not citation.problems:
            citation.problems.append("table_structure")
        return "insufficient_evidence"


def recheck_excerpts(previous: dict, reference: dict) -> dict[int, str]:
    """이전 인용의 출처와 표를 다시 대조한다. 원본 표만으로 누락된 쪽을 보충하지 않는다."""
    target = FilingAnalysis(company=reference["company"], receipt_no=reference["receipt_no"],
                            competition_ratio=None, commitment_ratio=None, offer_price=None)
    sources = _index_sources(target, (), previous)
    excerpts = {}
    for check in _TABLES.values():
        table = _read_table(check, None, sources, reference)
        if isinstance(table, _CheckedTable):
            excerpts.update(table.excerpts)
    return excerpts


def validate_filing(
    analysis: FilingAnalysis, *, target: dict | None, reference: dict | None,
    lookups: Iterable[dict] = (), previous: dict | None = None,
    citation_checks: dict[str, CitationCheck] | None = None,
) -> FilingValidation:
    """target은 일정 등으로 확정한 한 종목, lookups는 이번 공시 검색의 반환값들이다.

    검증용 reference는 검색 사본과 분리해 받는다. 답변 작성과 저장은 호출자가 담당한다.
    """
    # 진단은 답변·기억에 담기는 검증 결과와 분리한다. 대상 검사에서 멈추면 쪽수는 미검사로 남는다.
    citations = {name: CitationCheck(list(metric.source_ids)) for name in _TABLES
                 if (metric := getattr(analysis, name)) is not None}
    if citation_checks is not None:
        citation_checks.clear()
        citation_checks.update(citations)
    for field in ("company", "receipt_no"):
        if not target or not target.get(field):
            return FilingValidation(None, {field: "missing_target"})
        if target[field] != getattr(analysis, field):
            return FilingValidation(None, {field: "target_mismatch"})
        if reference and reference.get(field) and target[field] != reference[field]:
            return FilingValidation(None, {field: "target_mismatch"})

    sources = _index_sources(analysis, lookups, previous)
    verified = {}
    issues = {}
    excerpts = {}
    for field, check in _TABLES.items():
        metric = getattr(analysis, field)
        verified[field] = None
        if metric is None:
            continue
        if not reference or not reference.get("company") or not reference.get("receipt_no"):
            issues[field] = "missing_reference"
            continue
        table = _read_table(check, citations[field], sources, reference)
        if isinstance(table, str):
            issues[field] = table
        elif Decimal(str(metric.value)) not in table.values:
            issues[field] = "value_mismatch"
        else:
            verified[field] = metric.model_copy(deep=True)
            # 보조 인용은 진단에만 남기고 답변과 기억에는 이 항목의 필수 근거만 연결한다.
            if citations[field].supporting_pages:
                verified[field].source_ids = [key for key in metric.source_ids if sources[key][0] in table.excerpts]
            excerpts[field] = table.excerpts

    # AnalysisUpdate의 pending이나 검색 본문은 검증 결과로 복사하지 않는다.
    result = FilingAnalysis(company=analysis.company, receipt_no=analysis.receipt_no, **verified)
    return FilingValidation(result, issues, excerpts)
