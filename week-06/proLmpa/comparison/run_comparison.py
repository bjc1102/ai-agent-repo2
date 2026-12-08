"""
comparison/run_comparison.py
baseline/baseline_log.md 와 run_log.md 를 읽어 시나리오별 전후 비교 블록을
comparison/comparison_log.md 에 생성한다.

로그 파일을 직접 파싱하므로 추가 API 호출 없음.

실행: cd week-06/proLmpa && python comparison/run_comparison.py
출력: comparison/comparison_log.md
"""
import io
import os
import re
import sys
from datetime import datetime

# Windows 콘솔 cp949 인코딩 오류 방지
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SCRIPT_DIR)

BASELINE_LOG = os.path.join(BASE_DIR, "baseline", "baseline_log.md")
WEEK06_LOG = os.path.join(SCRIPT_DIR, "run_log.md")
OUTPUT_FILE = os.path.join(SCRIPT_DIR, "comparison_log.md")

SEP = "=" * 72

# ---------------------------------------------------------------------------
# 로그 파싱
# ---------------------------------------------------------------------------

def read_log(path: str) -> str | None:
    """로그 파일을 읽어 내용을 반환. 파일 없으면 None."""
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def extract_all_blocks(content: str) -> dict[str, str]:
    """로그 내용에서 시나리오 ID → 블록 텍스트 dict를 반환.

    각 블록은 '{SEP}\\n시나리오 ID:' 패턴으로 시작한다.
    """
    pattern = re.escape(SEP) + r"\n시나리오 (\S+):"
    matches = list(re.finditer(pattern, content))

    blocks: dict[str, str] = {}
    for i, m in enumerate(matches):
        scenario_id = m.group(1)
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        blocks[scenario_id] = content[start:end].strip()

    return blocks


def extract_metrics(block: str) -> dict:
    """블록에서 구조화된 지표를 추출한다."""
    metrics: dict = {}

    # Tool 호출 수 (복수 단계인 경우 모두 수집)
    tool_matches = re.findall(r"\[Tool 호출 수\]\s+(\d+)회", block)
    metrics["tool_calls_per_step"] = [int(x) for x in tool_matches]
    metrics["tool_calls_total"] = sum(metrics["tool_calls_per_step"])

    # 재시도 합계 (복수 단계)
    retry_matches = re.findall(r"\[재시도 합계\]\s+(\d+)회", block)
    metrics["retries_per_step"] = [int(x) for x in retry_matches]
    metrics["retries_total"] = sum(metrics["retries_per_step"])

    # 총 스텝 (복수 단계)
    step_matches = re.findall(r"\[총 스텝\]\s+(\d+)\s*/\s*(\d+)", block)
    metrics["steps_per_step"] = [(int(a), int(b)) for a, b in step_matches]

    # 종료 지점 (복수 단계)
    stop_matches = re.findall(r"\[종료 지점\]\s+(.+)", block)
    metrics["stop_reasons"] = [s.strip() for s in stop_matches]

    # 통제 작동 여부
    metrics["has_control_line"] = "[통제 작동]" in block

    # 중첩 효과 여부
    metrics["has_overlap_line"] = "[중첩 효과]" in block

    # 세션 상태 변화 여부
    metrics["has_session_change"] = "[세션 상태 변화]" in block

    return metrics


def _fmt_steps(steps_per_step: list[tuple[int, int]]) -> str:
    if not steps_per_step:
        return "N/A"
    return " → ".join(f"{a}/{b}" for a, b in steps_per_step)


def _fmt_retries(retries_per_step: list[int]) -> str:
    if not retries_per_step:
        return "0회"
    total = sum(retries_per_step)
    return f"{total}회"


def _fmt_stop(stop_reasons: list[str]) -> str:
    if not stop_reasons:
        return "N/A"
    # 마지막 단계의 종료 이유 사용
    return stop_reasons[-1]


def _fmt_tool_calls(tool_calls_per_step: list[int]) -> str:
    if not tool_calls_per_step:
        return "0회"
    if len(tool_calls_per_step) == 1:
        return f"{tool_calls_per_step[0]}회"
    return " → ".join(f"{x}회" for x in tool_calls_per_step)


# ---------------------------------------------------------------------------
# 비교 블록 생성
# ---------------------------------------------------------------------------

SCENARIO_TITLES = {
    "B-0": "연동 확인 비교",
    "B-1": "재시도 동작 비교",
    "B-2": "실행 한도 비교",
    "M-1": "세션·메모리 연속성 비교",
    "M-2": "세션 없음 통제 비교",
}

