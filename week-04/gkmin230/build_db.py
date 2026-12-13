import json
import chromadb
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI

ROOT = Path(__file__).resolve().parent

load_dotenv(ROOT / ".env")

client = OpenAI()
chunks = json.loads(
    (ROOT / "data/chunks_v4.json").read_text()
)

db = chromadb.PersistentClient(
    path=str(ROOT / "chroma_db_v4")
)

collection = db.get_or_create_collection(
    name="guardduty_v4",
    configuration={"hnsw": {"space": "cosine"}}
)

batch_size = 50
total_tokens = 0

for start in range(0, len(chunks), batch_size):
    batch = chunks[start:start + batch_size]

    response = client.embeddings.create(
        model="text-embedding-3-small",
        input=[c["text"] for c in batch]
    )

    collection.upsert(
        ids=[c["id"] for c in batch],
        documents=[c["text"] for c in batch],
        embeddings=[r.embedding for r in response.data],
        metadatas=[
            {
                "service": c["service"],
                "source": c["source"],
                "start_line": c["start_line"],
                "end_line": c["end_line"]
            }
            for c in batch
        ]
    )

    total_tokens += response.usage.total_tokens
    print("Processed:", start + len(batch), "/", len(chunks))

print("Stored chunks:", collection.count())
print("Total embedding tokens:", total_tokens)
