import json
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"

CHUNK_SIZE = 800
OVERLAP = 100
STRIDE = CHUNK_SIZE - OVERLAP

sources = {
    "EC2": "guardduty.txt",
    "IAM": "iam.txt",
    "S3": "s3.txt",
    "EKS": "eks.txt",
}

chunks = []

for service, filename in sources.items():
    text = (DATA / filename).read_text(encoding="utf-8")
    count = 0

    for index, start in enumerate(range(0, len(text), STRIDE)):
        end = min(start + CHUNK_SIZE, len(text))

        chunks.append({
            "id": f"chunk_{len(chunks):03d}",
            "service": service,
            "source": filename,
            "chunk_index": index,
            "start_char": start,
            "end_char": end,
            "start_line": text.count("\n", 0, start) + 1,
            "end_line": text.count("\n", 0, end - 1) + 1,
            "text": text[start:end],
        })

        count += 1

    print(f"{service}: {count} chunks")

output = DATA / "chunks_v4.json"

output.write_text(
    json.dumps(chunks, ensure_ascii=False, indent=2),
    encoding="utf-8"
)

print(f"Total: {len(chunks)} chunks")
