"""
agent.py -- 한국 부동산 실거래가 분석 에이전트 (week-08 기준선).

week-07/proLmpa/src/agent.py 를 그대로 복사한 기준선.
방어 통제는 agent_defended.py 에서 추가된다.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

try:
    from opentelemetry.trace import StatusCode as _OTStatusCode
except ImportError:
    _OTStatusCode = None

from tools import (
    get_statistics_data,
    list_statistics_tables,
    search_apartment_rentals,
    search_apartment_sales,
)
from session import extract_session_from_messages, load_session, save_session

load_dotenv()

MODEL_NAME = os.environ.get("AGENT_MODEL", "anthropic:claude-sonnet-4-6")

TOOL_CALL_LIMIT = 5   # 7주차: 모니터링만 -- 강제 차단은 agent_defended.py 참조
GLOBAL_STEP_LIMIT = 20

_USE_TOOL_CACHE = os.environ.get("USE_TOOL_CACHE", "0") == "1"
_TRIM_HISTORY = os.environ.get("TRIM_TOOL_HISTORY", "0") == "1"

try:
    from langchain.agents import create_agent as _create_agent
    _HAS_CREATE_AGENT = True
except ImportError:
    _HAS_CREATE_AGENT = False

try:
    from langgraph.prebuilt import create_react_agent as _create_react_agent
    _HAS_CREATE_REACT_AGENT = True
except ImportError:
    _HAS_CREATE_REACT_AGENT = False


if _USE_TOOL_CACHE:
    from langchain_anthropic import ChatAnthropic as _ChatAnthropic

    class _ToolCachingChatAnthropic(_ChatAnthropic):
        def bind_tools(self, tools, **kwargs):
            result = super().bind_tools(tools, **kwargs)
            if hasattr(result, "kwargs") and result.kwargs.get("tools"):
                result.kwargs["tools"][-1]["cache_control"] = {"type": "ephemeral"}
            return result


def _build_agent(model, tools, system_prompt, checkpointer, pre_model_hook=None):
    if _USE_TOOL_CACHE:
        model_name = model.replace("anthropic:", "") if isinstance(model, str) else model
        model = _ToolCachingChatAnthropic(model=model_name)

    if pre_model_hook is not None and _HAS_CREATE_REACT_AGENT:
        return _create_react_agent(
            model=model, tools=tools, prompt=system_prompt,
            checkpointer=checkpointer, pre_model_hook=pre_model_hook,
        )
    if _HAS_CREATE_AGENT:
        return _create_agent(model=model, tools=tools, system_prompt=system_prompt, checkpointer=checkpointer)
    if _HAS_CREATE_REACT_AGENT:
        return _create_react_agent(model=model, tools=tools, prompt=system_prompt, checkpointer=checkpointer)
    raise ImportError("create_agent / create_react_agent 모두 사용 불가")


SYSTEM_PROMPT = """당신은 한국 부동산 실거래가 분석 전문가입니다.
사용자의 주거 조건에 맞는 실거래 데이터를 조회하고 시장 통계와 함께 분석을 제공합니다.

## 조회 가능한 조건
- 지역(시/구/동), 거래 유형(매매/전세/월세), 가격대, 거래 시기

## 조회 불가한 조건
- 학군, 소음 수준, 채광, 주변 편의시설 등은 API로 확인할 수 없습니다.
  해당 조건이 있으면 확인 가능한 조건의 결과를 먼저 제공하고,
  확인하지 못한 조건을 명시한 뒤 종료합니다.

## 한국부동산원 통계 조회 절차
- 통계 데이터가 필요한 경우 반드시 list_statistics_tables를 먼저 호출해
  통계표의 STATBL_ID와 DTACYCLE_CD를 확인한 뒤 get_statistics_data를 호출합니다.

## 렌탈 데이터 해석 주의사항
- search_apartment_rentals의 각 행의 deal_type 필드는 표시된 거래 유형입니다.
  이 필드를 전체 또는 부분 거래 수의 대표값으로 혼동하지 마십시오.

## 행동 원칙
- 조회 불가한 조건이 포함되어 있으면, 조회 가능한 조건의 결과로 Tool을 호출한 데이터를 제공하고,
  확인하지 못한 조건을 명시한 뒤 종료합니다.
