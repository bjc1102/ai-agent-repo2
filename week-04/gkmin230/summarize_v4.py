import json
from statistics import mean
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parent

rows = json.loads(
    (ROOT / "evaluated_v4.json").read_text()
)

review = json.loads(
    (ROOT / "human_review_v4.json").read_text()
)

summary = {
    "pricing_assumption": {
        "embedding_per_million": 0.02,
        "input_per_million": 0.15,
        "output_per_million": 0.60
    },
    "review_status": review["review_status"],
    "methods": {}
}

for method in ["baseline", "metadata", "hybrid"]:
    group = [r for r in rows if r["method"] == method]
    valid = [r for r in group if r["status"] == "success"]

    result = {
        "experiments": len(group),
        "successful": len(valid)
    }

    recalls = [
        r["recall_at_k"] for r in valid
        if r["recall_at_k"] is not None
    ]

    result["recall_at_k"] = {
        "mean": mean(recalls) if recalls else None,
        "n": len(recalls)
    }

    for metric in ["context_precision", "faithfulness"]:
        scores = [
            r["metrics"][metric]["score"]
            for r in valid
            if r["metrics"][metric]["status"] == "scored"
        ]

        result[metric] = {
            "mean": mean(scores) if scores else None,
            "n": len(scores)
        }

    result["human_review"] = dict(Counter(
        v[0] for v in review["reviews"][method].values()
    ))

    result["mean_search_seconds"] = mean(
        r["search_seconds"] for r in valid
    )

    result["mean_rag_seconds"] = mean(
        r["total_seconds"] for r in valid
    )

    result["total_evaluation_seconds"] = sum(
        r["evaluation_seconds"] for r in group
    )

    result["embedding_calls"] = sum(
        r["embedding_calls"] for r in group
    )

    result["generation_calls"] = sum(
        r["generation_calls"] for r in group
    )

    embedding_tokens = sum(
        r["embedding_tokens"] for r in valid
    )

    input_tokens = sum(
        r["usage"]["prompt_tokens"] for r in valid
    )

    output_tokens = sum(
        r["usage"]["completion_tokens"] for r in valid
    )

    judge = [
        u for r in group
        for m in r["metrics"].values()
        for u in m.get("judge_usage", [])
    ]

    judge_input = sum(u.get("prompt_tokens", 0) for u in judge)
    judge_output = sum(u.get("completion_tokens", 0) for u in judge)

    result["tokens"] = {
        "embedding": embedding_tokens,
        "generation_input": input_tokens,
        "generation_output": output_tokens,
        "judge_input": judge_input,
        "judge_output": judge_output
    }

    result["recorded_judge_calls"] = len(judge)
    result["missing_judge_usage"] = sum(not u for u in judge)

    result["rag_cost_usd"] = (
        embedding_tokens * 0.02
        + input_tokens * 0.15
        + output_tokens * 0.60
    ) / 1000000

    result["judge_cost_usd"] = (
        judge_input * 0.15
        + judge_output * 0.60
    ) / 1000000

    summary["methods"][method] = result

summary["db_build"] = {
    "embedding_calls": 6,
    "embedding_tokens": 39216,
    "estimated_cost_usd": 39216 * 0.02 / 1000000
}

summary["total_estimated_cost_usd"] = (
    sum(
        r["rag_cost_usd"] + r["judge_cost_usd"]
        for r in summary["methods"].values()
    ) + summary["db_build"]["estimated_cost_usd"]
)

(ROOT / "summary_v4.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2),
    encoding="utf-8"
)

print("Saved: summary_v4.json")
