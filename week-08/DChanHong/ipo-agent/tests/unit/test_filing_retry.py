from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import httpx2
from openai import OpenAI

from runtime.retry import LookupFailure, TransientLookupError, retry_scope
from tools import filing_index as filing


class FilingRetryTests(TestCase):
    def setUp(self):
        self.send = Mock()
        make_http = partial(filing.EmbeddingHttpClient, transport=httpx2.MockTransport(self.send), trust_env=False)
        make_openai = partial(OpenAI, api_key="offline", base_url="https://embedding.invalid/v1")
        self.enterContext(patch.object(filing, "EmbeddingHttpClient", make_http))
        self.enterContext(patch.object(filing, "OpenAI", make_openai))
        self.record = self.enterContext(patch.object(filing, "record_api_call"))
        self.sleep = self.enterContext(patch("runtime.retry.time.sleep"))

    def test_transient_http_status_is_one_embedding_send_per_lookup_attempt(self):
        for status in (429, 502, 503, 504):
            with self.subTest(status=status):
                self.send.reset_mock()
                self.send.return_value = httpx2.Response(status, headers={"Retry-After": "4"})
                with self.assertRaises(TransientLookupError) as err:
                    filing._embed_question("질문")
                self.assertEqual(err.exception.retry_after, 4)
                self.send.assert_called_once()
                self.assertEqual(self.record.call_args.kwargs["status_code"], status)

    def test_connection_failure_and_timeout_are_retryable(self):
        for error in (httpx2.ConnectError, httpx2.ReadTimeout, httpx2.RemoteProtocolError):
            with self.subTest(error=error):
                self.send.reset_mock()
                self.send.side_effect = error("offline")
                with self.assertRaises(TransientLookupError):
                    filing._embed_question("질문")
                self.send.assert_called_once()
                self.assertEqual(self.record.call_args.kwargs["error"], error.__name__)

    def test_authentication_failure_has_no_hidden_retry(self):
        self.send.return_value = httpx2.Response(401, json={"error": {"message": "offline"}})
        with self.assertRaises(LookupFailure) as err:
            filing._embed_question("질문")
        self.assertNotIsInstance(err.exception, TransientLookupError)
        self.send.assert_called_once()

    def test_filing_retry_uses_same_input_and_marks_only_second_send_as_retry(self):
        self.send.side_effect = [
            httpx2.Response(429, headers={"Retry-After": "2"}),
            httpx2.Response(200, json={
                "object": "list", "model": filing.EMBEDDING_MODEL,
                "data": [{"object": "embedding", "index": 0, "embedding": [0.25]}],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            }),
        ]
        db = Path(self.enterContext(TemporaryDirectory()))
        (db / "chroma.sqlite3").touch()
        self.enterContext(patch.object(filing, "DB_DIR", db))
        chroma = self.enterContext(patch.object(filing.chromadb, "PersistentClient"))
        query = chroma.return_value.get_collection.return_value.query
        query.return_value = {"documents": [["합계"]], "metadatas": [[{"company": "예시기업", "page": 2}]]}
        receipt = "20260101000001"
        with retry_scope():
            result = filing._search_with_retry("call-1", receipt, "합계는?")
        sent = [call.args[0].content for call in self.send.call_args_list]
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0], sent[1])
        self.sleep.assert_called_once_with(2)
        self.assertEqual([call.kwargs["retry"] for call in self.record.call_args_list], [False, True])
        self.assertEqual(self.record.call_args.kwargs["input_tokens"], 1)
        self.assertEqual(result["evidence"], [{
            "company": "예시기업", "page": 2, "text": "합계", "source_id": filing.source_id(receipt, 2, "합계"),
        }])
        self.assertEqual(query.call_args.kwargs["where"], {"receipt_no": receipt})