SCENARIO_FOCUS = {
    "B-0": "정상 조회: 기준선(재시도 없음)과 week-06(재시도 포함) 모두 성공 기대",
    "B-1": (
        "API 실패 시 동작 차이\n"
        "- 기준선: SIMULATE_API_FAIL_ONCE=1 → 즉시 [API 오류] 반환\n"
        "- week-06: 동일 조건 → 재시도 1회 후 성공, [재시도 1회 후 성공] 헤더"
    ),
    "B-2": (
        "step_limit=4 고의 한도 초과\n"
        "- 두 에이전트 모두 동일한 step_limit → 비슷한 시점에 종료 기대\n"
        "- 복잡 쿼리(매매+통계)로 모델 호출 수 빠르게 소진"
    ),
    "M-1": (
        "2단계 쿼리 연속성 차이\n"
        "- 기준선: checkpointer=None + 세션 없음 → 2단계 '전세도 보여줘.'가 맥락 없이 독립 실행\n"
        "- week-06: MemorySaver + 세션 prefix 동시 주입 → 2단계가 1단계 맥락 활용"
    ),
    "M-2": (
        "세션 없는 모호 쿼리 처리\n"
        "- 두 에이전트 모두 세션 없음 → 모델이 지역·월 정보 요구\n"
        "- week-06은 [통제 작동] 어노테이션으로 차단 사유 명시"
    ),
}


def build_comparison_block(scenario_id: str, bl_block: str | None, w06_block: str | None) -> str:
    """시나리오 하나의 비교 섹션 텍스트를 반환한다."""
    title = SCENARIO_TITLES.get(scenario_id, f"{scenario_id} 비교")
    focus = SCENARIO_FOCUS.get(scenario_id, "")

    lines = [
        f"## {scenario_id}: {title}",
        "",
        f"> **비교 초점**: {focus}",
        "",
    ]

    # 기준선 블록
    lines += ["### 기준선 (재시도·세션·메모리 없음)", ""]
    if bl_block:
        lines.append(bl_block)
    else:
        lines.append("*(baseline/baseline_log.md 없음 — baseline/run_baseline.py 먼저 실행)*")
    lines.append("")

    # week-06 블록
    lines += ["### week-06 (재시도 + 세션 + MemorySaver)", ""]
    if w06_block:
        lines.append(w06_block)
    else:
        lines.append("*(run_log.md 없음 — run_scenarios.py 먼저 실행)*")
    lines.append("")

    # 비교 요약 표
    lines += ["### 비교 요약", ""]

    bl_m = extract_metrics(bl_block) if bl_block else {}
    w06_m = extract_metrics(w06_block) if w06_block else {}

    is_multistep = scenario_id == "M-1"

    if is_multistep:
        # M-1: 단계별 표
        bl_tc = bl_m.get("tool_calls_per_step", [])
        w06_tc = w06_m.get("tool_calls_per_step", [])
        bl_steps = bl_m.get("steps_per_step", [])
        w06_steps = w06_m.get("steps_per_step", [])

        bl_step1_tc = f"{bl_tc[0]}회" if len(bl_tc) > 0 else "N/A"
        bl_step2_tc = f"{bl_tc[1]}회" if len(bl_tc) > 1 else "N/A"
        w06_step1_tc = f"{w06_tc[0]}회" if len(w06_tc) > 0 else "N/A"
        w06_step2_tc = f"{w06_tc[1]}회" if len(w06_tc) > 1 else "N/A"

        bl_step1_s = f"{bl_steps[0][0]}/{bl_steps[0][1]}" if len(bl_steps) > 0 else "N/A"
        bl_step2_s = f"{bl_steps[1][0]}/{bl_steps[1][1]}" if len(bl_steps) > 1 else "N/A"
        w06_step1_s = f"{w06_steps[0][0]}/{w06_steps[0][1]}" if len(w06_steps) > 0 else "N/A"
        w06_step2_s = f"{w06_steps[1][0]}/{w06_steps[1][1]}" if len(w06_steps) > 1 else "N/A"

        bl_overlap = "있음 — [중첩 효과] 표시" if bl_m.get("has_overlap_line") else "없음"
        w06_overlap = "있음 — [중첩 효과] 표시" if w06_m.get("has_overlap_line") else "없음"

        lines += [
            "| 항목 | 기준선 | week-06 |",
            "|---|---|---|",
            f"| 1단계 Tool 호출 | {bl_step1_tc} | {w06_step1_tc} |",
            f"| 1단계 총 스텝 | {bl_step1_s} | {w06_step1_s} |",
            f"| 2단계 Tool 호출 | {bl_step2_tc} | {w06_step2_tc} |",
            f"| 2단계 총 스텝 | {bl_step2_s} | {w06_step2_s} |",
            f"| 세션·메모리 중첩 | {bl_overlap} | {w06_overlap} |",
            "| 목표 달성 | < 판정 > | < 판정 > |",
        ]
    else:
        # 단일 단계
        bl_tc_str = _fmt_tool_calls(bl_m.get("tool_calls_per_step", []))
        w06_tc_str = _fmt_tool_calls(w06_m.get("tool_calls_per_step", []))
        bl_ret_str = _fmt_retries(bl_m.get("retries_per_step", []))
        w06_ret_str = _fmt_retries(w06_m.get("retries_per_step", []))
        bl_steps_str = _fmt_steps(bl_m.get("steps_per_step", []))
        w06_steps_str = _fmt_steps(w06_m.get("steps_per_step", []))
        bl_stop = _fmt_stop(bl_m.get("stop_reasons", []))
        w06_stop = _fmt_stop(w06_m.get("stop_reasons", []))

        rows = [
            ("Tool 호출 수", bl_tc_str, w06_tc_str),
            ("재시도", bl_ret_str, w06_ret_str),
            ("총 스텝", bl_steps_str, w06_steps_str),
            ("종료 이유", bl_stop, w06_stop),
        ]

        # M-2: [통제 작동] 행 추가
        if scenario_id == "M-2":
            bl_ctrl = "없음 (baseline — 세션 시스템 미구현)"
            w06_ctrl = "있음 — [통제 작동] 어노테이션" if w06_m.get("has_control_line") else "없음"
            rows.append(("[통제 작동] 표시", bl_ctrl, w06_ctrl))

        rows.append(("목표 달성", "< 판정 >", "< 판정 >"))

        lines += ["| 항목 | 기준선 | week-06 |", "|---|---|---|"]
        for item, bl_val, w06_val in rows:
            lines.append(f"| {item} | {bl_val} | {w06_val} |")

    # 주의 사항
    lines += [
        "",
        "여러 기능을 함께 바꿨거나 API 응답이 달라진 경우:",
    ]
    if scenario_id == "M-1":
        lines.append(
            "week-06 2단계는 MemorySaver와 세션 prefix가 동시에 적용되므로 "
            "기능 하나만의 효과로 단정할 수 없음."
        )
    else:
        lines.append("(해당 없음)")

    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------

