"""사용자별 마지막 분석을 SQLite에 저장하고 다음 요청에서 복원한다."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from pydantic import BaseModel

from runtime import CACHE_ROOT


DB_PATH = CACHE_ROOT / "memory.sqlite3"


class Citation(BaseModel):
    page: int
    quote: str


class AnalysisUpdate(BaseModel):
    company: str
    receipt_no: str
    as_of: str | None
    evidence: list[Citation]
    pending: list[str]


class AnalysisAnswer(BaseModel):
    answer: str
    analysis: AnalysisUpdate | None


def _observed_filings(events):
    targets = set()
    single_selections = set()
    excerpts = {}
    for event in events:
        result = event.get("result")
        if event["event"] != "tool_call" or not isinstance(result, dict):
            continue
        if event["name"] == "find_subscription_candidates":
            rows = result["candidates"]
            for row in rows:
                pair = (row["company"], row.get("receipt_no"))
                targets.add(pair)
                if pair[1] and len(rows) == 1 and event["arguments"].get("first_closing_only"):
                    single_selections.add(pair)
        elif event["name"] == "search_filing":
            receipt = result.get("receipt_no")
            if not receipt or receipt != event["arguments"].get("receipt_no"):
                continue
            for item in result.get("evidence", []):
                pair = (item["company"], receipt)
                targets.add(pair)
                key = (*pair, item["page"])
                excerpts.setdefault(key, []).append((item["text"], event["started_at"]))
    return targets, single_selections, excerpts


def analysis_to_save(output, events, previous, started_at):
    """선택한 종목을 실제 조회 결과와 대조하고 확인한 인용만 근거로 보관한다."""
    if output is not None and output.analysis is None:
        return None
    targets, single_selections, excerpts = _observed_filings(events)
    if output is None:
        # 실행이 중단되면 일정 도구가 유일하게 확정한 대상만 이어갈 수 있다.
        if len(single_selections) != 1 or targets != single_selections:
            return None
        company, receipt = next(iter(single_selections))
    else:
        company, receipt = output.analysis.company, output.analysis.receipt_no
        if (company, receipt) not in targets:
            return None

    same_filing = previous and (previous["company"], previous["receipt_no"]) == (company, receipt)
    prior = previous if same_filing else {}
    evidence = list(prior.get("evidence", []))
    if output is None:
        pending = [*prior.get("pending", []), "종목 선정 뒤 실행이 중단돼 분석을 마치지 못했습니다."]
        as_of = None
    else:
        update = output.analysis
        as_of = update.as_of
        pending = list(update.pending)
        for citation in update.evidence:
            quote = " ".join(citation.quote.split())
            page = citation.page
            if any(e["page"] == page and " ".join(e["quote"].split()) == quote for e in evidence):
                continue
            chunks = excerpts.get((company, receipt, page), [])
            retrieved_at = next(
                (ts for text, ts in chunks if quote and quote in " ".join(text.split())), None
            )
            if retrieved_at is None:
                pending.append(f"PDF {page}쪽의 인용문을 조회한 원문에서 확인하지 못했습니다.")
            else:
                evidence.append({"page": page, "quote": citation.quote.strip(), "retrieved_at": retrieved_at})

    return {
        "company": company, "receipt_no": receipt,
        "as_of": as_of or started_at,
        "source_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}",
        "evidence": evidence, "pending": list(dict.fromkeys(pending)),
        "last_answer": output.answer if output is not None else None,
    }


class MemoryStore:
    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS user_memory (
                    user_id       TEXT PRIMARY KEY,
                    request_no    INTEGER NOT NULL,
                    analysis_json TEXT
                )
            """)

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def begin(self, user_id: str) -> tuple[int, dict | None]:
        """한 트랜잭션에서 요청 번호를 발급하고 이전 분석을 읽는다."""
        if not user_id.strip():
            raise ValueError("사용자 ID가 비어 있습니다.")

        with closing(self._connect()) as db, db:
            db.execute("""
                INSERT INTO user_memory (user_id, request_no)
                VALUES (?, 1)
                ON CONFLICT(user_id) DO UPDATE SET request_no = request_no + 1
            """, (user_id,))
            request_no, raw = db.execute("""
                SELECT request_no, analysis_json FROM user_memory WHERE user_id = ?
            """, (user_id,)).fetchone()
        return request_no, json.loads(raw) if raw is not None else None

    def finish(
        self, user_id: str, request_no: int, analysis: dict | None,
    ) -> tuple[str, dict | None]:
        """최신 요청의 분석만 저장하고, 처리 상태와 실제 저장값을 돌려준다."""
        if analysis is not None:
            company = analysis.get("company")
            receipt = analysis.get("receipt_no")
            if not isinstance(company, str) or not company.strip():
                raise ValueError("저장할 분석에 종목명이 필요합니다.")
            if not (isinstance(receipt, str) and len(receipt) == 14
                    and receipt.isascii() and receipt.isdigit()):
                raise ValueError("저장할 분석에 14자리 공시 접수번호가 필요합니다.")

        with closing(self._connect()) as db, db:
            status = "unchanged"
            if analysis is not None:
                updated = db.execute("""
                    UPDATE user_memory SET analysis_json = ?
                    WHERE user_id = ? AND request_no = ?
                """, (json.dumps(analysis, ensure_ascii=False, allow_nan=False),
                      user_id, request_no))
                status = "saved" if updated.rowcount else "superseded"

            row = db.execute("""
                SELECT analysis_json FROM user_memory WHERE user_id = ?
            """, (user_id,)).fetchone()
            if row is None:
                raise ValueError("시작 기록이 없는 사용자입니다.")
        raw = row[0]
        return status, json.loads(raw) if raw is not None else None
