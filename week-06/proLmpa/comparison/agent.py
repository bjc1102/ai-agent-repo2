import os
import re
import sys

# comparison/ 디렉터리를 sys.path에 추가 → tools/session을 패키지 임포트 시에도 탐색 가능
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

from tools import (
    search_apartment_rentals,
    search_apartment_sales,
    list_statistics_tables,
    get_statistics_data,
)

load_dotenv()  # loads ANTHROPIC_API_KEY, MOLIT_API_KEY, KREB_API_KEY from .env


TOOL_CALL_LIMIT = 5
MODEL_NAME = "anthropic:claude-sonnet-4-6"

SYSTEM_PROMPT = (
    "당신은 한국 부동산 실거래가 분석 전문가입니다.\n"
    "사용자의 주거 조건에 맞는 실거래 데이터를 조회하고 시장 통계와 함께 분석을 제공합니다.\n\n"
    "## 조회 가능한 조건\n"
    "- 지역(시/구/동), 거래 유형(매매/전세/월세), 가격대, 거래 시기\n\n"
    "## 조회 불가한 조건\n"
    "- 학군, 소음 수준, 채광, 주변 편의시설 등은 API로 확인할 수 없습니다.\n"
    "  해당 조건이 있으면 확인 가능한 조건의 결과를 먼저 제공하고,\n"
    "  확인하지 못한 조건을 명시한 뒤 종료합니다.\n\n"
    "## 지역코드 참고 (법정동코드 앞 5자리)\n"
    "- 서울 종로구: 11110 | 서울 중구: 11140 | 서울 용산구: 11170\n"
    "- 서울 성동구: 11200 | 서울 광진구: 11215 | 서울 동대문구: 11230\n"
    "- 서울 중랑구: 11260 | 서울 성북구: 11290 | 서울 강북구: 11305\n"
    "- 서울 도봉구: 11320 | 서울 노원구: 11350 | 서울 은평구: 11380\n"
    "- 서울 서대문구: 11410 | 서울 마포구: 11440 | 서울 양천구: 11470\n"
    "- 서울 강서구: 11500 | 서울 구로구: 11530 | 서울 금천구: 11545\n"
    "- 서울 영등포구: 11560 | 서울 동작구: 11590 | 서울 관악구: 11620\n"
    "- 서울 서초구: 11650 | 서울 강남구: 11680 | 서울 송파구: 11710\n"
    "- 서울 강동구: 11740\n\n"
    "## 한국부동산원 통계 조회 절차\n"
    "- 통계 데이터가 필요할 때는 반드시 list_statistics_tables를 먼저 호출해\n"
    "  적절한 STATBL_ID와 DTACYCLE_CD를 확인한 뒤 get_statistics_data를 호출합니다.\n\n"
    "## 데이터 해석 주의사항\n"
    "- search_apartment_rentals의 결과 건수는 deal_type 필터 후 표시된 건수입니다.\n"
    "  이 건수를 전세 또는 월세 거래 전체 건수인 것처럼 인용하지 마십시오.\n\n"
    "## 행동 규칙\n"
    "- 조회 불가한 조건이 포함되어 있어도, 조회 가능한 조건은 먼저 Tool을 호출해 데이터를 제공합니다.\n"
    "- 정보가 부족해 목표를 달성할 수 없을 경우, 확인한 조건과 확인하지 못한 조건을 명시합니다."
)

memory = MemorySaver()

# --- Agent ---
agent = create_agent(
    model=MODEL_NAME,
    tools=[
        search_apartment_rentals,  # Tool 1 — 국토교통부 전월세 실거래가
        search_apartment_sales,    # Tool 2 — 국토교통부 매매 실거래가
        list_statistics_tables,    # Tool 3 — 한국부동산원 통계표 목록 조회
        get_statistics_data,       # Tool 4 — 한국부동산원 통계 데이터 조회
    ],
    system_prompt=SYSTEM_PROMPT,
    checkpointer=memory,
)


