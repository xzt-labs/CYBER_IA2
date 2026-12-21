"""Bounded HTTPS retrieval of declarative Skill JSON into quarantine.

Downloaded bytes are untrusted data. This module parses JSON only; it never
imports, evaluates, extracts, installs, or executes downloaded content.
"""
from __future__ import annotations

import hashlib
import json
import math
import ssl
import urllib.error
import urllib.request
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from skill_contract import SkillContractError, validate_skill_spec
from skill_quarantine import SkillQuarantineError, SkillQuarantineStore


_DEFAULT_MAX_BYTES = 64 * 1024
_MAX_ALLOWED_BYTES = 1024 * 1024
_ALLOWED_CONTENT_TYPES = {"application/json", "text/plain"}


class ExternalSkillAcquisitionError(ValueError):
    """External source or declarative candidate failed bounded acquisition."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def _validate_source_url(source_url: Any, allowed_hosts: Iterable[str]) -> str:
    if not isinstance(source_url, str) or not source_url.strip() or len(source_url) > 1000:
        raise ExternalSkillAcquisitionError("source_url must be non-empty HTTPS URL text of at most 1000 characters.")
    if isinstance(allowed_hosts, (str, bytes)):
        raise ExternalSkillAcquisitionError("allowed_hosts must be an iterable of exact hostnames.")
    try:
        hosts = tuple(allowed_hosts)
    except TypeError as error:
        raise ExternalSkillAcquisitionError("allowed_hosts must be iterable.") from error
    if not hosts or any(
        not isinstance(host, str) or not host.strip()
        or host != host.strip() or "/" in host or ":" in host
        for host in hosts
    ):
        raise ExternalSkillAcquisitionError("allowed_hosts must contain exact bare hostnames.")
    normalized_hosts = {host.lower().rstrip(".") for host in hosts}
    if len(normalized_hosts) != len(hosts):
        raise ExternalSkillAcquisitionError("allowed_hosts must not contain duplicate hostnames.")

    value = source_url.strip()
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise ExternalSkillAcquisitionError("source_url is malformed.") from error
    hostname = parsed.hostname.lower().rstrip(".") if parsed.hostname else ""
    if (
        parsed.scheme.lower() != "https"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or port not in (None, 443)
        or hostname not in normalized_hosts
        or not parsed.path.startswith("/")
    ):
        raise ExternalSkillAcquisitionError(
            "source_url must use HTTPS on port 443, have no credentials/query/fragment, "
            "and match an explicitly allowed hostname."
        )
    return value


def _fetch_https_source(source_url: str, *, max_bytes: int, timeout_seconds: float) -> bytes:
    """Fetch one HTTPS response; environment proxies and redirects are disabled."""
    request = urllib.request.Request(
        source_url,
        headers={
            "Accept": "application/json, text/plain;q=0.9",
            "Accept-Encoding": "identity",
            "User-Agent": "CYBER-IA2-Skill-Acquirer/1",
        },
        method="GET",
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _NoRedirect(),
    )
    try:
        response = opener.open(request, timeout=timeout_seconds)
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            raise ExternalSkillAcquisitionError("External source redirects are not permitted.") from error
        raise ExternalSkillAcquisitionError(
            f"External source returned HTTP status {error.code}."
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ExternalSkillAcquisitionError("External source could not be retrieved.") from error

    try:
        with response:
            status = response.getcode()
            final_url = response.geturl()
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            declared_length = response.headers.get("Content-Length")
            if status != 200:
                raise ExternalSkillAcquisitionError("External source did not return HTTP 200.")
            if final_url != source_url:
                raise ExternalSkillAcquisitionError("External source changed URL; redirects are not permitted.")
            if content_type not in _ALLOWED_CONTENT_TYPES:
                raise ExternalSkillAcquisitionError("External source content type is not permitted.")
            if declared_length is not None:
                if not declared_length.isdigit() or int(declared_length) > max_bytes:
                    raise ExternalSkillAcquisitionError("External source exceeds the configured byte limit.")
            raw = response.read(max_bytes + 1)
    except ExternalSkillAcquisitionError:
        raise
    except (OSError, ValueError) as error:
        raise ExternalSkillAcquisitionError("External source response could not be read safely.") from error

    if not isinstance(raw, bytes) or not raw or len(raw) > max_bytes:
        raise ExternalSkillAcquisitionError("External source is empty or exceeds the configured byte limit.")
    return raw


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key.")
        result[key] = value
    return result


def _reject_json_constant(value: str):
    raise ValueError(f"Non-finite JSON number is not permitted: {value}.")


def acquire_external_skill_candidate(
    source_url: str,
    *,
    allowed_hosts: Iterable[str],
    available_tools: Iterable[str],
    store: SkillQuarantineStore,
    actor: str = "external-skill-acquisition",
    max_bytes: int = _DEFAULT_MAX_BYTES,
    timeout_seconds: float = 10.0,
    candidate_parser=None,
) -> dict[str, Any]:
    """Download a bounded JSON Skill spec and store it as acquired, never active.

    Hostnames are exact-match allowlisted by the caller. Redirects, proxy
    inheritance, non-HTTPS URLs, oversized bodies, non-JSON content, duplicate
    JSON keys, invalid Skill contracts and unavailable tools fail closed.
    """
    if not isinstance(store, SkillQuarantineStore):
        raise ExternalSkillAcquisitionError("store must be a SkillQuarantineStore.")
    url = _validate_source_url(source_url, allowed_hosts)
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= _MAX_ALLOWED_BYTES:
        raise ExternalSkillAcquisitionError("max_bytes must be between 1 and 1048576.")
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(timeout_seconds)
        or not 0 < timeout_seconds <= 30
    ):
        raise ExternalSkillAcquisitionError("timeout_seconds must be greater than 0 and at most 30.")
    if isinstance(available_tools, (str, bytes)):
        raise ExternalSkillAcquisitionError("available_tools must be an iterable of tool names.")
    try:
        tools = tuple(available_tools)
    except TypeError as error:
        raise ExternalSkillAcquisitionError("available_tools must be iterable.") from error
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 128:
        raise ExternalSkillAcquisitionError("actor must be non-empty text of at most 128 characters.")

    raw = _fetch_https_source(url, max_bytes=max_bytes, timeout_seconds=float(timeout_seconds))
    if not isinstance(raw, bytes) or not raw or len(raw) > max_bytes:
        raise ExternalSkillAcquisitionError("Fetcher returned an empty or oversized byte payload.")
    if candidate_parser is None:
        try:
            candidate = json.loads(
                raw.decode("utf-8", errors="strict"),
                object_pairs_hook=_unique_object,
                parse_constant=_reject_json_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            raise ExternalSkillAcquisitionError("External source is not strict UTF-8 JSON.") from error
    else:
        if not callable(candidate_parser):
            raise ExternalSkillAcquisitionError("candidate_parser must be trusted callable code.")
        try:
            # This is locally supplied adapter code; downloaded bytes remain data.
            candidate = candidate_parser(raw)
        except Exception as error:
            raise ExternalSkillAcquisitionError("Trusted source adapter rejected the external content.") from error
    if not isinstance(candidate, dict):
        raise ExternalSkillAcquisitionError("External source adapter must return one object representing a Skill.")

    digest = hashlib.sha256(raw).hexdigest()
    provenance = {
        "source_type": "https_source",
        "source_ref": url,
        "acquisition_method": "bounded_https_source",
        "source_sha256": digest,
    }
    try:
        checked = validate_skill_spec(candidate, available_tools=tools)
        store.propose(
            checked, provenance, available_tools=tools, actor=actor.strip()
        )
        acquired = store.transition(
            checked["id"], checked["version"], "acquired",
            actor=actor.strip(),
            evidence={
                "acquisition_method": "bounded_https_source",
                "source_sha256": digest,
            },
        )
    except (SkillContractError, SkillQuarantineError, TypeError) as error:
        raise ExternalSkillAcquisitionError(
            "External Skill candidate failed contract, tool or quarantine validation."
        ) from error

    return {
        "status": "candidate_quarantined",
        "skill_id": checked["id"],
        "version": checked["version"],
        "state": acquired["state"],
        "spec_sha256": acquired["spec_sha256"],
        "source_sha256": digest,
        "selectable": acquired["selectable"],
        "grants_permissions": acquired["grants_permissions"],
        "plan_unblocked": False,
        "activation_performed": False,
        "tool_registration_performed": False,
        "permissions_granted": False,
    }


__all__ = [
    "ExternalSkillAcquisitionError",
    "acquire_external_skill_candidate",
]
