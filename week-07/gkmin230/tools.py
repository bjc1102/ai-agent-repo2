
import os
import json
import time
import ipaddress
import requests

from pathlib import Path
from datetime import datetime, timezone
from dotenv import load_dotenv


load_dotenv(
    Path(__file__).with_name(".env"),
    override=True
)

API_HISTORY = []


def error_result(
    source,
    error_type,
    message,
    retryable=False,
    status_code=None
):
    return {
        "success": False,
        "source": source,
        "error_type": error_type,
        "message": message,
        "retryable": retryable,
        "status_code": status_code
    }


def validate_ip(ip, source):
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return None, error_result(
            source,
            "InvalidIP",
            "잘못된 IP 주소 형식입니다."
        )

    if not address.is_global:
        return None, error_result(
            source,
            "NonPublicIP",
            "공개 IP만 조회할 수 있습니다."
        )

    return str(address), None


def request_api(source, url, headers, params=None):
    record = {
        "source": source,
        "called_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "status_code": None,
        "elapsed_seconds": None,
        "error_type": None,
        "retryable": False
    }

    start = time.perf_counter()

    try:
        response = requests.get(
            url,
            headers=headers,
            params=params,
            timeout=15,
            allow_redirects=False
        )

        record["status_code"] = response.status_code

        if response.status_code != 200:
            code = response.status_code

            errors = {
                401: ("AuthenticationError", False),
                403: ("PermissionDenied", False),
                429: ("RateLimitExceeded", True)
            }

            error_type, retryable = errors.get(
                code,
                (
                    "ServerError" if code >= 500
                    else "HTTPError",
                    code >= 500
                )
            )

            record["error_type"] = error_type
            record["retryable"] = retryable

            return None, error_result(
                source,
                error_type,
                f"HTTP {code} 응답이 발생했습니다.",
                retryable,
                code
            )

        return response.json(), None

    except requests.exceptions.Timeout:
        record["error_type"] = "Timeout"
        record["retryable"] = True

        return None, error_result(
            source,
            "Timeout",
            "API 응답 시간이 초과되었습니다.",
            True
        )

    except requests.exceptions.JSONDecodeError:
        record["error_type"] = "InvalidResponse"

        return None, error_result(
            source,
            "InvalidResponse",
            "API 응답을 JSON으로 해석할 수 없습니다."
        )

    except requests.exceptions.ConnectionError:
        record["error_type"] = "ConnectionError"
        record["retryable"] = True

        return None, error_result(
            source,
            "ConnectionError",
            "API 연결에 실패했습니다.",
            True
        )

    except requests.exceptions.RequestException:
        record["error_type"] = "RequestError"

        return None, error_result(
            source,
            "RequestError",
            "API 요청 중 오류가 발생했습니다."
        )

    finally:
        record["elapsed_seconds"] = round(
            time.perf_counter() - start, 3
        )

        API_HISTORY.append(record)


