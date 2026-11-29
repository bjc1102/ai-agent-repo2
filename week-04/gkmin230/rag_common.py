from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI

ROOT = Path(__file__).resolve().parent

load_dotenv(ROOT / ".env")

EMBED_MODEL = "text-embedding-3-small"
CHAT_MODEL = "gpt-4o-mini"
TOP_K = 3

SYSTEM = (
    "너는 AWS GuardDuty 보안 분석 도우미다. "
    "반드시 제공된 참고 문서에 근거하여 한국어로 답변하라. "
    "참고 문서에 없는 사실이나 수치는 추측하지 마라. "
    "질문에 답할 근거가 부족하면 "
    "'제공된 문서만으로는 확인할 수 없습니다.'라고 답하라. "
    "검색 문서에 관련 단어가 있다는 이유만으로 답을 만들어내지 마라. "
    "여러 부분으로 된 질문은 근거가 있는 부분을 설명하고, "
    "확인할 수 없는 부분은 구분해서 밝혀라."
)

client = OpenAI(max_retries=0, timeout=60)

def embed_question(question):
    response = client.embeddings.create(
        model=EMBED_MODEL,
        input=question
    )
    return response.data[0].embedding, response.usage.total_tokens

def generate_answer(question, documents):
    context = "\n\n".join(
        f"[문서 {i}]\n{text}"
        for i, text in enumerate(documents, 1)
    )

    messages = [
        {"role": "system", "content": SYSTEM},
        {
            "role": "user",
            "content": f"참고 문서:\n{context}\n\n질문: {question}"
        }
    ]

    response = client.chat.completions.create(
        model=CHAT_MODEL,
        temperature=0,
        max_tokens=2048,
        messages=messages
    )

    return {
        "answer": response.choices[0].message.content,
        "context": context,
        "messages": messages,
        "usage": response.usage.model_dump()
    }