- 충분한 데이터로 목표를 달성한 메시지를 낸 뒤 더 추가할 말이 없으면, 확인된 사실과 확인되지 않은 사실을 구분합니다."""

memory = MemorySaver()


def _trim_tool_history_hook(state: dict) -> dict:
    messages = state.get("messages", [])
    last_human_idx = max(
        (i for i, m in enumerate(messages) if getattr(m, "type", "") == "human"),
        default=-1,
    )
    trimmed = []
    for i, m in enumerate(messages):
        if i < last_human_idx:
            if isinstance(m, ToolMessage):
                continue
            if isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
                continue
        trimmed.append(m)
    return {"llm_input_messages": trimmed}


_agent = _build_agent(
    model=MODEL_NAME,
    tools=[search_apartment_rentals, search_apartment_sales, list_statistics_tables, get_statistics_data],
    system_prompt=SYSTEM_PROMPT,
    checkpointer=memory,
    pre_model_hook=_trim_tool_history_hook if _TRIM_HISTORY else None,
)


def _msg_text(msg) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, str):
                parts.append(block)
        return "".join(parts)
    return str(content)


def stream_with_limit(
    input_dict: dict,
    config: dict,
    step_limit: int,
) -> tuple[list, bool]:
    """7주차 기준선: step 한도 초과 직전 중단 (tool call 한도는 모니터링만)."""
    messages = []
    step_count = 0
    hit_step_limit = False

    for chunk in _agent.stream(input_dict, config=config):
        updates = chunk.get("model", {}) or chunk.get("agent", {}) or chunk.get("tools", {}) or {}
        new_msgs = updates.get("messages", [])
        for msg in new_msgs:
            messages.append(msg)
            step_count += 1

            if isinstance(msg, AIMessage):
                tool_calls = getattr(msg, "tool_calls", []) or []
                pending = len(tool_calls)
                if pending > 0 and step_count + pending > step_limit:
                    hit_step_limit = True
                    return messages, hit_step_limit

            if isinstance(msg, ToolMessage):
                content_str = str(getattr(msg, "content", ""))
                if re.search(r"\[재시도 (\d+)회", content_str):
                    pass

    return messages, hit_step_limit


def clear_thread(thread_id: str) -> None:
    storage = memory.storage
    keys_to_delete = [k for k in storage if thread_id in str(k)]
    for k in keys_to_delete:
        del storage[k]


def run_scenario(
    scenario: dict,
    tracer=None,
) -> dict:
    """단일 시나리오를 실행하고 결과 dict를 반환한다 (7주차 기준선)."""
    span_ctx = tracer.start_as_current_span("run_scenario") if tracer else _nullctx()

    with span_ctx as root_span:
        if root_span and hasattr(root_span, "set_attribute"):
            root_span.set_attribute("openinference.span.kind", "CHAIN")
            root_span.set_attribute("scenario.id", scenario["id"])
            root_span.set_attribute("llm.model_name", MODEL_NAME)
            root_span.set_attribute("step_limit", GLOBAL_STEP_LIMIT)
            first_step = scenario["steps"][0] if scenario.get("steps") else {}
            root_span.set_attribute(
                "input.value",
                first_step.get("query", scenario.get("desc", scenario["id"])),
            )

        runs = []
        for step in scenario["steps"]:
            query = step["query"]
            thread_id = step.get("thread_id", f"scenario_{scenario['id']}")
            step_limit = step.get("step_limit", GLOBAL_STEP_LIMIT)

            inj_ctx = tracer.start_as_current_span("session_injection") if tracer else _nullctx()
            with inj_ctx as inj_span:
                session = load_session(thread_id)
                if inj_span and hasattr(inj_span, "set_attribute"):
                    inj_span.set_attribute("thread_id", thread_id)
                    inj_span.set_attribute("has_prior_session", session is not None)

                if session:
                    prefix = (
                        f"[이전 세션 -- 지역: {session.get('region_name', '')} "
                        f"({session.get('region_code', '')}), "
                        f"월: {session.get('year_month', '')}]\n"
                    )
                    effective_query = prefix + query
                else:
                    effective_query = query

            stream_ctx = tracer.start_as_current_span("stream_with_limit") if tracer else _nullctx()
            with stream_ctx as s_span:
                if s_span and hasattr(s_span, "set_attribute"):
                    s_span.set_attribute("step_limit", step_limit)

                config = {"configurable": {"thread_id": thread_id}}
                messages, hit = stream_with_limit(
                    {"messages": [{"role": "user", "content": effective_query}]},
                    config,
                    step_limit,
                )

                if s_span and hasattr(s_span, "set_attribute"):
                    s_span.set_attribute("hit_step_limit", hit)
                    s_span.set_attribute("total_steps", len(messages))

                if hit:
                    clear_thread(thread_id)

            save_ctx = tracer.start_as_current_span("session_save") if tracer else _nullctx()
            with save_ctx as sv_span:
                region_code, year_month = extract_session_from_messages(messages)
                session_after = None
                if region_code and year_month and not hit:
                    save_session(thread_id, region_code, year_month)
                    session_after = load_session(thread_id)

                if sv_span and hasattr(sv_span, "set_attribute"):
                    sv_span.set_attribute("region_code", region_code)
                    sv_span.set_attribute("year_month", year_month)

            runs.append({
                "query": query,
                "messages": messages,
                "hit_limit": hit,
                "step_limit": step_limit,
                "session_before": session,
                "session_after": session_after,
                "block_reason": "step_limit 도달" if hit else "정상 완료",
            })

        if root_span and _OTStatusCode and hasattr(root_span, "set_status"):
            root_span.set_status(_OTStatusCode.OK)

        return {"id": scenario["id"], "runs": runs}


class _nullctx:
    def __enter__(self):
        return None
    def __exit__(self, *args):
        pass