def invoke_with_session(query: str, thread_id: str) -> dict:
    """세션 메타데이터를 쿼리에 주입하고 agent를 실행한다.

    이전 세션이 있으면 [이전 세션 — 지역: ..., 월: ...] prefix를 쿼리 앞에 추가한다.
    실행 후 tool_calls에서 region_code, year_month를 추출해 세션을 갱신한다.
    """
    from session import load_session, save_session, extract_session_from_messages

    session = load_session(thread_id)
    if session:
        prefix = (
            f"[이전 세션 — 지역: {session['region_name']}({session['region_code']}), "
            f"월: {session['year_month']}]\n"
        )
        query = prefix + query

    result = agent.invoke(
        {"messages": [{"role": "user", "content": query}]},
        config={
            "configurable": {"thread_id": thread_id},
            "recursion_limit": 2 * TOOL_CALL_LIMIT + 1,
        },
    )

    region_code, year_month = extract_session_from_messages(result["messages"])
    if region_code:
        save_session(thread_id, region_code, year_month)

    return result


def _msg_text(content) -> str:
    """AIMessage.content가 str 또는 list일 수 있어 텍스트를 추출합니다."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return str(content)


def stream_with_limit(
    input_dict: dict,
    config: dict,
    step_limit: int,
) -> tuple[list, bool]:
    """agent.stream()을 step 단위로 소비하다가 한도 초과 직전에 중단.

    AIMessage에 tool_calls가 있고 step_count + pending_tools > step_limit이면
    tools 노드가 실행되기 전에 즉시 중단한다 (pre-call blocking).

    반환: (messages, hit_step_limit)
    - messages: 중단 시점까지 수집된 메시지 목록
    - hit_step_limit: True이면 step_limit 도달로 중단됨
    """
    all_messages: list = []
    step_count = 0

    for chunk in agent.stream(input_dict, config=config, stream_mode="updates"):
        for _node, update in chunk.items():
            for msg in update.get("messages", []):
                all_messages.append(msg)
                if isinstance(msg, AIMessage):
                    step_count += 1
                    # pre-call blocking: tool 실행 전에 한도 검사
                    pending = len(getattr(msg, "tool_calls", None) or [])
                    if pending > 0 and step_count + pending >= step_limit:
                        return all_messages, True
                elif isinstance(msg, ToolMessage):
                    step_count += 1
                    m = re.search(r"\[재시도 (\d+)회", _msg_text(msg.content))
                    if m:
                        step_count += int(m.group(1))

        if step_count >= step_limit:
            return all_messages, True

    return all_messages, False


def clear_thread(thread_id: str) -> None:
    """MemorySaver에서 thread_id의 체크포인트를 제거한다.

    stream_with_limit()으로 중단된 경우 불완전한 체크포인트가 남으므로
    다음 실행 전에 반드시 호출해야 한다.
    """
    memory.storage.pop(thread_id, None)


def invoke_with_session_stream(
    query: str,
    thread_id: str,
    step_limit: int,
) -> tuple[list, bool]:
    """세션 주입 + 스트리밍 실행. step_limit 도달 시 즉시 중단.

    반환: (messages, hit_step_limit)
    """
    from session import load_session, save_session, extract_session_from_messages

    session = load_session(thread_id)
    if session:
        prefix = (
            f"[이전 세션 — 지역: {session['region_name']}({session['region_code']}), "
            f"월: {session['year_month']}]\n"
        )
        query = prefix + query

    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 2 * TOOL_CALL_LIMIT + 1,
    }
    messages, hit_step_limit = stream_with_limit(
        {"messages": [{"role": "user", "content": query}]},
        config=config,
        step_limit=step_limit,
    )

    region_code, year_month = extract_session_from_messages(messages)
    if region_code:
        save_session(thread_id, region_code, year_month)

    return messages, hit_step_limit


if __name__ == "__main__":
    query = "마포구에서 2024년 10월 전세 거래 사례를 찾아줘."
    result = invoke_with_session(query, thread_id="main_test")
    print(result["messages"][-1].content)
