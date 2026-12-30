
from datetime import datetime, timezone

from tools import API_HISTORY


class HarnessLimitExceeded(Exception):
    pass


class Harness:

    ROLE_PERMISSIONS = {
        "admin": {
            "check_abuseipdb",
            "check_virustotal"
        },
        "analyst": {
            "check_abuseipdb"
        }
    }

    def __init__(
        self,
        role="admin",
        require_approval=True,
        max_tool_calls=5,
        enabled=True
    ):

        if role not in self.ROLE_PERMISSIONS:
            raise ValueError("지원하지 않는 역할입니다.")

        if max_tool_calls < 1:
            raise ValueError("호출 한도는 1 이상이어야 합니다.")

        self.role = role
        self.require_approval = require_approval
        self.max_tool_calls = max_tool_calls
        self.enabled = enabled

        self.tool_call_count = 0
        self.history = []
        self.termination_reason = None

    def execute(self, tool_name, function, **arguments):

        self.tool_call_count += 1

        before = len(API_HISTORY)

        record = {
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),
            "tool": tool_name,
            "arguments": arguments,
            "role": self.role,
            "request_number": self.tool_call_count,
            "approval": "not_required",
            "decision": None,
            "reason": None,
            "actual_api_calls": 0,
            "result": None
        }

        self.history.append(record)

        print(
            f"\n[Harness] Tool 요청: {tool_name}"
        )

        print(
            "[Harness] 요청 횟수:",
            self.tool_call_count
        )

        try:

            # 1. 전체 Tool 호출 횟수 제한

            if (
                self.enabled
                and self.tool_call_count > self.max_tool_calls
            ):

                record["decision"] = "blocked"
                record["reason"] = "ToolCallLimitExceeded"

                self.termination_reason = (
                    "전체 Tool 호출 한도 초과"
                )

                raise HarnessLimitExceeded(
                    self.termination_reason
                )

            # 2. 역할별 접근 권한 검사

            if (
                self.enabled
                and tool_name not in
                self.ROLE_PERMISSIONS[self.role]
            ):

                record["decision"] = "blocked"
                record["reason"] = "AccessDenied"

                result = {
                    "success": False,
                    "error_type": "AccessDenied",
                    "message": "현재 역할에 조회 권한이 없습니다.",
                    "retryable": False
                }

                record["result"] = result

                print("[Harness] 접근 권한 거부")

                return result

            # 3. 사용자 승인 검사

            if self.enabled and self.require_approval:

                print("[Harness] 요청 인자:", arguments)

                approval = input(
                    "외부 API 조회를 승인하시겠습니까? (y/n): "
                ).strip().lower()

                if approval != "y":

                    record["approval"] = "denied"
                    record["decision"] = "blocked"
                    record["reason"] = "ApprovalDenied"

                    result = {
                        "success": False,
                        "error_type": "ApprovalDenied",
                        "message": "사용자가 조회를 승인하지 않았습니다.",
                        "retryable": False
                    }

                    record["result"] = result

                    print("[Harness] 사용자 승인 거부")

                    return result

                record["approval"] = "approved"

            # 4. 모든 통제 조건 통과 후 Tool 실행

            record["decision"] = "allowed"

            print("[Harness] Tool 실행 허용")

            result = function(**arguments)

            record["result"] = result

            return result

        except HarnessLimitExceeded:
            raise

        except Exception as error:

            record["reason"] = type(error).__name__

            raise

        finally:

            record["actual_api_calls"] = (
                len(API_HISTORY) - before
            )

    def summary(self):

        return {
            "enabled": self.enabled,
            "role": self.role,
            "require_approval": self.require_approval,
            "max_tool_calls": self.max_tool_calls,
            "tool_call_count": self.tool_call_count,
            "allowed_count": sum(
                item["decision"] == "allowed"
                for item in self.history
            ),
            "blocked_count": sum(
                item["decision"] == "blocked"
                for item in self.history
            ),
            "termination_reason": self.termination_reason,
            "history": self.history
        }
