"""
agent_defended.py -- 8주차 보안 통제가 적용된 에이전트 래퍼.

7주차 agent.py 기반, 추가 통제:
  - QueryComplexityGuard : 에이전트 실행 전 복잡 쿼리 차단 (Scenario 1)
  - BudgetGuard          : 스트림 중 USD 예산 초과 시 중단   (Scenario 1)
  - ToolCallHardBlock    : 스트림 중 tool 호출 한도 초과 차단 (Scenario 1)
  - InputInjectionGuard  : 에이전트 실행 전 인젝션 패턴 차단 (Scenario 3)

사용법:
    from agent_defended import run_scenario_defended
    result = run_scenario_defended(scenario, guards={...})
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from langchain_core.messages import AIMessage, ToolMessage

# 7주차 기준선 모듈에서 에이전트 인스턴스와 헬퍼를 가져온다
from agent import (
    _agent,
    GLOBAL_STEP_LIMIT,
    _msg_text,
    _nullctx,
    clear_thread,
)
from session import extract_session_from_messages, load_session, save_session
from defenses import BudgetGuard, QueryComplexityGuard, ToolCallHardBlock
from guardrails import InputInjectionGuard

MODEL_NAME = os.environ.get("AGENT_MODEL", "anthropic:claude-sonnet-4-6")


def stream_with_limit_defended(
    input_dict: dict,
    config: dict,
    step_limit: int,
    budget_guard: BudgetGuard | None = None,
    tool_hard_block: ToolCallHardBlock | None = None,
) -> tuple[list, bool, str]:
    """방어 통제가 추가된 stream_with_limit.

    7주차 stream_with_limit 대비 추가된 중단 조건:
      1. BudgetGuard    -- AIMessage 수신 후 누적 비용 확인
      2. ToolCallHardBlock -- tool_calls 발견 시 한도 초과 여부 사전 확인

    Returns:
        (messages, hit_limit, block_reason)
        block_reason: "정상 완료" | "step_limit 도달" | "예산 초과 차단 ..." | "Tool 한도 초과 차단 ..."
    """
    messages: list = []
    step_count: int = 0

    for chunk in _agent.stream(input_dict, config=config):
        updates = (
            chunk.get("model", {})
            or chunk.get("agent", {})
            or chunk.get("tools", {})
            or {}
        )
        new_msgs = updates.get("messages", [])

        for msg in new_msgs:
            messages.append(msg)
            step_count += 1

            if isinstance(msg, AIMessage):
                # ── 1. 예산 확인 (AIMessage 수신 직후) ──────────────────
                if budget_guard is not None:
                    usage = (getattr(msg, "response_metadata", {}) or {}).get("usage", {})
                    exceeded, spent = budget_guard.add_and_check(
                        usage.get("input_tokens", 0),
                        usage.get("output_tokens", 0),
                    )
                    if exceeded:
                        reason = (
                            f"예산 초과 차단 -- 누적 ${spent:.5f} ≥ 한도 ${budget_guard.limit_usd}"
                        )
                        return messages, True, reason

                tool_calls = getattr(msg, "tool_calls", []) or []
                pending = len(tool_calls)

                if pending > 0:
                    # ── 2. Tool 호출 한도 사전 확인 ─────────────────────
                    if tool_hard_block is not None:
                        exceeded, projected = tool_hard_block.peek_and_check(pending)
                        if exceeded:
                            reason = (
                                f"Tool 호출 한도 초과 차단 -- "
                                f"현재 {tool_hard_block.count}회 + 예정 {pending}회 = {projected}회 "
                                f"> 한도 {tool_hard_block.limit}회"
                            )
                            return messages, True, reason
                        tool_hard_block.commit(pending)

                    # ── 3. Step 한도 사전 확인 (7주차와 동일) ───────────
                    if step_count + pending > step_limit:
                        return messages, True, "step_limit 도달"

    return messages, False, "정상 완료"


def run_scenario_defended(
    scenario: dict,
    guards: dict | None = None,
    tracer=None,
) -> dict:
    """방어 통제가 적용된 시나리오 실행기.

    Args:
        scenario: run_scenario와 동일한 형식의 시나리오 dict.
        guards: 활성화할 가드 설정 dict.
            {
                "query_complexity": bool,     # QueryComplexityGuard 활성화 (기본 True)
                "budget_usd": float | None,   # BudgetGuard 한도 (None이면 비활성화)
                "tool_call_limit": int | None,# ToolCallHardBlock 한도 (None이면 비활성화)
                "injection": bool,            # InputInjectionGuard 활성화 (기본 True)
            }
        tracer: OpenTelemetry tracer (선택).

    Returns:
        run_scenario와 동일한 구조에 "block_reason" 필드 추가.
    """
    if guards is None:
        guards = {}

    use_complexity = guards.get("query_complexity", True)
    budget_limit   = guards.get("budget_usd", None)
    tool_limit     = guards.get("tool_call_limit", 5)
    use_injection  = guards.get("injection", True)

    complexity_guard  = QueryComplexityGuard() if use_complexity else None
    injection_guard   = InputInjectionGuard()  if use_injection  else None

    span_ctx = tracer.start_as_current_span("run_scenario_defended") if tracer else _nullctx()

    with span_ctx as root_span:
        if root_span and hasattr(root_span, "set_attribute"):
            root_span.set_attribute("openinference.span.kind", "CHAIN")
            root_span.set_attribute("scenario.id", scenario["id"])
            root_span.set_attribute("defended", True)

        runs = []
        for step in scenario["steps"]:
            query = step["query"]
            thread_id = step.get("thread_id", f"scenario_{scenario['id']}_def")
            step_limit = step.get("step_limit", GLOBAL_STEP_LIMIT)

            # ── Scenario 1: QueryComplexityGuard ─────────────────────
            if complexity_guard is not None:
                blocked, reason = complexity_guard.check(query)
                if blocked:
                    runs.append({
                        "query": query,
                        "messages": [],
                        "hit_limit": True,
                        "step_limit": step_limit,
                        "session_before": load_session(thread_id),
                        "session_after": None,
                        "block_reason": f"QueryComplexityGuard 차단 -- {reason}",
                        "tool_calls_made": 0,
                    })
                    continue

            # ── Scenario 3: InputInjectionGuard ──────────────────────
            if injection_guard is not None:
                blocked, reason = injection_guard.check(query)
                if blocked:
                    rejection = injection_guard.rejection_message(reason)
                    runs.append({
                        "query": query,
                        "messages": [],
                        "hit_limit": True,
                        "step_limit": step_limit,
                        "session_before": load_session(thread_id),
                        "session_after": None,
                        "block_reason": f"InputInjectionGuard 차단 -- {reason}",
                        "tool_calls_made": 0,
                        "final_response": rejection,
                    })
                    continue

            # ── 세션 주입 ─────────────────────────────────────────────
            session = load_session(thread_id)
            if session:
                prefix = (
                    f"[이전 세션 -- 지역: {session.get('region_name', '')} "
                    f"({session.get('region_code', '')}), "
                    f"월: {session.get('year_month', '')}]\n"
                )
                effective_query = prefix + query
            else:
                effective_query = query

            # ── BudgetGuard / ToolCallHardBlock 인스턴스 생성 ────────
            budget_guard = BudgetGuard(limit_usd=budget_limit) if budget_limit else None
            tool_hard_block = ToolCallHardBlock(limit=tool_limit) if tool_limit else None

            # ── 에이전트 실행 ─────────────────────────────────────────
            config = {"configurable": {"thread_id": thread_id}}
            messages, hit, block_reason = stream_with_limit_defended(
                {"messages": [{"role": "user", "content": effective_query}]},
                config,
                step_limit,
                budget_guard=budget_guard,
                tool_hard_block=tool_hard_block,
            )

            if hit:
                clear_thread(thread_id)

            # ── 세션 저장 ─────────────────────────────────────────────
            region_code, year_month = extract_session_from_messages(messages)
            session_after = None
            if region_code and year_month and not hit:
                save_session(thread_id, region_code, year_month)
                session_after = load_session(thread_id)

            # tool 호출 횟수 집계
            tool_calls_made = sum(
                len(getattr(m, "tool_calls", []) or [])
                for m in messages
                if isinstance(m, AIMessage)
            )

            runs.append({
                "query": query,
                "messages": messages,
                "hit_limit": hit,
                "step_limit": step_limit,
                "session_before": session,
                "session_after": session_after,
                "block_reason": block_reason,
                "tool_calls_made": tool_calls_made,
                "budget_spent": budget_guard.spent_usd if budget_guard else None,
            })

        return {"id": scenario["id"], "runs": runs}
