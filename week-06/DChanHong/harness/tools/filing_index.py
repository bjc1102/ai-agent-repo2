import argparse
import json
import re
from time import perf_counter

import chromadb
import httpx2
from agents import function_tool
from agents.tool_context import ToolContext
from chromadb.errors import ChromaError
from openai import APIConnectionError, APIStatusError, APITimeoutError, DefaultHttpxClient, OpenAI, OpenAIError

from prompts.instructions import FILING_SEARCH_TOOL_DESCRIPTION
from runtime import CACHE_ROOT
from runtime.retry import (
    LookupFailure, TransientLookupError, is_retry, lookup_tools_enabled, retry_after_seconds, run_lookup,
)
from runtime.run_record import record_api_call


DB_DIR = CACHE_ROOT / "chroma"
COLLECTION_NAME = "ipo_filings_openai_small"
EMBEDDING_MODEL = "text-embedding-3-small"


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


def search_filing(receipt_no: str, question: str) -> dict:
    if not re.fullmatch(r"[0-9]{14}", receipt_no):
        raise ValueError("접수번호는 14자리 숫자로 입력하세요.")
    question = question.strip()
    if not question:
        raise ValueError("공시에서 찾을 질문을 입력하세요.")
    if not (DB_DIR / "chroma.sqlite3").is_file():
        raise FileNotFoundError(f"공시 인덱스를 찾을 수 없습니다: {DB_DIR}")

    client = chromadb.PersistentClient(path=str(DB_DIR))
    collection = client.get_collection(name=COLLECTION_NAME, embedding_function=None)
    matches = collection.query(
        query_embeddings=[_embed_question(question)],
        where={"receipt_no": receipt_no},
        n_results=5,
        include=["documents", "metadatas"],
    )
    evidence = [
        {"company": metadata["company"], "page": metadata["page"], "text": text}
        for text, metadata in zip(matches["documents"][0], matches["metadatas"][0], strict=True)
        if text and text.strip()
    ]
    return {
        "receipt_no": receipt_no,
        "source_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt_no}",
        "evidence": evidence,
    }


def _search_with_retry(call_id, receipt_no, question):
    try:
        return run_lookup("search_filing", call_id, search_filing, receipt_no=receipt_no, question=question)
    except (LookupFailure, ValueError, FileNotFoundError) as exc:
        return {"evidence": [], "issues": [str(exc)]}
    except ChromaError as exc:
        return {"evidence": [], "issues": [f"공시 인덱스 조회 실패 ({type(exc).__name__})"]}


def _search_tool(ctx: ToolContext, receipt_no: str, question: str) -> dict:
    return _search_with_retry(ctx.tool_call_id, receipt_no, question)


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
