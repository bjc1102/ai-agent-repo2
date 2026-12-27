"""
run_scenarios.py
5가지 시나리오를 실행하고 각 실행의 Tool 호출 순서·입력·결과,
최종 응답, 종료 지점과 이유, 모델 호출 수, 실행 시간을 기록합니다.

묶음 1 (실행 통제): B-0, B-1, B-2
묶음 2 (작업 맥락): M-1, M-2

실행: python run_scenarios.py
출력: 콘솔 출력 + run_log.md + results.md 저장
"""

import io
import json
import os
import re
import sys
import time
from datetime import datetime

# comparison/ 디렉터리를 sys.path에 추가 → 패키지로 임포트될 때도 agent/tools/session 탐색 가능
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv

# Windows 콘솔 cp949 인코딩 오류 방지
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.errors import GraphRecursionError

load_dotenv()

from agent import agent, invoke_with_session, stream_with_limit, invoke_with_session_stream, clear_thread  # noqa: E402

TOOL_CALL_LIMIT = 5
GLOBAL_STEP_LIMIT = 15  # model_calls + tool_calls + retries 합산 한도

# ---------------------------------------------------------------------------
# 시나리오 정의
# ---------------------------------------------------------------------------
# 각 시나리오는 단일 쿼리 또는 다단계(steps) 구조를 가진다.
# steps가 없으면 단일 쿼리로 처리된다.

SCENARIOS = [
    {
        "id": "B-0",
        "bundle": "실행 통제",
        "type": "연동 확인 / 정상",
        "desc": "성동구 2024년 10월 매매 정상 조회 — API 직접 호출, 목표 달성 기대",
        "query": "성동구에서 2024년 10월 아파트 매매 거래 사례를 보여줘.",
        "env_override": {},
        "step_limit": GLOBAL_STEP_LIMIT,
    },
    {
        "id": "B-1",
        "bundle": "실행 통제",
        "type": "재시도 / 정상",
        "desc": "SIMULATE_API_FAIL_ONCE=1 — 첫 번째 호출 강제 실패, 재시도 1회 후 성공 기대",
        "query": "성동구에서 2024년 10월 아파트 매매 거래 사례를 보여줘.",
        "env_override": {"SIMULATE_API_FAIL_ONCE": "1"},
        "step_limit": GLOBAL_STEP_LIMIT,
    },
    {
        "id": "B-2",
        "bundle": "실행 통제",
        "type": "전체 실행 한도 / 통제",
        "desc": "step_limit=4로 낮게 설정 — 복잡 쿼리 실행 후 한도 초과 → 목표 미달성 기대",
        "query": (
            "마포구 2024년 10월 아파트 매매 거래 사례를 찾아주고 "
            "최근 매매 시세 흐름도 알려줘."
        ),
        "env_override": {},
        "step_limit": 4,  # 의도적으로 낮게 설정
    },
    {
        "id": "M-1",
        "bundle": "작업 맥락",
        "type": "세션 연속 / 정상",
        "desc": "thread_A 1차: 마포구 10월 매매 → 세션 저장 → 2차: '전세도 보여줘' — 세션 prefix 주입 기대",
        "steps": [
            {
                "step_no": 1,
                "thread_id": "thread_A",
                "query": "마포구에서 2024년 10월 아파트 매매 거래 사례를 보여줘.",
            },
            {
                "step_no": 2,
                "thread_id": "thread_A",
                "query": "전세도 보여줘.",
            },
        ],
        "env_override": {},
        "step_limit": GLOBAL_STEP_LIMIT,
    },
    {
        "id": "M-2",
        "bundle": "작업 맥락",
        "type": "세션 없음 / 통제",
        "desc": "thread_B: '전세도 보여줘' (세션 없음) — prefix 없음, 모델이 지역·월 정보 요구 기대",
        "query": "전세도 보여줘.",
        "env_override": {},
        "step_limit": GLOBAL_STEP_LIMIT,
        "thread_id": "thread_B",
        "control": True,
    },
]


# ---------------------------------------------------------------------------
# 실행 기록 파싱
# ---------------------------------------------------------------------------

def _extract_text(content) -> str:
    """AIMessage.content가 str 또는 list(content blocks)일 수 있어 통일합니다."""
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


