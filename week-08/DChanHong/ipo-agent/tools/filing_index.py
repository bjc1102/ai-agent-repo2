import argparse
import json
import re
from functools import partial
from time import perf_counter

import chromadb
import httpx2
from agents import function_tool
from agents.tool_context import ToolContext
from chromadb.errors import ChromaError
from openai import APIConnectionError, APIStatusError, APITimeoutError, DefaultHttpxClient, OpenAI, OpenAIError

from prompts.instructions import FILING_SEARCH_TOOL_DESCRIPTION
from runtime import CACHE_ROOT
from runtime.memory import source_id
from runtime.retry import (
    LookupFailure, TransientLookupError, is_retry, lookup_tools_enabled, retry_after_seconds, run_lookup,
)
from runtime.run_record import record_api_call, record_local_operation


DB_DIR = CACHE_ROOT / "chroma"
COLLECTION_NAME = "ipo_filings_openai_small"
EMBEDDING_MODEL = "text-embedding-3-small"
PARTICIPATION_HEADING = r"수요\s*예측\s*참여\s*내역"
COMMITMENT_HEADING = r"의무\s*보유\s*확약\s*(?:기간별\s*)?(?:수요\s*예측\s*참여\s*)?(?:내역|현황)"
SECTION_NUMBER = r"\((?:[가-힣]|[0-9]{1,2})\)\s*"
MAX_TABLE_CHARS = 6_000


class EmbeddingHttpClient(DefaultHttpxClient):
    """하네스의 시도별 임베딩 전송 시간·상태·사용량을 기록한다."""

    def send(self, request, **kwargs):
        retry = is_retry()
        started = perf_counter()
        try:
            response = super().send(request, **kwargs)
        except httpx2.HTTPError as exc:
            record_api_call("openai", "embedding", elapsed_seconds=perf_counter() - started,
                            model=EMBEDDING_MODEL, retry=retry, error=type(exc).__name__)
            raise
        elapsed = perf_counter() - started
        usage = {}
        if response.is_success:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                usage = payload.get("usage") or {}
        record_api_call("openai", "embedding", elapsed_seconds=elapsed, model=EMBEDDING_MODEL,
                        status_code=response.status_code, retry=retry,
                        input_tokens=usage.get("prompt_tokens"))
        return response


def _embed_question(question):
    try:
        with EmbeddingHttpClient() as http:
            client = OpenAI(http_client=http, max_retries=0)
            response = client.embeddings.create(model=EMBEDDING_MODEL, input=[question])
    except APIStatusError as exc:
        message = f"공시 검색 임베딩 요청 실패 (HTTP {exc.status_code})"
        if exc.status_code in (429, 502, 503, 504):
            raise TransientLookupError(message, retry_after=retry_after_seconds(exc.response.headers)) from exc
        raise LookupFailure(message) from exc
    except APIConnectionError as exc:
        disconnected = isinstance(exc.__cause__, (httpx2.NetworkError, httpx2.RemoteProtocolError))
        if isinstance(exc, APITimeoutError) or disconnected:
            raise TransientLookupError("공시 검색 임베딩 요청 중 일시적인 통신 오류가 발생했습니다.") from exc
        raise LookupFailure("공시 검색 임베딩 요청을 전송하지 못했습니다.") from exc
    except OpenAIError as exc:
        raise LookupFailure(f"공시 검색 임베딩 실패 ({type(exc).__name__})") from exc
    return response.data[0].embedding


def indexed_receipts(companies: list[str]) -> dict[str, set[str]]:
    """현재 컬렉션에 들어 있는 종목별 공시 접수번호를 읽는다."""
    if not companies:
        return {}
    if not (DB_DIR / "chroma.sqlite3").is_file():
        raise FileNotFoundError(f"공시 인덱스를 찾을 수 없습니다: {DB_DIR}")
    client = chromadb.PersistentClient(path=str(DB_DIR))
    collection = client.get_collection(name=COLLECTION_NAME, embedding_function=None)
    records = collection.get(where={"company": {"$in": companies}}, include=["metadatas"])
    receipts = {}
    for metadata in records["metadatas"]:
        receipts.setdefault(metadata["company"], set()).add(metadata["receipt_no"])
    return receipts


def _requested_tables(question):
    if re.search(r"기관\s*(?:투자자\s*)?반응|수요\s*예측\s*결과", question):
        return (PARTICIPATION_HEADING, COMMITMENT_HEADING)
    headings = []
    if re.search(r"경쟁[률율]|수요\s*예측\s*참여|기관\s*참여\s*(?:건수|수량)", question):
        headings.append(PARTICIPATION_HEADING)
    if re.search(r"의무\s*보유\s*확약|미확약|확약\s*(?:기간|비율|건수|수량)", question):
        headings.append(COMMITMENT_HEADING)
    return headings


def _ordered_chunks(records):
    def position(chunk):
        chunk_id, metadata, _ = chunk
        ordinal = chunk_id.rsplit("-", 1)[-1]
        return metadata["page"], int(ordinal) if ordinal.isascii() and ordinal.isdigit() else 0

    return sorted(zip(records["ids"], records["metadatas"], records["documents"], strict=True), key=position)


