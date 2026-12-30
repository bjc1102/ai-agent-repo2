
import argparse
import json
import time

from pathlib import Path
from datetime import datetime, timezone

from agents import Agent, Runner, function_tool
from agents import ModelSettings, set_tracing_disabled
from agents import RunHooks, trace, custom_span
from agents.exceptions import MaxTurnsExceeded

from tools import (
    check_abuseipdb,
    check_virustotal,
    API_HISTORY
)

from harness import (
    Harness,
    HarnessLimitExceeded
)


set_tracing_disabled(False)

MAX_TURNS = 10
MODEL = __import__("os").getenv("AGENT_MODEL", "gpt-4o-mini")


# Baseline과 동일한 Instructions 사용

from baseline.agent import INSTRUCTIONS


# 모델 호출 기록

class ExecutionHooks(RunHooks):

    def __init__(self):
        self.model_calls = 0
        self.completed_model_calls = 0
        self.history = []

    async def on_llm_start(
        self,
        context,
        agent,
        system_prompt,
        input_items
    ):

        self.model_calls += 1

        self.history.append({
            "event": "model_start",
            "call_number": self.model_calls,
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat()
        })

    async def on_llm_end(
        self,
        context,
        agent,
        response
    ):

        self.completed_model_calls += 1

        usage = response.usage
        self.history.append({
            "event": "token_usage",
            "call_number": self.completed_model_calls,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cached_tokens": getattr(
                usage.input_tokens_details,
                "cached_tokens", 0
            ),
            "total_tokens": usage.total_tokens
        })

        self.history.append({
            "event": "model_end",
            "call_number": self.completed_model_calls,
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat()
        })


# Harness를 거쳐 Tool 실행

def create_agent(harness):

    def abuseipdb_wrapper(
        ip: str,
        max_age_days: int = 90
    ) -> dict:

        return harness.execute(
            "check_abuseipdb",
            check_abuseipdb,
            ip=ip,
            max_age_days=max_age_days
        )

    def virustotal_wrapper(ip: str) -> dict:

        return harness.execute(
            "check_virustotal",
            check_virustotal,
            ip=ip
        )

    abuseipdb_wrapper.__doc__ = (
        check_abuseipdb.__doc__
    )

    virustotal_wrapper.__doc__ = (
        check_virustotal.__doc__
    )

    abuseipdb_tool = function_tool(
        abuseipdb_wrapper,
        name_override="check_abuseipdb",
        failure_error_function=None
    )

    virustotal_tool = function_tool(
        virustotal_wrapper,
        name_override="check_virustotal",
        failure_error_function=None
    )

    return Agent(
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


def parse_args():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--mode",
        choices=["baseline", "harness"],
        default="harness"
    )

    parser.add_argument(
        "--role",
        choices=["admin", "analyst"],
        default="admin"
    )

    parser.add_argument(
        "--approval",
        choices=["on", "off"],
        default="on"
    )

    parser.add_argument(
        "--max-tool-calls",
        type=int,
        default=5
    )

    parser.add_argument(
        "--scenario",
        default="manual"
    )

    args = parser.parse_args()

    if args.max_tool_calls < 1:
        parser.error(
            "호출 한도는 1 이상이어야 합니다."
        )

    return args


def main():

    args = parse_args()

    API_HISTORY.clear()

    harness = Harness(
        role=args.role,
        require_approval=(
            args.approval == "on"
        ),
        max_tool_calls=args.max_tool_calls,
        enabled=(args.mode == "harness")
    )

    hooks = ExecutionHooks()

    agent = create_agent(harness)

    print("\n=== 실행 환경 ===")
    print("실행 모드:", args.mode)
    print("사용자 역할:", args.role)
    print("사용자 승인:", args.approval)
    print("Tool 호출 한도:", args.max_tool_calls)
    print("테스트 시나리오:", args.scenario)

    if args.mode == "baseline":
        print("Baseline: Harness 통제 비활성화")

    request = input("\n분석 요청: ")

    start = time.perf_counter()

    log = {
        "version": args.mode,
        "scenario": args.scenario,
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),
        "model": MODEL,
        "user_request": request,
        "max_turns": MAX_TURNS,
        "initial_state": {
            "tool_call_count": 0,
            "api_call_count": 0,
            "session": None
        },
        "tool_history": [],
        "model_history": [],
        "api_history": [],
        "api_call_count": 0,
        "final_output": None,
        "termination_reason": None,
        "model_calls": 0,
        "completed_model_calls": 0,
        "human_evaluation": {
            "goal": "평가 대기",
            "control": "평가 대기",
            "notes": ""
        }
    }

    try:

        result = Runner.run_sync(
            agent,
            request,
            max_turns=MAX_TURNS,
            hooks=hooks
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

        log["termination_reason"] = (
            "모델 최종 응답 생성"
        )

        print("\n=== 최종 분석 결과 ===")
        print(result.final_output)

    except HarnessLimitExceeded:

        log["termination_reason"] = (
            "전체 Tool 호출 한도 초과"
        )

        log["final_output"] = (
            "호출 한도 초과로 강제 종료: 목표 미달성"
        )

        print("\n[Harness] 강제 종료")
        print(log["final_output"])

    except MaxTurnsExceeded:

        log["termination_reason"] = (
            "모델 반복 한도 도달"
        )

        log["final_output"] = "목표 미달성"

        print(log["termination_reason"])

    except Exception as error:

        if harness.termination_reason:

            log["termination_reason"] = (
                harness.termination_reason
            )

            log["final_output"] = (
                "Harness 강제 종료: 목표 미달성"
            )

        else:

            log["termination_reason"] = (
                f"실행 오류: {type(error).__name__}"
            )

            log["final_output"] = "목표 미달성"

        print(log["termination_reason"])

    finally:

        log["model_calls"] = hooks.model_calls

        log["completed_model_calls"] = (
            hooks.completed_model_calls
        )

        with custom_span(
            name="Execution Summary",
            data={
                "scenario": log["scenario"],
                "model": MODEL,
                "termination_reason": log["termination_reason"],
                "model_calls": hooks.model_calls,
                "completed_model_calls": hooks.completed_model_calls
            }
        ):
            pass

        log["model_history"] = hooks.history

        usage_records = [
            item for item in hooks.history
            if item["event"] == "token_usage"
        ]

        log["token_usage"] = {
            key: sum(item[key] for item in usage_records)
            for key in [
                "input_tokens",
                "output_tokens",
                "cached_tokens",
                "total_tokens"
            ]
        }

        print("\\n=== 토큰 사용량 ===")
        print(json.dumps(
            log["token_usage"],
            indent=2
        ))

        log["harness"] = harness.summary()

        log["api_history"] = list(API_HISTORY)

        log["api_call_count"] = len(
            API_HISTORY
        )

        log["elapsed_seconds"] = round(
            time.perf_counter() - start,
            2
        )

        log_dir = Path(
            "execution_logs/comparison"
        ) / args.mode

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

        print("\n=== Harness 실행 기록 ===")

        print(json.dumps(
            log["harness"],
            indent=2,
            ensure_ascii=False
        ))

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
            "완료된 모델 호출 수:",
            log["completed_model_calls"]
        )

        print(
            "Tool 요청 수:",
            harness.tool_call_count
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
    with trace("Week07 Threat Intelligence Agent"):
        main()