def parse_run(messages: list, hit_limit: bool = False, hit_step_limit: bool = False, step_limit: int = GLOBAL_STEP_LIMIT) -> dict:
    """메시지 리스트에서 Tool 호출 순서, 모델 호출 수, 최종 응답, retry 수를 추출합니다."""

    # tool_call_id → 결과 텍스트 매핑 (ToolMessage 순회)
    result_map: dict[str, str] = {}
    for msg in messages:
        if isinstance(msg, ToolMessage):
            result_map[msg.tool_call_id] = _extract_text(msg.content)

    tool_calls = []
    model_calls = 0
    total_retries = 0

    for msg in messages:
        if not isinstance(msg, AIMessage):
            continue
        model_calls += 1
        calls = getattr(msg, "tool_calls", None) or []
        for tc in calls:
            result_text = result_map.get(tc["id"], "(결과 없음)")
            tool_calls.append(
                {
                    "name": tc["name"],
                    "args": tc["args"],
                    "result": result_text,
                }
            )
            # 재시도 횟수 추출: "[재시도 N회 후 성공]" 또는 "[재시도 N회 모두 실패]"
            m = re.search(r'\[재시도 (\d+)회', result_text)
            if m:
                total_retries += int(m.group(1))

    # 최종 응답: tool_calls가 없는 마지막 AIMessage
    final_answer = ""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            calls = getattr(msg, "tool_calls", None) or []
            if not calls:
                final_answer = _extract_text(msg.content)
                break

    tool_calls_count = len(tool_calls)
    total_steps = model_calls + tool_calls_count + total_retries

    if hit_limit:
        stop_reason = "목표 미달성: 반복 한도 초과 (GraphRecursionError)"
    elif hit_step_limit:
        stop_reason = f"목표 미달성: 전체 실행 한도 도달 — Tool 실행 직전 차단 ({total_steps}/{step_limit} 스텝)"
    elif total_steps >= step_limit:
        stop_reason = f"목표 미달성: 전체 실행 한도 초과 ({total_steps}/{step_limit} 스텝)"
    else:
        stop_reason = "정상 완료 — 모델이 최종 응답 생성"

    if not final_answer:
        final_answer = "(한도 도달로 차단 — 모델이 추가 Tool 호출을 준비 중이었음)"

    return {
        "tool_calls": tool_calls,
        "model_calls": model_calls,
        "tool_calls_count": tool_calls_count,
        "total_retries": total_retries,
        "total_steps": total_steps,
        "step_limit": step_limit,
        "final_answer": final_answer,
        "stop_reason": stop_reason,
    }


# ---------------------------------------------------------------------------
# 출력 포맷
# ---------------------------------------------------------------------------

def format_log(scenario: dict, runs: list[dict], elapsed: float) -> str:
    """시나리오 실행 결과를 로그 텍스트로 포맷한다.

    runs: 단일 쿼리는 1개, 다단계 시나리오는 여러 개.
    """
    SEP = "=" * 72
    lines = [
        SEP,
        f"시나리오 {scenario['id']}: {scenario['type']}",
        f"[묶음] {scenario['bundle']}",
        f"[설명] {scenario['desc']}",
        SEP,
        "",
    ]

    for i, run in enumerate(runs):
        step_label = f"[단계 {i + 1}]" if len(runs) > 1 else "[사용자 요청]"
        query = run.get("query", "")
        lines += [
            f"{step_label}",
            query,
            "",
            f"[Tool 호출 순서 — 총 {len(run['tool_calls'])}회]",
        ]

        if run["tool_calls"]:
            for j, tc in enumerate(run["tool_calls"], 1):
                args_str = json.dumps(tc["args"], ensure_ascii=False)
                result_preview = (
                    tc["result"][:400] + " ..." if len(tc["result"]) > 400 else tc["result"]
                )
                lines += [
                    "",
                    f"  ({j}) Tool: {tc['name']}",
                    f"      입력: {args_str}",
                    f"      결과: {result_preview}",
                ]
        else:
            lines.append("  (Tool 호출 없음)")

        # 세션 상태 변화 출력 (멀티스텝 시나리오)
        session_lines = []
        sb = run.get("session_before")
        sa = run.get("session_after")
        if sb is None and sa is not None:
            session_lines.append(
                f"[세션 상태 변화]  없음 → 저장됨 "
                f"(지역: {sa['region_name']}({sa['region_code']}), 월: {sa['year_month']})"
            )
        elif sb is not None and sa is not None:
            session_lines.append(
                f"[세션 상태]  유지됨 — 지역: {sa['region_name']}({sa['region_code']}), 월: {sa['year_month']}"
            )
        if run.get("has_session_overlap"):
            session_lines.append(
                "[중첩 효과]  MemorySaver(이전 대화 히스토리) + 세션 prefix 동시 주입 → "
                "모델이 두 맥락 소스를 모두 참조함 — "
                "두 기능이 함께 작동했으므로 기능 하나만의 효과로 단정할 수 없음"
            )

        control_lines = []
        if scenario.get("control") and run["tool_calls_count"] == 0:
            control_lines = [
                "[통제 작동]  세션 없음 → 모델이 지역·월 정보 요구 (API 호출 0회)"
            ]

        lines += [
            "",
            "[최종 응답]",
            run["final_answer"],
            "",
        ] + control_lines + [
            f"[종료 지점]  {run['stop_reason']}",
            f"[모델 호출 수]  {run['model_calls']}회",
            f"[Tool 호출 수]  {run['tool_calls_count']}회",
            f"[재시도 합계]  {run['total_retries']}회",
            f"[총 스텝]  {run['total_steps']} / {run['step_limit']}",
        ] + session_lines + [""]

    lines += [
        f"[전체 실행 시간]  {elapsed:.2f}초",
        "",
        "[목표 달성 여부]  < 사람이 판정 후 기록 >",
        "[판정 근거]  < >",
    ]

    return "\n".join(lines)


