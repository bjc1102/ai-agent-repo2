"""
baseline/agent.py — week-05 스타일 에이전트 (checkpointer 없음).

checkpointer=None으로 세션(MemorySaver) 없이 에이전트를 생성한다.
모델과 시스템 프롬프트는 상위 agent.py에서 임포트해 재사용한다.
"""
import sys
import os
import time

# week-06/proLmpa/ 를 sys.path에 추가 → 상위 모듈 임포트 허용
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from comparison.agent import create_agent, SYSTEM_PROMPT, MODEL_NAME, TOOL_CALL_LIMIT  # noqa: E402
from baseline.tools import (  # noqa: E402
    search_apartment_rentals,
    search_apartment_sales,
    list_statistics_tables,
    get_statistics_data,
)

baseline_agent = create_agent(
    model=MODEL_NAME,
    tools=[
        search_apartment_rentals,  # Tool 1 — 국토교통부 전월세 실거래가 (재시도 없음)
        search_apartment_sales,    # Tool 2 — 국토교통부 매매 실거래가 (재시도 없음)
        list_statistics_tables,    # Tool 3 — 한국부동산원 통계표 목록 조회 (재시도 없음)
        get_statistics_data,       # Tool 4 — 한국부동산원 통계 데이터 조회 (재시도 없음)
    ],
    system_prompt=SYSTEM_PROMPT,
    checkpointer=None,  # 세션 없음 — week-05 스타일
)


def invoke_baseline(query: str, thread_id: str = None) -> dict:
    """기준선 에이전트 실행 (세션 없음, MemorySaver 없음).

    checkpointer=None이므로 thread_id는 각 호출마다 독립적으로 취급된다.
    동일 thread_id를 여러 번 사용해도 이전 대화 맥락은 보존되지 않는다.
    """
    tid = thread_id or f"bl_{int(time.time())}"
    return baseline_agent.invoke(
        {"messages": [{"role": "user", "content": query}]},
        config={
            "configurable": {"thread_id": tid},
            "recursion_limit": 2 * TOOL_CALL_LIMIT + 1,
        },
    )
