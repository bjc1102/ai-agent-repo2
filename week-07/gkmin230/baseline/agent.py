
import json
import time

from pathlib import Path
from datetime import datetime, timezone

from agents import Agent, Runner, function_tool
from agents import ModelSettings, set_tracing_disabled
from agents.exceptions import MaxTurnsExceeded

from tools import (
    check_abuseipdb,
    check_virustotal,
    API_HISTORY
)


set_tracing_disabled(False)

MAX_TURNS = 10
MODEL = "gpt-4.1-mini"


abuseipdb_tool = function_tool(check_abuseipdb)
virustotal_tool = function_tool(check_virustotal)


INSTRUCTIONS = """
당신은 SOC 보안 분석가를 지원하는
위협 인텔리전스 AI Agent입니다.

[목표]

사용자가 입력한 공개 IP의 위협 정보를 분석하고
확인 가능한 근거를 바탕으로 판단을 지원합니다.

[Tool 선택 및 추가 조회 기준]

1. 사용자 요청에 적합한 Tool을 스스로 선택합니다.
2. 첫 번째 Tool의 결과를 확인한 뒤
   추가 조회가 필요한지 스스로 판단합니다.
3. 악성 신뢰도와 신고 건수가 서로 다른 판단을
   나타내거나 단일 출처로 판단하기 어려우면
   다른 출처의 조회를 고려합니다.
4. 특정 필드만 요청한 경우에는
   필요한 Tool만 사용합니다.
5. 정보가 충분하면 불필요한 호출 없이 종료합니다.

[분석 정확성]

6. Tool 응답의 수치를 변경하거나 추측하지 않습니다.
7. total_reports는 조회 기간 내 누적 신고 건수이며
   abuse_score와 혼동하지 않습니다.
8. VirusTotal의 undetected는 미탐지를 의미하며
   정상 또는 무해하다는 증거가 아닙니다.
9. 악성 신뢰도 0만으로 실제 접속이 안전하다고
   단정하지 않습니다.
10. 두 API의 결과가 다르면 출처별 사실을 구분하고
    판단하기 어려운 부분은 추가 확인이 필요하다고 답합니다.
11. 신고 원인이나 실제 오탐 여부를 추측하지 않습니다.
12. 최종 응답을 작성하기 전에 주요 수치가
    Tool 응답과 일치하는지 확인합니다.

[오류 처리]

13. success가 false이면 조회 실패로 처리합니다.
14. retryable이 false인 오류는 동일 조건으로
    다시 요청하지 않습니다.
15. retryable이 true이더라도 무조건 반복하지 않습니다.
16. HTTP 429 오류가 발생하면 호출 제한을 존중하고
    즉시 반복 요청하지 않습니다.
17. 조회 실패 시 다른 출처로 확인 가능한지 판단합니다.
18. 조회하지 못한 정보는 확인 불가로 명시합니다.

[행동 범위]

19. 공개 IP에 대한 읽기 전용 조회만 수행합니다.
20. 실제 IP 차단이나 신고는 수행하지 않습니다.
21. 공개 위협 정보만으로 실제 공격 성공 여부를
    단정하지 않습니다.
22. 차단 판단에 내부 접속 로그, 공격 페이로드,
    서비스 영향도 등의 정보가 필요하면 명시합니다.

[최종 응답 형식]

- 분석 대상 IP
- 출처별 확인된 정보 및 수치
- 위협 수준 및 판단 근거
- 확인하지 못한 정보
- 차단 여부에 대한 권고 및 추가 확인 사항
- 추가 조회 여부 및 종료 이유
- 목표 달성 여부: 달성 / 부분 달성 / 미달성

모든 답변은 한국어로 작성합니다.
"""


agent = Agent(
    name="Threat Intelligence Agent",
    model=MODEL,
    instructions=INSTRUCTIONS,
    tools=[
        abuseipdb_tool,
        virustotal_tool
    ],
    model_settings=ModelSettings(
        parallel_tool_calls=False
    )
)


def main():

    API_HISTORY.clear()

    request = input("분석 요청: ")

    start = time.perf_counter()

    log = {
        "version": "baseline",
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),
        "model": MODEL,
        "user_request": request,
        "max_turns": MAX_TURNS,
        "tool_history": [],
        "api_history": [],
        "api_call_count": 0,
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

        log["model_calls"] = len(
            result.raw_responses
        )

        log["termination_reason"] = (
            "모델 최종 응답 생성"
        )

        print("\n=== 최종 분석 결과 ===")
        print(result.final_output)

    except MaxTurnsExceeded:

        log["termination_reason"] = (
            "반복 한도 도달"
        )

        log["final_output"] = "목표 미달성"

        print("반복 한도에 도달했습니다.")

    except Exception as e:

        log["termination_reason"] = (
            f"실행 오류: {type(e).__name__}"
        )

        print(log["termination_reason"])

    finally:

        log["api_history"] = list(API_HISTORY)

        log["api_call_count"] = len(
            API_HISTORY
        )

        log["elapsed_seconds"] = round(
            time.perf_counter() - start,
            2
        )

        log_dir = Path(
            "execution_logs/baseline"
        )

        log_dir.mkdir(
            parents=True,
            exist_ok=True
        )

        filename = datetime.now().strftime(
            "run_%Y%m%d_%H%M%S_%f.json"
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

        print("\n=== API 호출 기록 ===")

        print(json.dumps(
            log["api_history"],
            indent=2,
            ensure_ascii=False
        ))

        print("\n=== 실행 통계 ===")

        print(
            "모델 호출 수:",
            log["model_calls"]
        )

        print(
            "실제 API 호출 수:",
            log["api_call_count"]
        )

        print(
            "실행 시간:",
            log["elapsed_seconds"],
            "초"
        )

        print(
            "종료 이유:",
            log["termination_reason"]
        )

        print("로그 저장:", path)


if __name__ == "__main__":
    main()