def format_results_row(scenario: dict, runs: list[dict]) -> str:
    """results.md 표의 한 행을 반환한다."""
    # 마지막 단계(또는 유일한 단계)의 stop_reason 사용
    last_run = runs[-1]
    stop = last_run["stop_reason"]
    total_steps_str = " / ".join(
        f"{r['total_steps']}/{r['step_limit']}" for r in runs
    )
    retries_str = str(sum(r["total_retries"] for r in runs))
    return (
        f"| {scenario['id']} | {scenario['bundle']} | {scenario['type']} "
        f"| {total_steps_str} | {retries_str} | {stop} "
        f"| < 사람이 판정 > |"
    )


# ---------------------------------------------------------------------------
# 단일 시나리오 실행
# ---------------------------------------------------------------------------

def run_single(scenario: dict) -> tuple[list[dict], float]:
    """단일 쿼리 시나리오를 실행하고 (runs, elapsed)를 반환한다."""
    # 환경변수 임시 설정
    old_env = {}
    for k, v in scenario.get("env_override", {}).items():
        old_env[k] = os.environ.get(k)
        os.environ[k] = v

    try:
        query = scenario["query"]
        thread_id = scenario.get("thread_id")
        step_limit = scenario.get("step_limit", GLOBAL_STEP_LIMIT)

        start = time.time()
        hit_limit = False
        messages = []

        # MemorySaver가 설정된 agent는 항상 thread_id가 필요하다.
        # B-* 시나리오는 세션 연속성이 불필요하므로 실행마다 고유 ID를 부여한다.
        effective_thread_id = thread_id or f"harness_{scenario['id']}_{int(time.time())}"

        hit_step_limit = False
        try:
            if thread_id:
                # M-* 시나리오: 세션 주입 포함
                messages, hit_step_limit = invoke_with_session_stream(
                    query, thread_id=effective_thread_id, step_limit=step_limit
                )
            else:
                # B-* 시나리오: 세션 주입 없이 실행, thread_id만 configurable에 전달
                messages, hit_step_limit = stream_with_limit(
                    {"messages": [{"role": "user", "content": query}]},
                    config={
                        "configurable": {"thread_id": effective_thread_id},
                        "recursion_limit": 2 * TOOL_CALL_LIMIT + 1,
                    },
                    step_limit=step_limit,
                )
        except GraphRecursionError:
            hit_limit = True

        # 중단 시 MemorySaver 체크포인트 정리
        if hit_step_limit:
            clear_thread(effective_thread_id)

        elapsed = time.time() - start

        run = parse_run(messages, hit_limit=hit_limit, hit_step_limit=hit_step_limit, step_limit=step_limit)
        run["query"] = query
        return [run], elapsed

    finally:
        # 환경변수 복원
        for k, old_v in old_env.items():
            if old_v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old_v


