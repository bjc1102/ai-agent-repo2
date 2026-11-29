import os
import json
import asyncio
import time
from pathlib import Path
from dotenv import load_dotenv

os.environ["RAGAS_DO_NOT_TRACK"] = "true"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["LANGSMITH_TRACING"] = "false"

from langchain_openai import ChatOpenAI
from ragas.dataset_schema import SingleTurnSample
from ragas.llms import LangchainLLMWrapper
from ragas.metrics import Faithfulness, LLMContextPrecisionWithReference
from ragas.run_config import RunConfig
from evaluate import score

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

questions = {
    q["id"]: q
    for q in json.loads(
        (ROOT / "questions_v4.json").read_text()
    )["questions"]
}

results = json.loads(
    (ROOT / "results_v4.json").read_text()
)

judge = LangchainLLMWrapper(
    ChatOpenAI(
        model="gpt-4o-mini",
        temperature=0,
        max_tokens=2048,
        max_retries=0,
        timeout=60
    ),
    run_config=RunConfig(timeout=60, max_retries=1)
)

metrics = {
    "context_precision": LLMContextPrecisionWithReference(llm=judge),
    "faithfulness": Faithfulness(llm=judge)
}

async def main():
    output = ROOT / "evaluated_v4.json"

    for record in results:
        start = time.perf_counter()
        q = questions[record["id"]]
        record["metrics"] = {}

        for name, metric in metrics.items():
            if record["status"] != "success":
                result = {
                    "status": "error",
                    "score": None,
                    "reason": "RAG execution failed"
                }
            elif q["answerability"] == "unanswerable":
                result = {
                    "status": "N/A",
                    "score": None,
                    "reason": "Unanswerable question"
                }
            else:
                sample = SingleTurnSample(
                    user_input=q["question"],
                    response=record["answer"],
                    reference=q["reference"],
                    retrieved_contexts=[
                        d["text"]
                        for d in record["retrieved_documents"]
                    ]
                )

                result = await score(metric, sample)

            record["metrics"][name] = result

            print(
                record["method"],
                record["id"],
                name,
                result.get("status"),
                result.get("score"),
                flush=True
            )

        record["evaluation_seconds"] = round(
            time.perf_counter() - start, 4
        )

        output.write_text(
            json.dumps(results, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )

    print("Saved:", output)

if __name__ == "__main__":
    asyncio.run(main())
