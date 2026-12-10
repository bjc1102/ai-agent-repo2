import os
import json
import ipaddress
import requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"), override=True)


def check_abuseipdb(ip: str, max_age_days: int = 90) -> dict:
    """공개 IP의 악성 신뢰도, 신고 이력, 국가 및 ISP를 조회한다."""

    ip = str(ipaddress.ip_address(ip))
    if not ipaddress.ip_address(ip).is_global:
        return {"error": "공개 IP만 조회할 수 있습니다."}

    response = requests.get(
        "https://api.abuseipdb.com/api/v2/check",
        headers={
            "Key": os.environ["ABUSEIPDB_API_KEY"],
            "Accept": "application/json"
        },
        params={
            "ipAddress": ip,
            "maxAgeInDays": max_age_days
        },
        timeout=15
    )

    response.raise_for_status()
    data = response.json()["data"]

    return {
        "source": "AbuseIPDB",
        "ip": ip,
        "abuse_score": data.get("abuseConfidenceScore"),
        "total_reports": data.get("totalReports"),
        "country": data.get("countryCode"),
        "isp": data.get("isp"),
        "usage_type": data.get("usageType"),
        "last_reported_at": data.get("lastReportedAt"),
        "max_age_days": max_age_days
    }


def check_virustotal(ip: str) -> dict:
    """공개 IP의 보안 업체별 탐지 통계와 네트워크 정보를 조회한다."""

    ip = str(ipaddress.ip_address(ip))
    if not ipaddress.ip_address(ip).is_global:
        return {"error": "공개 IP만 조회할 수 있습니다."}

    response = requests.get(
        f"https://www.virustotal.com/api/v3/ip_addresses/{ip}",
        headers={
            "x-apikey": os.environ["VIRUSTOTAL_API_KEY"]
        },
        timeout=15
    )

    response.raise_for_status()
    data = response.json()["data"]["attributes"]

    return {
        "source": "VirusTotal",
        "ip": ip,
        "analysis_stats": data.get("last_analysis_stats"),
        "country": data.get("country"),
        "as_owner": data.get("as_owner"),
        "asn": data.get("asn"),
        "reputation": data.get("reputation")
    }


if __name__ == "__main__":
    test_ip = "8.8.8.8"

    print("=== AbuseIPDB ===")
    print(json.dumps(
        check_abuseipdb(test_ip),
        indent=2,
        ensure_ascii=False
    ))

    print("\n=== VirusTotal ===")
    print(json.dumps(
        check_virustotal(test_ip),
        indent=2,
        ensure_ascii=False
    ))