def _price_table_evidence(collection, receipt_no):
    band_label = r"(?:희망\s*공모|공모\s*희망)\s*가(?:액)?"
    records = collection.get(where={"receipt_no": receipt_no}, where_document={"$regex": band_label},
                             include=["documents", "metadatas"])
    won = r"(\d[\d,]*)\s*원"
    tables = {}
    for _, metadata, text in _ordered_chunks(records):
        band = re.search(band_label + r"\s*" + won + r"\s*[~～∼–-]\s*" + won, text)
        price = re.search(r"(?m)^\s*(?:주당\s*)?확정\s*공모\s*가(?:액)?\s*" + won, text)
        if band and price:
            amounts = tuple(value.replace(",", "") for value in (*band.groups(), price.group(1)))
            tables.setdefault(amounts, {"company": metadata["company"], "page": metadata["page"], "text": text})
    # 숫자가 일치하는 중복 표는 한 번만 보낸다. 값이 다른 표는 원문과 함께 모두 비교할 수 있게 둔다.
    return list(tables.values())


def _table_evidence(collection, receipt_no, headings):
    matches = collection.get(
        where={"receipt_no": receipt_no},
        where_document={"$regex": "|".join(headings)},
        include=["documents", "metadatas"],
    )
    anchors = {}
    for chunk_id, metadata, text in _ordered_chunks(matches):
        for heading in headings:
            if re.fullmatch(rf"(?:{SECTION_NUMBER})?{heading}", " ".join(text.split())):
                anchors.setdefault(heading, (chunk_id, metadata["page"]))
    if not anchors:
        return []

    pages = sorted({page + offset for _, page in anchors.values() for offset in (0, 1)})
    chunks = _ordered_chunks(collection.get(
        where={"$and": [{"receipt_no": receipt_no}, {"page": {"$in": pages}}]},
        include=["documents", "metadatas"],
    ))
    evidence = []
    for anchor_id, first_page in anchors.values():
        start = next((index for index, chunk in enumerate(chunks) if chunk[0] == anchor_id), None)
        if start is None:
            continue
        by_page = {}
        size = 0
        for chunk_id, metadata, text in chunks[start:]:
            page = metadata["page"]
            text = text.strip()
            if page > first_page + 1 or (chunk_id != anchor_id and re.match(SECTION_NUMBER, text)):
                break
            if not text or text.startswith("전자공시시스템"):
                continue
            size += len(text) + 1
            if size > MAX_TABLE_CHARS:
                break
            by_page.setdefault(page, []).append(text)
        company = chunks[start][1]["company"]
        evidence.extend({"company": company, "page": page, "text": "\n".join(rows)} for page, rows in by_page.items())
    return evidence


def search_filing(receipt_no: str, question: str, *, include_price_table: bool = False) -> dict:
    if not re.fullmatch(r"[0-9]{14}", receipt_no):
        raise ValueError("접수번호는 14자리 숫자로 입력하세요.")
    question = question.strip()
    if not question:
        raise ValueError("공시에서 찾을 질문을 입력하세요.")
    if not (DB_DIR / "chroma.sqlite3").is_file():
        raise FileNotFoundError(f"공시 인덱스를 찾을 수 없습니다: {DB_DIR}")

    client = chromadb.PersistentClient(path=str(DB_DIR))
    collection = client.get_collection(name=COLLECTION_NAME, embedding_function=None)
    embedding = _embed_question(question)
    with record_local_operation("chroma.query"):
        matches = collection.query(
            query_embeddings=[embedding],
            where={"receipt_no": receipt_no},
            n_results=5,
            include=["documents", "metadatas"],
        )
    evidence = [
        {"company": metadata["company"], "page": metadata["page"], "text": text}
        for text, metadata in zip(matches["documents"][0], matches["metadatas"][0], strict=True)
        if text and text.strip()
    ]
    headings = _requested_tables(question)
    needs_price = include_price_table and re.search(r"공모\s*가|공모\s*희망\s*가|희망\s*밴드", question)
    if headings or needs_price:
        with record_local_operation("chroma.table_context"):
            tables = _table_evidence(collection, receipt_no, headings) if headings else []
            if needs_price:
                tables.extend(_price_table_evidence(collection, receipt_no))
        included = [(table["page"], " ".join(table["text"].split())) for table in tables]
        evidence = tables + [
            item for item in evidence
            if not any(item["page"] == page and " ".join(item["text"].split()) in text for page, text in included)
        ]
    for item in evidence:
        item["source_id"] = source_id(receipt_no, item["page"], item["text"])
    return {
        "receipt_no": receipt_no,
        "source_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt_no}",
        "evidence": evidence,
    }


def _search_with_retry(call_id, receipt_no, question, *, include_price_table=False):
    try:
        operation = partial(search_filing, include_price_table=True) if include_price_table else search_filing
        return run_lookup("search_filing", call_id, operation, receipt_no=receipt_no, question=question)
    except (LookupFailure, ValueError, FileNotFoundError) as exc:
        return {"evidence": [], "issues": [str(exc)]}
    except ChromaError as exc:
        return {"evidence": [], "issues": [f"공시 인덱스 조회 실패 ({type(exc).__name__})"]}


def _search_tool(ctx: ToolContext, receipt_no: str, question: str) -> dict:
    include_price_table = ctx.context == "model-cost"
    return _search_with_retry(ctx.tool_call_id, receipt_no, question, include_price_table=include_price_table)


search_filing_tool = function_tool(
    _search_tool, name_override="search_filing", description_override=FILING_SEARCH_TOOL_DESCRIPTION,
    use_docstring_info=False, is_enabled=lookup_tools_enabled,
)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="접수번호와 질문으로 공시 원문을 검색합니다.")
    parser.add_argument("receipt_no", help="DART 접수번호 14자리")
    parser.add_argument("question", help="공시에서 확인할 질문")
    args = parser.parse_args()
    print(json.dumps(_search_with_retry("cli", args.receipt_no, args.question), ensure_ascii=False, indent=2))
