import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import httpx

from runtime.retry import TransientLookupError
from tools import kis


class KisErrorTests(TestCase):
    def setUp(self):
        cache = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(kis, "CACHE_DIR", cache))
        self.enterContext(patch("tools.kis.time.sleep"))
        self.handler = Mock()
        http = self.enterContext(httpx.Client(
            base_url="https://kis.invalid", transport=httpx.MockTransport(self.handler),
        ))
        with patch.object(kis.os, "environ", {"KIS_APP_KEY": "test", "KIS_APP_SECRET": "test"}):
            with patch.object(kis.httpx, "Client", return_value=http):
                self.client = kis.KisClient()
        self.client.token_file.write_text(json.dumps({"token": "fixture", "expires_at": 4102444800}))

    def schedule(self):
        return self.client.get("/schedule", "TEST", {})

    def test_transient_http_status_before_json_decoding(self):
        for status in (429, 502, 503, 504):
            with self.subTest(status=status):
                self.handler.reset_mock()
                self.handler.return_value = httpx.Response(
                    status, headers={"Retry-After": "7"}, text="Service temporarily unavailable",
                )
                with self.assertRaises(TransientLookupError) as failure:
                    self.schedule()
                self.assertEqual(failure.exception.retry_after, 7)
                self.handler.assert_called_once()

    def test_retry_after_http_date(self):
        deadline = datetime.now(timezone.utc) + timedelta(seconds=120)
        self.handler.return_value = httpx.Response(
            429, headers={"Retry-After": format_datetime(deadline, usegmt=True)},
        )
        with self.assertRaises(TransientLookupError) as failure:
            self.schedule()
        self.assertGreater(failure.exception.retry_after, 110)
        self.assertLessEqual(failure.exception.retry_after, 120)
        self.handler.assert_called_once()

    def test_timeout_and_connection_failure_are_transient(self):
        for error_type in (httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError):
            with self.subTest(error=error_type.__name__):
                self.handler.reset_mock()
                self.handler.side_effect = error_type("offline fixture")
                with self.assertRaises(TransientLookupError):
                    self.schedule()
                self.handler.assert_called_once()

    def test_kis_rate_limit_code_is_transient(self):
        for status in (403, 500):
            with self.subTest(status=status):
                self.handler.reset_mock()
                self.handler.return_value = httpx.Response(status, json={"rt_cd": "1", "msg_cd": "EGW00201"})
                with self.assertRaises(TransientLookupError):
                    self.schedule()
                self.handler.assert_called_once()

    def test_ordinary_permission_error_is_permanent(self):
        self.handler.return_value = httpx.Response(403, json={"rt_cd": "1", "msg_cd": "DENIED"})
        with self.assertRaises(kis.KisError) as failure:
            self.schedule()
        self.assertNotIsInstance(failure.exception, TransientLookupError)
        self.assertTrue(self.client.token_file.exists())
        self.handler.assert_called_once()

    def test_token_endpoint_reports_transient_status_without_sending_schedule(self):
        self.client.token_file.unlink()
        self.handler.return_value = httpx.Response(503, headers={"Retry-After": "3"})
        with self.assertRaises(TransientLookupError) as failure:
            self.schedule()
        self.assertEqual(failure.exception.retry_after, 3)
        self.handler.assert_called_once()
        self.assertEqual(self.handler.call_args.args[0].method, "POST")
        self.assertFalse(self.client.token_file.exists())

    def test_expired_token_is_replaced_on_the_next_tool_attempt(self):
        self.handler.side_effect = [
            httpx.Response(403, json={"rt_cd": "1", "msg_cd": "EGW00123"}),
            httpx.Response(200, json={"access_token": "new-fixture", "expires_in": 3600}),
            httpx.Response(200, json={"rt_cd": "0", "output1": []}),
        ]
        with self.assertRaises(TransientLookupError):
            self.schedule()
        self.handler.assert_called_once()
        self.assertFalse(self.client.token_file.exists())

        data, _ = self.schedule()
        self.assertEqual(data["output1"], [])
        self.assertEqual([c.args[0].method for c in self.handler.call_args_list],
                         ["GET", "POST", "GET"])
