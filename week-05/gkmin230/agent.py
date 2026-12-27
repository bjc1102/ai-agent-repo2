import json
import time
from pathlib import Path
from datetime import datetime

from agents import Agent, Runner, function_tool
from agents import ModelSettings, set_tracing_disabled
from agents.exceptions import MaxTurnsExceeded

from tools import check_abuseipdb, check_virustotal


set_tracing_disabled(True)

MAX_TURNS = 10
MODEL = "gpt-4.1-mini"


abuseipdb_tool = function_tool(check_abuseipdb)
virustotal_tool = function_tool(check_virustotal)


INSTRUCTIONS = """
당신은 SOC 보안 분석가를 지원하는
위협 인텔리전스 AI Agent입니다.

목표:
사용자가 입력한 공개 IP의 위협 정보를 분석하고
확인 가능한 근거를 바탕으로 결과를 제공합니다.

행동 지침:
1. 사용자 요청에 적합한 Tool을 스스로 선택합니다.
2. API 응답을 확인한 뒤 추가 조회가 필요한지 판단합니다.
3. 악성 점수, 신고 횟수, 탐지 통계를 종합적으로 분석합니다.
4. 정보가 충분하면 불필요한 API 호출 없이 종료합니다.
5. API로 확인할 수 없는 정보는 추측하지 않습니다.
6. 확인한 조건과 확인하지 못한 조건을 구분합니다.
7. 실제 IP 차단이나 신고는 수행하지 않습니다.
8. 동일한 조회를 불필요하게 반복하지 않습니다.
9. API 오류가 발생하면 확인 불가능한 정보로 처리합니다.

최종 응답 형식:
- 분석 대상 IP
- 확인된 정보
- 위협 수준 및 판단 근거
- 확인하지 못한 정보
- 추가 조회 여부 및 종료 이유
- 목표 달성 여부: 달성 / 부분 달성 / 미달성

모든 답변은 한국어로 작성합니다.
"""


agent = Agent(
    name="Threat Intelligence Agent",
    model=MODEL,
    instructions=INSTRUCTIONS,
    tools=[abuseipdb_tool, virustotal_tool],
    model_settings=ModelSettings(
        parallel_tool_calls=False
    )
)


def main():
    request = input("분석 요청: ")

    start = time.perf_counter()

    log = {
        "timestamp": datetime.now().isoformat(),
        "model": MODEL,
        "user_request": request,
        "max_turns": MAX_TURNS,
        "tool_history": [],
        "final_output": None,
        "termination_reason": None,
        "model_calls": None,
        "human_evaluation": "평가 대기"
    }

    try:
        result = Runner.run_sync(
            agent,
            request,
            max_turns=MAX_TURNS
        )

        for item in result.new_items:
            if item.type in [
                "tool_call_item",
                "tool_call_output_item"
            ]:
                entry = item.to_input_item()
                log["tool_history"].append(entry)

                print("\n=== Tool 실행 기록 ===")
                print(json.dumps(
                    entry,
                    indent=2,
                    ensure_ascii=False,
                    default=str
                ))

        log["final_output"] = result.final_output
        log["model_calls"] = len(result.raw_responses)
        log["termination_reason"] = "모델 최종 응답 생성"

        print("\n=== 최종 분석 결과 ===")
        print(result.final_output)

    except MaxTurnsExceeded:
        log["termination_reason"] = "반복 한도 도달"
        log["final_output"] = "목표 미달성"
        print("반복 한도에 도달했습니다.")

    except Exception as e:
        log["termination_reason"] = (
            f"실행 오류: {type(e).__name__}"
        )
        print(log["termination_reason"])

    finally:
        log["elapsed_seconds"] = round(
            time.perf_counter() - start, 2
        )

        log_dir = Path("execution_logs")
        log_dir.mkdir(exist_ok=True)

        filename = datetime.now().strftime(
            "run_%Y%m%d_%H%M%S.json"
        )

        path = log_dir / filename

        path.write_text(
            json.dumps(
                log,
                indent=2,
                ensure_ascii=False,
                default=str
            ),
            encoding="utf-8"
        )

        print("\n=== 실행 통계 ===")
        print("모델 호출 수:", log["model_calls"])
        print("실행 시간:", log["elapsed_seconds"], "초")
        print("종료 이유:", log["termination_reason"])
        print("로그 저장:", path)


if __name__ == "__main__":
    main()