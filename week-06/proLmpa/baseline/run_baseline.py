"""
baseline/run_baseline.py
기준선(week-05 스타일) 에이전트로 5개 시나리오를 실행하고
baseline/baseline_log.md를 생성한다.

baseline 에이전트: 재시도 없음, checkpointer=None (세션·메모리 없음)

실행: cd week-06/proLmpa && python baseline/run_baseline.py
출력: baseline/baseline_log.md
"""
import io
import os
import sys
import time
from datetime import datetime

# week-06/proLmpa/ 를 sys.path에 추가
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Windows 콘솔 cp949 인코딩 오류 방지
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from dotenv import load_dotenv

load_dotenv()  # .env는 week-06/proLmpa/ 에 위치

from langgraph.errors import GraphRecursionError  # noqa: E402
from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402

from comparison.run_scenarios import parse_run, format_log, GLOBAL_STEP_LIMIT  # noqa: E402
from baseline.agent import invoke_baseline, TOOL_CALL_LIMIT  # noqa: E402

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_FILE = os.path.join(SCRIPT_DIR, "baseline_log.md")

# ---------------------------------------------------------------------------
# 기준선 시나리오 정의 (week-06 SCENARIOS와 동일 쿼리)
# ---------------------------------------------------------------------------

BASELINE_SCENARIOS = [
    {
        "id": "B-0",
        "bundle": "실행 통제",
        "type": "연동 확인 / 정상 (기준선)",
        "desc": "성동구 2024년 10월 매매 정상 조회 — 재시도 없음, 목표 달성 기대",
        "query": "성동구에서 2024년 10월 아파트 매매 거래 사례를 보여줘.",
        "env_override": {},
        "step_limit": GLOBAL_STEP_LIMIT,
    },
    {
        "id": "B-1",
        "bundle": "실행 통제",
        "type": "재시도 없음 / 즉시 실패 (기준선)",
        "desc": "SIMULATE_API_FAIL_ONCE=1 — 재시도 없어 즉시 오류 반환, 목표 미달성 기대",
        "query": "성동구에서 2024년 10월 아파트 매매 거래 사례를 보여줘.",
        "env_override": {"SIMULATE_API_FAIL_ONCE": "1"},
        "step_limit": GLOBAL_STEP_LIMIT,
    },
    {
        "id": "B-2",
        "bundle": "실행 통제",
        "type": "전체 실행 한도 / 통제 (기준선)",
        "desc": "step_limit=4 — 복잡 쿼리, 한도 초과 → 목표 미달성 기대",
        "query": (
            "마포구 2024년 10월 아파트 매매 거래 사례를 찾아주고 "
            "최근 매매 시세 흐름도 알려줘."
        ),
        "env_override": {},
        "step_limit": 4,
    },
    {
        "id": "M-1",
        "bundle": "작업 맥락",
        "type": "세션 연속 없음 / 기준선",
        "desc": "bl_thread_A 1차: 마포구 10월 매매 → 2차: '전세도 보여줘' — 세션·메모리 없어 2차 쿼리 독립 실행",
        "steps": [
            {
                "step_no": 1,
                "thread_id": "bl_thread_A",
                "query": "마포구에서 2024년 10월 아파트 매매 거래 사례를 보여줘.",
            },
            {
                "step_no": 2,
                "thread_id": "bl_thread_A",
                "query": "전세도 보여줘.",
            },
        ],
        "env_override": {},
        "step_limit": GLOBAL_STEP_LIMIT,
    },
    {
        "id": "M-2",
        "bundle": "작업 맥락",
        "type": "세션 없음 / 기준선",
        "desc": "bl_thread_B: '전세도 보여줘' (세션·메모리 없음) — 모델이 지역·월 정보 요구 기대",
        "query": "전세도 보여줘.",
        "env_override": {},
        "step_limit": GLOBAL_STEP_LIMIT,
        "thread_id": "bl_thread_B",
    },
]


# ---------------------------------------------------------------------------
# 단일 시나리오 실행
# ---------------------------------------------------------------------------

def run_baseline_single(scenario: dict) -> tuple[list[dict], float]:
    """단일 쿼리 기준선 시나리오를 실행하고 (runs, elapsed)를 반환한다."""
    old_env = {}
    for k, v in scenario.get("env_override", {}).items():
        old_env[k] = os.environ.get(k)
        os.environ[k] = v

    try:
        query = scenario["query"]
        thread_id = scenario.get("thread_id")
        step_limit = scenario.get("step_limit", GLOBAL_STEP_LIMIT)
        effective_thread_id = thread_id or f"bl_harness_{scenario['id']}_{int(time.time())}"

        start = time.time()
        hit_limit = False
        messages = []

        try:
            result = invoke_baseline(query, thread_id=effective_thread_id)
            messages = result["messages"]
        except GraphRecursionError:
            hit_limit = True

        elapsed = time.time() - start

        run = parse_run(messages, hit_limit=hit_limit, step_limit=step_limit)
        run["query"] = query
        return [run], elapsed

    finally:
        for k, old_v in old_env.items():
            if old_v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old_v


# ---------------------------------------------------------------------------
# 다단계 시나리오 실행
# ---------------------------------------------------------------------------

def run_baseline_multistep(scenario: dict) -> tuple[list[dict], float]:
    """다단계 기준선 시나리오를 실행하고 (runs, elapsed)를 반환한다.

    checkpointer=None이므로 각 단계는 독립 실행 (이전 맥락 없음).
    세션 tracking도 없으므로 session_before/after는 모두 None.
    """
    step_limit = scenario.get("step_limit", GLOBAL_STEP_LIMIT)
    runs = []
    total_elapsed = 0.0

    for step in scenario["steps"]:
        query = step["query"]
        thread_id = step["thread_id"]

        start = time.time()
        hit_limit = False
        messages = []

        try:
            result = invoke_baseline(query, thread_id=thread_id)
            messages = result["messages"]
        except GraphRecursionError:
            hit_limit = True

        elapsed = time.time() - start
        total_elapsed += elapsed

        run = parse_run(messages, hit_limit=hit_limit, step_limit=step_limit)
        run["query"] = query
        # 세션·메모리 없음 — 모든 단계 독립적
        run["session_before"] = None
        run["session_after"] = None
        run["has_session_overlap"] = False
        runs.append(run)

    return runs, total_elapsed


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------

def main():
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header = "\n".join([
        "# 실행 기록 (기준선 — week-05 스타일, 재시도·세션·메모리 없음)",
        "",
        f"- 실행 시각: {timestamp}",
        f"- 모델: claude-sonnet-4-6",
        f"- Tool 호출 한도: {TOOL_CALL_LIMIT}회",
        f"- 전체 스텝 한도: {GLOBAL_STEP_LIMIT} (model + tool 합산, 재시도 없음)",
        "- 기준선 특징: _http_get_once (재시도 없음), checkpointer=None (세션·메모리 없음)",
        "",
    ])
    print(header)

    logs = [header]

    for scenario in BASELINE_SCENARIOS:
        print(f"\n{'─' * 40}")
        print(f"실행 중 → [{scenario['id']}] {scenario['type']}")
        print(f"설명: {scenario['desc']}")
        print("─" * 40)

        if "steps" in scenario:
            runs, elapsed = run_baseline_multistep(scenario)
        else:
            runs, elapsed = run_baseline_single(scenario)

        log = format_log(scenario, runs, elapsed)
        print(log)
        logs.append(log)

    output = "\n\n".join(logs)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write(output)
    print(f"\n기준선 로그 저장 완료 → {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
