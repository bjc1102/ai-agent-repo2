import argparse
import json
import re
from pathlib import Path
from time import perf_counter

import chromadb
import httpx2
from openai import DefaultHttpxClient, OpenAI

from run_record import record_api_call


DB_DIR = Path(__file__).resolve().parent / ".cache" / "chroma"
COLLECTION_NAME = "ipo_filings_openai_small"
EMBEDDING_MODEL = "text-embedding-3-small"


class EmbeddingHttpClient(DefaultHttpxClient):
    """질문 임베딩의 HTTP 시도와 사용량을 기록한다. SDK의 재시도도 개별 기록한다."""

    def send(self, request, **kwargs):
        retry = int(request.headers.get("x-stainless-retry-count", "0")) > 0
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
    """지정한 접수번호의 공시에서 질문과 관련된 PDF 원문 조각을 찾는다."""
    if not re.fullmatch(r"[0-9]{14}", receipt_no):
        raise ValueError("접수번호는 14자리 숫자로 입력하세요.")
    question = question.strip()
    if not question:
        raise ValueError("공시에서 찾을 질문을 입력하세요.")
    if not (DB_DIR / "chroma.sqlite3").is_file():
        raise FileNotFoundError(f"공시 인덱스를 찾을 수 없습니다: {DB_DIR}")

    client = chromadb.PersistentClient(path=str(DB_DIR))
    collection = client.get_collection(name=COLLECTION_NAME, embedding_function=None)
    with OpenAI(http_client=EmbeddingHttpClient()) as embedding_client:
        response = embedding_client.embeddings.create(model=EMBEDDING_MODEL, input=[question])
    matches = collection.query(
        query_embeddings=[response.data[0].embedding],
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="접수번호와 질문으로 공시 원문을 검색합니다.")
    parser.add_argument("receipt_no", help="DART 접수번호 14자리")
    parser.add_argument("question", help="공시에서 확인할 질문")
    args = parser.parse_args()
    print(json.dumps(search_filing(args.receipt_no, args.question), ensure_ascii=False, indent=2))