def check_abuseipdb(
    ip: str,
    max_age_days: int = 90
) -> dict:
    """
    공개 IP의 AbuseIPDB 신고 정보를 조회한다.

    반환 필드:
    abuse_score: 악성 행위 관련 신뢰도 점수(0~100).
        0은 실제 접속이 안전하다는 증거가 아니다.
    total_reports: 지정된 조회 기간 내 누적 신고 건수.
        악성 신뢰도 점수와 별개의 값이다.
    last_reported_at: 가장 최근 신고 시각.
    max_age_days: 신고 이력 조회 기간(일).
    country: 국가 코드.
    isp: 인터넷 서비스 제공자.
    usage_type: IP 사용 유형.

    오류 발생 시 error_type과 retryable을 반환한다.
    """

    source = "AbuseIPDB"

    ip, error = validate_ip(ip, source)

    if error:
        return error

    if not 1 <= max_age_days <= 365:
        return error_result(
            source,
            "InvalidParameter",
            "조회 기간은 1~365일이어야 합니다."
        )

    api_key = os.getenv("ABUSEIPDB_API_KEY")

    if not api_key:
        return error_result(
            source,
            "MissingAPIKey",
            "API 인증키가 설정되지 않았습니다."
        )

    payload, error = request_api(
        source,
        "https://api.abuseipdb.com/api/v2/check",
        headers={
            "Key": api_key,
            "Accept": "application/json"
        },
        params={
            "ipAddress": ip,
            "maxAgeInDays": max_age_days
        }
    )

    if error:
        return error

    try:
        data = payload["data"]

        return {
            "success": True,
            "source": source,
            "ip": ip,
            "abuse_score": data.get(
                "abuseConfidenceScore"
            ),
            "total_reports": data.get(
                "totalReports"
            ),
            "country": data.get("countryCode"),
            "isp": data.get("isp"),
            "usage_type": data.get("usageType"),
            "last_reported_at": data.get(
                "lastReportedAt"
            ),
            "max_age_days": max_age_days
        }

    except (KeyError, TypeError, AttributeError):
        return error_result(
            source,
            "InvalidResponse",
            "예상한 API 응답 구조와 다릅니다."
        )


def check_virustotal(ip: str) -> dict:
    """
    공개 IP의 VirusTotal 탐지 통계와 네트워크 정보를 조회한다.

    analysis_stats의 반환 필드:
    malicious: 악성으로 분류한 보안 엔진 수.
    suspicious: 의심스럽다고 분류한 엔진 수.
    undetected: 미탐지로 분류한 엔진 수.
        정상 또는 무해하다는 의미가 아니다.
    harmless: 무해하다고 분류한 엔진 수.
    timeout: 분석 시간 초과 엔진 수.

    as_owner: 네트워크 소유 조직.
    asn: 자율 시스템 번호.
    reputation: 커뮤니티 기반 평판 점수.
    country: 국가 코드.

    오류 발생 시 error_type과 retryable을 반환한다.
    """

    source = "VirusTotal"

    ip, error = validate_ip(ip, source)

    if error:
        return error

    api_key = os.getenv("VIRUSTOTAL_API_KEY")

    if not api_key:
        return error_result(
            source,
            "MissingAPIKey",
            "API 인증키가 설정되지 않았습니다."
        )

    payload, error = request_api(
        source,
        f"https://www.virustotal.com/api/v3/ip_addresses/{ip}",
        headers={
            "x-apikey": api_key
        }
    )

    if error:
        return error

    try:
        data = payload["data"]["attributes"]

        return {
            "success": True,
            "source": source,
            "ip": ip,
            "analysis_stats": data.get(
                "last_analysis_stats"
            ),
            "country": data.get("country"),
            "as_owner": data.get("as_owner"),
            "asn": data.get("asn"),
            "reputation": data.get("reputation")
        }

    except (KeyError, TypeError, AttributeError):
        return error_result(
            source,
            "InvalidResponse",
            "예상한 API 응답 구조와 다릅니다."
        )


if __name__ == "__main__":
    print("=== AbuseIPDB ===")
    print(json.dumps(
        check_abuseipdb("8.8.8.8"),
        indent=2,
        ensure_ascii=False
    ))

    print("\n=== VirusTotal ===")
    print(json.dumps(
        check_virustotal("8.8.8.8"),
        indent=2,
        ensure_ascii=False
    ))

    print("\n=== 잘못된 IP 테스트 ===")
    print(json.dumps(
        check_abuseipdb("999.999.999.999"),
        indent=2,
        ensure_ascii=False
    ))

    print("\n=== 사설 IP 테스트 ===")
    print(json.dumps(
        check_virustotal("192.168.0.1"),
        indent=2,
        ensure_ascii=False
    ))

    print("\n=== API 호출 기록 ===")
    print(json.dumps(
        API_HISTORY,
        indent=2,
        ensure_ascii=False
    ))