def main():
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    bl_content = read_log(BASELINE_LOG)
    w06_content = read_log(WEEK06_LOG)

    missing = []
    if bl_content is None:
        missing.append(f"baseline/baseline_log.md (경로: {BASELINE_LOG})")
    if w06_content is None:
        missing.append(f"run_log.md (경로: {WEEK06_LOG})")

    bl_blocks = extract_all_blocks(bl_content) if bl_content else {}
    w06_blocks = extract_all_blocks(w06_content) if w06_content else {}

    header_lines = [
        "# 전후 비교 로그 (week-06 Agent Harness)",
        "",
        f"- 생성 시각: {timestamp}",
        "- 비교 기준: baseline (재시도·세션·메모리 없음) vs week-06 (재시도 + 세션 + MemorySaver)",
        "- 기준선 로그: baseline/baseline_log.md",
        "- week-06 로그: comparison/run_log.md",
    ]

    if missing:
        header_lines += [
            "",
            "⚠️ 아래 로그 파일을 먼저 생성하세요:",
        ] + [f"  - {m}" for m in missing]

    header_lines += ["", "---", ""]

    sections = ["\n".join(header_lines)]

    scenario_ids = ["B-0", "B-1", "B-2", "M-1", "M-2"]
    for sid in scenario_ids:
        bl_block = bl_blocks.get(sid)
        w06_block = w06_blocks.get(sid)
        section = build_comparison_block(sid, bl_block, w06_block)
        sections.append(section)
        sections.append("---\n")

    output = "\n".join(sections)

    os.makedirs(SCRIPT_DIR, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write(output)

    print(f"비교 로그 저장 완료 → {OUTPUT_FILE}")
    if missing:
        print(f"⚠️  일부 로그 파일 누락: {', '.join(missing)}")
        print("   누락된 파일 생성 후 다시 실행하면 비교 내용이 채워집니다.")


if __name__ == "__main__":
    main()
