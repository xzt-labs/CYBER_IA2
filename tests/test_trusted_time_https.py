"""Adversarial tests for the strict HTTPS trusted-time wire adapters."""
from __future__ import annotations

import json
import ssl
import unittest
import urllib.error

from trusted_time_https import (
    HTTPSignedTimeSampleProvider,
    HTTPSignedTimeSequenceStore,
    TrustedTimeHTTPError,
)


class FakeResponse:
    def __init__(self, value, *, status=200, content_type="application/json", url=None):
        self.raw = value if isinstance(value, bytes) else json.dumps(value).encode("utf-8")
        self.status = status
        self.headers = {"Content-Type": content_type}
        self.url = url
        self.read_limit = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        self.read_limit = limit
        return self.raw[:limit]

    def geturl(self):
        return self.url


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.request = None
        self.timeout = None

    def open(self, request, timeout):
        self.request = request
        self.timeout = timeout
        if self.error is not None:
            raise self.error
        if self.response.url is None:
            self.response.url = request.full_url
        return self.response


class HTTPSAdapterTests(unittest.TestCase):
    def test_time_provider_posts_challenge_and_checks_response_shape(self):
        envelope = {
            "sample": {"sequence": 1},
            "source_id": "authority-a",
            "algorithm": "Ed25519",
            "signature": "signature",
        }
        provider = HTTPSignedTimeSampleProvider(
            "https://time.example", namespace="cyber-ia2-prod",
        )
        opener = FakeOpener(FakeResponse(envelope))
        provider._client._opener = opener
        challenge = "ab" * 32
        self.assertEqual(provider(challenge), envelope)
        self.assertEqual(opener.timeout, 2.0)
        self.assertEqual(provider._client._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(provider._client._context.check_hostname)
        self.assertGreaterEqual(
            provider._client._context.minimum_version, ssl.TLSVersion.TLSv1_2,
        )
        self.assertEqual(opener.request.full_url, "https://time.example/v1/time/sample")
        payload = json.loads(opener.request.data)
        self.assertEqual(payload, {
            "schema": "cyber-ia2-time-request-v1",
            "namespace": "cyber-ia2-prod",
            "challenge": challenge,
        })

    def test_time_provider_rejects_wrong_response_fields_and_bad_challenge(self):
        provider = HTTPSignedTimeSampleProvider("https://time.example", namespace="test")
        provider._client._opener = FakeOpener(FakeResponse({"sample": {}}))
        with self.assertRaisesRegex(TrustedTimeHTTPError, "fields"):
            provider("cd" * 32)
        with self.assertRaisesRegex(TrustedTimeHTTPError, "challenge"):
            provider("not-a-challenge")

    def test_sequence_store_reads_only_matching_namespace_and_schema(self):
        store = HTTPSignedTimeSequenceStore("https://ledger.example", namespace="time.prod")
        checkpoint = {"sequence": 0, "utc_time": None, "fingerprint": "a" * 64}
        response = {
            "schema": "cyber-ia2-sequence-read-result-v1",
            "namespace": "time.prod",
            "checkpoint": checkpoint,
        }
        opener = FakeOpener(FakeResponse(response))
        store._client._opener = opener
        self.assertEqual(store.read(), checkpoint)
        self.assertEqual(json.loads(opener.request.data)["namespace"], "time.prod")

    def test_sequence_store_cas_requires_literal_boolean_and_namespace_match(self):
        store = HTTPSignedTimeSequenceStore("https://ledger.example", namespace="time.prod")
        response = {
            "schema": "cyber-ia2-sequence-cas-result-v1",
            "namespace": "time.prod",
            "accepted": True,
        }
        opener = FakeOpener(FakeResponse(response))
        store._client._opener = opener
        self.assertIs(store.compare_and_set(0, 1, "2026-12-18T00:00:00Z", "b" * 64), True)
        self.assertEqual(json.loads(opener.request.data)["expected_sequence"], 0)

        response["accepted"] = 1
        store._client._opener = FakeOpener(FakeResponse(response))
        with self.assertRaisesRegex(TrustedTimeHTTPError, "identity or result"):
            store.compare_and_set(1, 2, "2026-12-18T00:00:01Z", "c" * 64)

        response["accepted"] = True
        response["namespace"] = "other"
        store._client._opener = FakeOpener(FakeResponse(response))
        with self.assertRaisesRegex(TrustedTimeHTTPError, "identity or result"):
            store.compare_and_set(1, 2, "2026-12-18T00:00:01Z", "c" * 64)

    def test_cas_conflict_is_not_success(self):
        store = HTTPSignedTimeSequenceStore("https://ledger.example", namespace="time.prod")
        error = urllib.error.HTTPError(
            "https://ledger.example/v1/checkpoint/cas", 409, "conflict", {}, None,
        )
        store._client._opener = FakeOpener(error=error)
        self.assertIs(
            store.compare_and_set(0, 1, "2026-12-18T00:00:00Z", "d" * 64),
            False,
        )

    def test_ambiguous_cas_transport_failure_propagates_as_error(self):
        store = HTTPSignedTimeSequenceStore("https://ledger.example", namespace="time.prod")
        store._client._opener = FakeOpener(error=TimeoutError("response lost"))
        with self.assertRaisesRegex(TrustedTimeHTTPError, "transport failed"):
            store.compare_and_set(0, 1, "2026-12-18T00:00:00Z", "e" * 64)

    def test_rejects_non_https_urls_credentials_query_and_fragments(self):
        for url in (
            "http://time.example",
            "https://user:pass@time.example",
            "https://time.example?x=1",
            "https://time.example#fragment",
        ):
            with self.subTest(url=url), self.assertRaises(TrustedTimeHTTPError):
                HTTPSignedTimeSampleProvider(url, namespace="test")

    def test_rejects_unverified_or_old_tls_context(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        with self.assertRaisesRegex(TrustedTimeHTTPError, "TLS must verify"):
            HTTPSignedTimeSampleProvider(
                "https://time.example", namespace="test", ssl_context=context,
            )

    def test_rejects_invalid_namespace_and_timeout(self):
        for namespace in ("", "../prod", "contains space", "x" * 129):
            with self.subTest(namespace=namespace), self.assertRaises(TrustedTimeHTTPError):
                HTTPSignedTimeSequenceStore("https://ledger.example", namespace=namespace)
        with self.assertRaisesRegex(TrustedTimeHTTPError, "timeout"):
            HTTPSignedTimeSampleProvider(
                "https://time.example", namespace="test", timeout_seconds=0,
            )

    def test_rejects_redirects_and_non_json_content_type(self):
        provider = HTTPSignedTimeSampleProvider("https://time.example", namespace="test")
        provider._client._opener = FakeOpener(
            FakeResponse({}, url="https://other.example/v1/time/sample")
        )
        with self.assertRaisesRegex(TrustedTimeHTTPError, "redirects"):
            provider("ef" * 32)
        provider._client._opener = FakeOpener(FakeResponse({}, content_type="text/plain"))
        with self.assertRaisesRegex(TrustedTimeHTTPError, "application/json"):
            provider("ef" * 32)

    def test_rejects_duplicate_keys_and_oversized_response(self):
        provider = HTTPSignedTimeSampleProvider("https://time.example", namespace="test")
        provider._client._opener = FakeOpener(
            FakeResponse(b'{"sample":{},"sample":{},"source_id":"x","algorithm":"Ed25519","signature":"x"}')
        )
        with self.assertRaisesRegex(TrustedTimeHTTPError, "malformed JSON"):
            provider("01" * 32)
        provider._client._opener = FakeOpener(FakeResponse(b"x" * 65_537))
        with self.assertRaisesRegex(TrustedTimeHTTPError, "exceeds"):
            provider("01" * 32)


if __name__ == "__main__":
    unittest.main()