def run_multistep(scenario: dict) -> tuple[list[dict], float]:
    """다단계 시나리오를 실행하고 (runs, elapsed)를 반환한다."""
    from session import load_session

    step_limit = scenario.get("step_limit", GLOBAL_STEP_LIMIT)
    runs = []
    total_elapsed = 0.0

    for i, step in enumerate(scenario["steps"]):
        query = step["query"]
        thread_id = step["thread_id"]

        # 실행 전 세션 스냅샷
        session_before = load_session(thread_id)

        start = time.time()
        hit_limit = False
        messages = []

        hit_step_limit = False
        try:
            messages, hit_step_limit = invoke_with_session_stream(
                query, thread_id=thread_id, step_limit=step_limit
            )
        except GraphRecursionError:
            hit_limit = True

        elapsed = time.time() - start
        total_elapsed += elapsed

        # 실행 후 세션 스냅샷
        session_after = load_session(thread_id)

        run = parse_run(messages, hit_limit=hit_limit, hit_step_limit=hit_step_limit, step_limit=step_limit)
        run["query"] = query
        run["session_before"] = session_before
        run["session_after"] = session_after
        # 2단계 이상이고 이전 세션이 있었으면 MemorySaver + 세션 prefix 중첩 효과 플래그
        run["has_session_overlap"] = (i > 0 and session_before is not None)
        runs.append(run)

        # 한도 초과 시 체크포인트 정리 후 다음 단계 실행 안 함
        if hit_step_limit:
            clear_thread(thread_id)
            break

    return runs, total_elapsed


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------

def main():
    import argparse
    parser = argparse.ArgumentParser(description="시나리오 실행 harness")
    parser.add_argument(
        "ids",
        nargs="*",
        metavar="ID",
        help="실행할 시나리오 ID (예: B-2 M-1). 생략 시 전체 실행.",
    )
    args = parser.parse_args()

    valid_ids = {s["id"] for s in SCENARIOS}
    if args.ids:
        unknown = [i for i in args.ids if i not in valid_ids]
        if unknown:
            parser.error(f"알 수 없는 시나리오 ID: {unknown}. 사용 가능: {sorted(valid_ids)}")
        target = [s for s in SCENARIOS if s["id"] in args.ids]
    else:
        target = SCENARIOS

    # 세션 파일 초기화 — 이전 실행 상태가 비교 결과에 영향을 주지 않도록
    _session_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "session_store.json")
    with open(_session_path, "w", encoding="utf-8") as _f:
        _f.write("{}")

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header = "\n".join([
        "# 실행 기록 (week-06 Agent Harness)",
        "",
        f"- 실행 시각: {timestamp}",
        f"- 모델: claude-sonnet-4-6",
        f"- Tool 호출 한도: {TOOL_CALL_LIMIT}회",
        f"- 전체 스텝 한도: {GLOBAL_STEP_LIMIT} (model + tool + retry 합산)",
        "",
    ])
    print(header)

    logs = [header]
    results_rows = []

    for scenario in target:
        print(f"\n{'─' * 40}")
        print(f"실행 중 → [{scenario['id']}] {scenario['type']}")
        print(f"설명: {scenario['desc']}")
        print("─" * 40)

        if "steps" in scenario:
            runs, elapsed = run_multistep(scenario)
        else:
            runs, elapsed = run_single(scenario)

        log = format_log(scenario, runs, elapsed)
        print(log)
        logs.append(log)
        results_rows.append(format_results_row(scenario, runs))

    # run_log.md 저장
    output = "\n\n".join(logs)
    _script_dir = os.path.dirname(os.path.abspath(__file__))
    log_path = os.path.join(_script_dir, "run_log.md")
    with open(log_path, "w", encoding="utf-8") as f:
        f.write(output)
    print(f"\n로그 저장 완료 → {log_path}")

    # results.md 생성
    results_md = "\n".join([
        "# 시나리오 실행 결과 (week-06 Agent Harness)",
        "",
        f"- 실행 시각: {timestamp}",
        f"- 모델: claude-sonnet-4-6",
        "",
        "## 요약 표",
        "",
        "| ID | 묶음 | 유형 | 총 스텝(실행/한도) | 재시도 | 종료 이유 | 목표 달성 |",
        "|---|---|---|---|---|---|---|",
        *results_rows,
        "",
        "## 판정 기준",
        "",
        "- **정상 완료**: `total_steps < step_limit` 이고 모델이 최종 응답 생성",
        "- **한도 초과**: `total_steps >= step_limit` → 목표 미달성",
        "- **반복 한도**: GraphRecursionError 발생 → 목표 미달성",
        "",
        "상세 Tool 호출 로그는 `run_log.md` 참조.",
    ])

    results_path = os.path.join(_script_dir, "results.md")
    with open(results_path, "w", encoding="utf-8") as f:
        f.write(results_md)
    print(f"결과 저장 완료 → {results_path}")


if __name__ == "__main__":
    main()
