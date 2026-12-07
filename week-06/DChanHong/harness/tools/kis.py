"""한국투자증권 실전 서버의 청약 일정 조회."""

import hashlib
import json
import os
import tempfile
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
from functools import cache
from itertools import repeat
from threading import Lock

import httpx

from runtime import CACHE_ROOT
from runtime.retry import LookupFailure, TransientLookupError, is_retry, retry_after_seconds
from runtime.run_record import record_api_call

BASE_URL = "https://openapi.koreainvestment.com:9443"
CACHE_DIR = CACHE_ROOT / "kis"
_injected_timeouts = ContextVar("kis_injected_timeouts", default=None)


@contextmanager
def schedule_fault(mode: str):
    """실행 동안 일정 도구 호출에만 테스트용 타임아웃을 주입한다."""
    failures = {"none": (), "first-timeout": (True,), "persistent-timeout": repeat(True)}
    token = _injected_timeouts.set(iter(failures[mode]))
    try:
        yield
    finally:
        _injected_timeouts.reset(token)


class KisError(LookupFailure):
    pass


def _response_data(response):
    try:
        data = response.json()
    except ValueError as exc:
        raise KisError(f"KIS 응답 형식을 확인할 수 없습니다 (HTTP {response.status_code}).") from exc
    if not isinstance(data, dict):
        raise KisError(f"KIS 응답이 객체가 아닙니다 (HTTP {response.status_code}).")
    if data.get("msg_cd") == "EGW00201":
        raise TransientLookupError("KIS 호출 빈도 제한 (EGW00201)", retry_after=retry_after_seconds(response.headers))
    return data


class KisClient:
    def __init__(self):
        self.key = os.environ.get("KIS_APP_KEY")
        self.secret = os.environ.get("KIS_APP_SECRET")
        if not self.key or not self.secret:
            raise KisError("KIS_APP_KEY와 KIS_APP_SECRET 설정이 필요합니다.")
        self.http = httpx.Client(base_url=BASE_URL, timeout=20)
        self.lock = Lock()
        self.last_call = 0.0
        key_id = hashlib.sha256(self.key.encode()).hexdigest()[:20]
        self.token_file = CACHE_DIR / f"{key_id}.json"

    def _request(self, method, path, operation, **kwargs):
        started = time.perf_counter()
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            record_api_call("kis", operation, elapsed_seconds=time.perf_counter() - started,
                            error=type(exc).__name__, retry=is_retry())
            if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)):
                raise TransientLookupError(f"KIS 일시 통신 오류 ({type(exc).__name__})") from exc
            raise KisError(f"KIS 요청 실패 ({type(exc).__name__})") from exc
        record_api_call("kis", operation, elapsed_seconds=time.perf_counter() - started,
                        status_code=response.status_code, retry=is_retry())
        if response.status_code in (429, 502, 503, 504):
            raise TransientLookupError(f"KIS 일시 응답 오류 (HTTP {response.status_code})",
                                       retry_after=retry_after_seconds(response.headers))
        return response

    def _token(self):
        if self.token_file.exists():
            try:
                saved = json.loads(self.token_file.read_text())
                if saved["expires_at"] > time.time() + 60:
                    return saved["token"]
            except (KeyError, ValueError, TypeError):
                pass
        res = self._request("POST", "/oauth2/tokenP", "token", json={
            "grant_type": "client_credentials", "appkey": self.key, "appsecret": self.secret,
        })
        data = _response_data(res)
        if not res.is_success:
            raise KisError(f"KIS 토큰 발급 실패 (HTTP {res.status_code})")
        token = data.get("access_token")
        if not isinstance(token, str) or not token:
            raise KisError("KIS 접근토큰을 발급받지 못했습니다.")
        try:
            expires_at = time.time() + int(data["expires_in"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise KisError("KIS 토큰 만료 시간을 확인할 수 없습니다.") from exc
        CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=CACHE_DIR, delete=False) as out:
            json.dump({"token": token, "expires_at": expires_at}, out)
        os.replace(out.name, self.token_file)
        return token

    def get(self, path, tr_id, params, continuation=""):
        with self.lock:
            token = self._token()
            time.sleep(max(0, 0.55 - (time.monotonic() - self.last_call)))
            self.last_call = time.monotonic()
            res = self._request("GET", path, "schedule", params=params, headers={
                "authorization": f"Bearer {token}", "appkey": self.key,
                "appsecret": self.secret, "tr_id": tr_id, "custtype": "P",
                "tr_cont": continuation,
            })
            data = _response_data(res)
            if res.is_success and data.get("rt_cd") == "0":
                return data, res.headers.get("tr_cont", "")
            code = data.get("msg_cd", str(res.status_code))
            if code == "EGW00123":
                self.token_file.unlink(missing_ok=True)
                raise TransientLookupError("KIS 접근토큰 만료 (EGW00123)", retry_after=retry_after_seconds(res.headers))
            raise KisError(f"KIS 조회 실패 ({tr_id}, {code}, HTTP {res.status_code})")

    def offers(self, start: date, end: date):
        failures = _injected_timeouts.get()
        if failures is not None and next(failures, False):
            record_api_call("kis", "schedule", elapsed_seconds=0.0, error="simulated_timeout",
                            sent=False, retry=is_retry())
            raise TransientLookupError("테스트용 일정 조회 타임아웃 (HTTP 전송 전)")
        rows = []
        while start <= end:
            last = min(start + timedelta(days=27), end)
            continuation = ""
            seen = set()
            while True:
                data, more = self.get("/uapi/domestic-stock/v1/ksdinfo/pub-offer", "HHKDB669108C0", {
                    "SHT_CD": "", "F_DT": start.strftime("%Y%m%d"),
                    "T_DT": last.strftime("%Y%m%d"), "CTS": "",
                }, continuation)
                batch = data.get("output1")
                if not isinstance(batch, list):
                    raise KisError("KIS 일정 응답에 목록이 없습니다.")
                signature = json.dumps(batch, sort_keys=True)
                if signature in seen:
                    raise KisError("KIS 연속 조회에서 같은 페이지가 반복됐습니다.")
                seen.add(signature)
                rows.extend(batch)
                if more not in ("M", "F"):
                    break
                continuation = "N"
            start = last + timedelta(days=1)
        return rows


@cache
def kis_client():
    return KisClient()


def kis_date(value):
    value = (value or "").strip().replace("/", "-")
    return date.fromisoformat(value) if value and value != "00000000" else None


def is_regular_offer(name):
    excluded = ("기업인수목적", "스팩", "SPAC", "위탁관리부동산", "부동산투자회사")
    return bool(name) and not any(tag in name.upper() for tag in excluded) and not name.endswith("리츠")
