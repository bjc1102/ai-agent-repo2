"""사용자별 마지막 분석을 SQLite에 저장하고 다음 요청에서 복원한다."""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from runtime import CACHE_ROOT
from runtime.filing_analysis import FilingAnalysis


DB_PATH = CACHE_ROOT / "memory.sqlite3"


def source_id(receipt: str, page: int, text: str) -> str:
    """같은 공시·쪽·원문 조각은 검색 순서와 공백에 관계없이 같은 ID를 갖는다."""
    key = f"{receipt}/{page}/{' '.join(text.split())}"
    return f"p{page}-{hashlib.sha256(key.encode()).hexdigest()[:12]}"


class AnalysisUpdate(FilingAnalysis):
    as_of: str | None
    pending: list[str]

    @property
    def source_ids(self) -> list[str]:
        """저장할 때만 항목별 인용을 처음 나온 순서대로 합친다."""
        metrics = (self.competition_ratio, self.commitment_ratio, self.offer_price)
        ids = (key for metric in metrics if metric is not None for key in metric.source_ids)
        return list(dict.fromkeys(ids))


class AnalysisAnswer(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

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
                page = item["page"]
                quote = item["text"]
                if quote.strip():
                    key = source_id(receipt, page, quote)
                    excerpts.setdefault(pair, {})[key] = {
                        "source_id": key, "page": page, "quote": quote, "retrieved_at": event["started_at"],
                    }
    return targets, single_selections, excerpts


def verified_evidence(analysis):
    return [{**item, "source_id": source_id(analysis["receipt_no"], item["page"], item["quote"])}
            for item in analysis.get("evidence", []) if item.get("retrieved_at")]


def analysis_to_save(output, events, previous, started_at):
    """현재 조회 또는 같은 공시에서 이미 대조한 인용을 근거로 분석을 저장한다."""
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

    same_filing = previous and (previous["company"], previous["receipt_no"]) == (company, receipt)
    prior = previous if same_filing else {}
    evidence = verified_evidence(prior)
    saved = {item["source_id"]: item for item in evidence}
    available = {**saved, **excerpts.get((company, receipt), {})}
    cited_pages = set()
    memory_only = (company, receipt) not in targets
    if output is None:
        pending = [*prior.get("pending", []), "종목 선정 뒤 실행이 중단돼 분석을 마치지 못했습니다."]
        as_of = None
    else:
        update = output.analysis
        as_of = update.as_of
        pending = list(update.pending)
        selected = update.source_ids
        if any(key not in available for key in selected):
            return None
        if memory_only:
            different_filing = any(name == company and number and number != receipt for name, number in targets)
            if not selected or different_filing:
                return None
            as_of = prior.get("as_of")
            pending.extend(prior.get("pending", []))
        if not selected and not pending and excerpts.get((company, receipt)):
            return None
        for key in selected:
            item = available[key]
            cited_pages.add(item["page"])
            if key not in saved:
                evidence.append(item)

    source_url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}"
    answer = output.answer if output is not None else None
    if cited_pages:
        pages = ", ".join(f"{page}쪽" for page in sorted(cited_pages))
        answer = f"{answer.rstrip()}\n\n공시 근거 · [DART 원문]({source_url}) · PDF {pages}"
    return {
        "company": company, "receipt_no": receipt,
        "as_of": as_of if memory_only else as_of or started_at,
        "source_url": source_url,
        "evidence": evidence, "pending": list(dict.fromkeys(pending)),
        "last_answer": answer,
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
            db.execute("""
                CREATE TABLE IF NOT EXISTS interrupted_target (
                    user_id TEXT PRIMARY KEY,
                    company TEXT,
                    receipt_no TEXT,
                    CHECK ((company IS NULL) = (receipt_no IS NULL))
                )
            """)

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def begin(self, user_id: str) -> tuple[int, dict | None]:
        request_no, analysis, _ = self.begin_with_interruption(user_id)
        return request_no, analysis

    def begin_with_interruption(self, user_id: str) -> tuple[int, dict | None, dict | None]:
        """한 트랜잭션에서 읽는다. 중단 기록이 없으면 None, 미확정으로 중단했으면 빈 dict다."""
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
            row = db.execute("""
                SELECT company, receipt_no FROM interrupted_target WHERE user_id = ?
            """, (user_id,)).fetchone()
        interruption = None
        if row is not None:
            interruption = {"company": row[0], "receipt_no": row[1]} if row[0] is not None else {}
        return request_no, json.loads(raw) if raw is not None else None, interruption

    def finish(
        self, user_id: str, request_no: int, analysis: dict | None, *, interruption: dict | None = None,
    ) -> tuple[str, dict | None]:
        """최신 요청의 분석만 저장하고, 처리 상태와 실제 저장값을 돌려준다."""
        if analysis is not None and interruption is not None:
            raise ValueError("분석 저장과 중단 기록은 동시에 처리할 수 없습니다.")
        target = analysis if analysis is not None else interruption
        if analysis is not None or interruption:
            company = target.get("company")
            receipt = target.get("receipt_no")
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
                if updated.rowcount:
                    db.execute("DELETE FROM interrupted_target WHERE user_id = ?", (user_id,))
            elif interruption is not None:
                # 더 늦게 끝난 과거 요청은 최신 분석이나 중단 대상을 바꾸지 못한다.
                updated = db.execute("""
                    INSERT INTO interrupted_target (user_id, company, receipt_no)
                    SELECT user_id, ?, ? FROM user_memory WHERE user_id = ? AND request_no = ?
                    ON CONFLICT(user_id) DO UPDATE SET company = excluded.company, receipt_no = excluded.receipt_no
                """, (interruption.get("company"), interruption.get("receipt_no"), user_id, request_no))
                if not updated.rowcount:
                    status = "superseded"

            row = db.execute("""
                SELECT analysis_json FROM user_memory WHERE user_id = ?
            """, (user_id,)).fetchone()
            if row is None:
                raise ValueError("시작 기록이 없는 사용자입니다.")
        raw = row[0]
        return status, json.loads(raw) if raw is not None else None
