import chromadb
from pathlib import Path

ROOT = Path(__file__).resolve().parent

db = chromadb.PersistentClient(
    path=str(ROOT / "chroma_db_v4")
)

collection = db.get_collection("guardduty_v4")

def baseline_search(vector, top_k=3):
    result = collection.query(
        query_embeddings=[vector],
        n_results=top_k
    )

    return [
        {
            "chunk_id": cid,
            "text": text,
            "metadata": metadata,
            "distance": distance
        }
        for cid, text, metadata, distance in zip(
            result["ids"][0],
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0]
        )
    ]

FINDING_TYPES = [
    "PortSweep",
    "WinRMBruteForce",
    "Portscan",
    "RDPBruteForce",
    "SSHBruteForce",
    "DefenseEvasion:IAMUser/AnomalousBehavior"
]

def metadata_search(question, vector, top_k=3):
    matched = [
        name for name in FINDING_TYPES
        if name.lower() in question.lower()
    ]

    if not matched:
        return baseline_search(vector, top_k)

    conditions = [
        {"ft_" + name: True}
        for name in matched
    ]

    where = (
        conditions[0]
        if len(conditions) == 1
        else {"$or": conditions}
    )

    result = collection.query(
        query_embeddings=[vector],
        n_results=top_k,
        where=where
    )

    return [
        {
            "chunk_id": cid,
            "text": text,
            "metadata": metadata,
            "distance": distance
        }
        for cid, text, metadata, distance in zip(
            result["ids"][0],
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0]
        )
    ]

import json
import re
from rank_bm25 import BM25Okapi

def tokenize(text):
    return re.findall(r"\w+", text.lower())

chunks = json.loads(
    (ROOT / "data/chunks_v4.json").read_text()
)

bm25 = BM25Okapi([
    tokenize(c["text"]) for c in chunks
])

def hybrid_search(question, vector, top_k=3):
    candidate_k = 20
    rrf_k = 60

    vector_results = baseline_search(vector, candidate_k)

    keyword_scores = bm25.get_scores(tokenize(question))

    keyword_indices = sorted(
        range(len(chunks)),
        key=lambda i: keyword_scores[i],
        reverse=True
    )

    scores = {}

    for rank, item in enumerate(vector_results, 1):
        cid = item["chunk_id"]
        scores[cid] = scores.get(cid, 0) + 1 / (rrf_k + rank)

    positive_indices = [
        i for i in keyword_indices
        if keyword_scores[i] > 0
    ][:candidate_k]

    for rank, i in enumerate(positive_indices, 1):
        cid = chunks[i]["id"]
        scores[cid] = scores.get(cid, 0) + 1 / (rrf_k + rank)

    ranked_ids = sorted(
        scores,
        key=scores.get,
        reverse=True
    )[:top_k]

    chunk_map = {c["id"]: c for c in chunks}

    return [
        {
            "chunk_id": cid,
            "text": chunk_map[cid]["text"],
            "metadata": {
                "service": chunk_map[cid]["service"],
                "source": chunk_map[cid]["source"],
                "start_line": chunk_map[cid]["start_line"],
                "end_line": chunk_map[cid]["end_line"]
            },
            "rrf_score": scores[cid]
        }
        for cid in ranked_ids
    ]
