import json
import time
from pathlib import Path
from rag_common import embed_question, generate_answer
from retrieval import baseline_search, metadata_search, hybrid_search

ROOT = Path(__file__).resolve().parent

questions = json.loads(
    (ROOT / "questions_v4.json").read_text()
)["questions"]

rubric = json.loads(
    (ROOT / "rubric.json").read_text()
)

top_k = rubric["top_k"]

methods = {
    "baseline": lambda q, v: baseline_search(v, top_k),
    "metadata": lambda q, v: metadata_search(q, v, top_k),
    "hybrid": lambda q, v: hybrid_search(q, v, top_k)
}

results = []

output = ROOT / "results_v4.json"

for method, search in methods.items():
    for q in questions:
        start = time.perf_counter()

        record = {
            "method": method,
            "id": q["id"],
            "question": q["question"],
            "embedding_calls": 0,
            "generation_calls": 0,
            "status": "error"
        }

        try:
            record["embedding_calls"] += 1
            vector, tokens = embed_question(q["question"])
            record["embedding_tokens"] = tokens

            search_start = time.perf_counter()
            documents = search(q["question"], vector)

            record["search_seconds"] = round(
                time.perf_counter() - search_start, 4
            )

            ids = [d["chunk_id"] for d in documents]
            required = rubric["required_chunks"][q["id"]]

            recall = (
                len(set(required).intersection(ids)) / len(required)
                if required else None
            )

            record["retrieved_documents"] = documents
            record["recall_at_k"] = recall
            record["retrieved_count"] = len(documents)

            record["generation_calls"] += 1

            generated = generate_answer(
                q["question"],
                [d["text"] for d in documents]
            )

            record.update(generated)
            record["status"] = "success"

        except Exception as e:
            record["error"] = type(e).__name__

        record["total_seconds"] = round(
            time.perf_counter() - start, 4
        )

        results.append(record)

        output.write_text(
            json.dumps(results, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )

        print(
            method,
            q["id"],
            record["status"],
            "Recall:", record.get("recall_at_k"),
            "Time:", record["total_seconds"],
            flush=True
        )

print("Total experiments:", len(results))
print("Saved:", output)
