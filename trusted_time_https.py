"""Strict HTTPS transports for trusted-time samples and sequence checkpoints.

This module implements the client side of a provider-neutral wire contract.
It does not provide a time authority or a durable checkpoint service. Those
must be deployed independently and pass the conformance suite.
"""
from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.request
from typing import Any, Mapping
from urllib.parse import urlsplit

from trust_infrastructure_contracts import TrustedTimeSequenceStore, TrustedTimeSampleProvider

_TIME_REQUEST_SCHEMA = "cyber-ia2-time-request-v1"
_TIME_RESPONSE_KEYS = {"sample", "source_id", "algorithm", "signature"}
_SEQUENCE_READ_SCHEMA = "cyber-ia2-sequence-read-v1"
_SEQUENCE_READ_RESULT_SCHEMA = "cyber-ia2-sequence-read-result-v1"
_SEQUENCE_CAS_SCHEMA = "cyber-ia2-sequence-cas-v1"
_SEQUENCE_CAS_RESULT_SCHEMA = "cyber-ia2-sequence-cas-result-v1"
_NAMESPACE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_BODY_BYTES = 65_536


class TrustedTimeHTTPError(RuntimeError):
    """An HTTPS trust-infrastructure request failed or violated its contract."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


class _HTTPSJSONClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 2.0,
        ssl_context: ssl.SSLContext | None = None,
    ):
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise TrustedTimeHTTPError("A credential-free HTTPS base URL is required.")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0 < timeout_seconds <= 10
        ):
            raise TrustedTimeHTTPError("HTTPS timeout must be greater than 0 and at most 10 seconds.")
        if ssl_context is None:
            context = ssl.create_default_context()
            # Some supported OpenSSL/Python builds leave this at MINIMUM_SUPPORTED.
            # Set an explicit floor without lowering a stronger system default.
            if context.minimum_version < ssl.TLSVersion.TLSv1_2:
                context.minimum_version = ssl.TLSVersion.TLSv1_2
        else:
            context = ssl_context
        if (
            not isinstance(context, ssl.SSLContext)
            or context.verify_mode != ssl.CERT_REQUIRED
            or not context.check_hostname
            or context.minimum_version < ssl.TLSVersion.TLSv1_2
        ):
            raise TrustedTimeHTTPError(
                "TLS must verify certificates and hostnames and require TLS 1.2 or newer."
            )
        self._base_url = base_url.rstrip("/")
        self._timeout = float(timeout_seconds)
        self._context = context
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            _NoRedirect(),
        )

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        body = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
        if len(body) > _MAX_BODY_BYTES:
            raise TrustedTimeHTTPError("HTTPS request body exceeds the configured limit.")
        request = urllib.request.Request(
            self._base_url + path,
            data=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Cache-Control": "no-store",
            },
            method="POST",
        )
        try:
            response = self._opener.open(request, timeout=self._timeout)
            with response:
                if getattr(response, "status", None) != 200:
                    raise TrustedTimeHTTPError("HTTPS trust service returned a non-200 response.")
                if response.geturl() != request.full_url:
                    raise TrustedTimeHTTPError("HTTPS redirects are forbidden for trust services.")
                content_type = response.headers.get("Content-Type", "")
                if content_type.split(";", 1)[0].strip().lower() != "application/json":
                    raise TrustedTimeHTTPError("HTTPS trust service must return application/json.")
                raw = response.read(_MAX_BODY_BYTES + 1)
        except urllib.error.HTTPError as error:
            if error.code == 409 and path.endswith("/checkpoint/cas"):
                return {"_cas_conflict": True}
            raise TrustedTimeHTTPError("HTTPS trust service request failed.") from error
        except TrustedTimeHTTPError:
            raise
        except Exception as error:
            # In particular, a CAS transport timeout is ambiguous and must fail closed.
            raise TrustedTimeHTTPError("HTTPS trust service transport failed.") from error
        if not isinstance(raw, bytes) or len(raw) > _MAX_BODY_BYTES:
            raise TrustedTimeHTTPError("HTTPS trust service response exceeds the configured limit.")
        try:
            value = json.loads(
                raw.decode("utf-8", errors="strict"),
                object_pairs_hook=_strict_object,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite JSON")),
            )
        except (UnicodeError, ValueError, TypeError, RecursionError) as error:
            raise TrustedTimeHTTPError("HTTPS trust service returned malformed JSON.") from error
        if not isinstance(value, dict):
            raise TrustedTimeHTTPError("HTTPS trust service response must be a JSON object.")
        return value


class HTTPSignedTimeSampleProvider:
    """Fetch a nonce-bound, authority-signed sample over verified HTTPS."""

    def __init__(
        self,
        base_url: str,
        *,
        namespace: str,
        timeout_seconds: float = 2.0,
        ssl_context: ssl.SSLContext | None = None,
    ):
        if not isinstance(namespace, str) or not _NAMESPACE.fullmatch(namespace):
            raise TrustedTimeHTTPError("Trusted-time namespace is invalid.")
        self._namespace = namespace
        self._client = _HTTPSJSONClient(
            base_url, timeout_seconds=timeout_seconds, ssl_context=ssl_context,
        )

    def __call__(self, challenge: str) -> Mapping[str, Any]:
        if not isinstance(challenge, str) or not re.fullmatch(r"[0-9a-f]{64}", challenge):
            raise TrustedTimeHTTPError("Trusted-time challenge must be 256-bit lowercase hex.")
        result = self._client.post(
            "/v1/time/sample",
            {"schema": _TIME_REQUEST_SCHEMA, "namespace": self._namespace, "challenge": challenge},
        )
        if set(result) != _TIME_RESPONSE_KEYS:
            raise TrustedTimeHTTPError("Signed time response fields are incomplete or unknown.")
        return result


class HTTPSignedTimeSequenceStore:
    """Remote CAS ledger; server-side durability and linearizability remain requirements."""

    def __init__(
        self,
        base_url: str,
        *,
        namespace: str,
        timeout_seconds: float = 2.0,
        ssl_context: ssl.SSLContext | None = None,
    ):
        if not isinstance(namespace, str) or not _NAMESPACE.fullmatch(namespace):
            raise TrustedTimeHTTPError("Trusted-time sequence namespace is invalid.")
        self._namespace = namespace
        self._client = _HTTPSJSONClient(
            base_url, timeout_seconds=timeout_seconds, ssl_context=ssl_context,
        )

    def read(self) -> Mapping[str, Any] | None:
        result = self._client.post(
            "/v1/checkpoint/read",
            {"schema": _SEQUENCE_READ_SCHEMA, "namespace": self._namespace},
        )
        if set(result) != {"schema", "namespace", "checkpoint"}:
            raise TrustedTimeHTTPError("Sequence read response fields are malformed.")
        if (
            result["schema"] != _SEQUENCE_READ_RESULT_SCHEMA
            or result["namespace"] != self._namespace
        ):
            raise TrustedTimeHTTPError("Sequence read response identity is invalid.")
        checkpoint = result["checkpoint"]
        if checkpoint is not None and not isinstance(checkpoint, Mapping):
            raise TrustedTimeHTTPError("Sequence checkpoint must be an object or null.")
        return checkpoint

    def compare_and_set(
        self,
        expected_sequence: int,
        new_sequence: int,
        utc_time: str,
        fingerprint: str,
    ) -> bool:
        if (
            isinstance(expected_sequence, bool) or not isinstance(expected_sequence, int)
            or expected_sequence < 0
            or isinstance(new_sequence, bool) or not isinstance(new_sequence, int)
            or new_sequence <= expected_sequence
            or not isinstance(utc_time, str)
            or not isinstance(fingerprint, str)
            or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
        ):
            raise TrustedTimeHTTPError("Sequence CAS arguments are malformed.")
        result = self._client.post(
            "/v1/checkpoint/cas",
            {
                "schema": _SEQUENCE_CAS_SCHEMA,
                "namespace": self._namespace,
                "expected_sequence": expected_sequence,
                "new_sequence": new_sequence,
                "utc_time": utc_time,
                "fingerprint": fingerprint,
            },
        )
        if result == {"_cas_conflict": True}:
            return False
        if set(result) != {"schema", "namespace", "accepted"}:
            raise TrustedTimeHTTPError("Sequence CAS response fields are malformed.")
        if (
            result["schema"] != _SEQUENCE_CAS_RESULT_SCHEMA
            or result["namespace"] != self._namespace
            or type(result["accepted"]) is not bool
        ):
            raise TrustedTimeHTTPError("Sequence CAS response identity or result is invalid.")
        return result["accepted"]


__all__ = [
    "HTTPSignedTimeSampleProvider",
    "HTTPSignedTimeSequenceStore",
    "TrustedTimeHTTPError",
]
