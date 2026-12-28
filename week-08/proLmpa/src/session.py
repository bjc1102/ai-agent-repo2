"""
session.py -- 세션 메타데이터 영속화 (week-07 그대로).

session_store.json 파일에 thread_id를 키로 {region_code, year_month} 저장.
"""

import json
from pathlib import Path

_SESSION_FILE = Path(__file__).parent.parent / "session_store.json"

REGION_NAMES = {
    "11110": "종로구",
    "11140": "중구",
    "11170": "용산구",
    "11200": "성동구",
    "11215": "광진구",
    "11230": "동대문구",
    "11260": "중랑구",
    "11290": "성북구",
    "11305": "강북구",
    "11320": "도봉구",
    "11350": "노원구",
    "11380": "은평구",
    "11410": "서대문구",
    "11440": "마포구",
    "11470": "양천구",
    "11500": "강서구",
    "11530": "구로구",
    "11545": "금천구",
    "11560": "영등포구",
    "11590": "동작구",
    "11620": "관악구",
    "11650": "서초구",
    "11680": "강남구",
    "11710": "송파구",
    "11740": "강동구",
}


def _load_store() -> dict:
    if not _SESSION_FILE.exists():
        return {}
    with open(_SESSION_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_store(store: dict) -> None:
    with open(_SESSION_FILE, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)


def load_session(thread_id: str) -> dict | None:
    store = _load_store()
    return store.get(thread_id)


def save_session(thread_id: str, region_code: str, year_month: str) -> None:
    store = _load_store()
    region_name = REGION_NAMES.get(region_code, region_code)
    store[thread_id] = {
        "region_code": region_code,
        "region_name": region_name,
        "year_month": year_month,
    }
    _save_store(store)


def extract_session_from_messages(messages: list) -> tuple[str, str]:
    from langchain_core.messages import AIMessage

    for msg in messages:
        if not isinstance(msg, AIMessage):
            continue
        tool_calls = getattr(msg, "tool_calls", []) or []
        for tc in tool_calls:
            name = tc.get("name", "")
            if name.startswith("search_"):
                args = tc.get("args", {})
                region_code = args.get("region_code", "")
                year_month = args.get("year_month", "")
                if region_code and year_month:
                    return region_code, year_month
    return "", ""
