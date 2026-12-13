"""Trusted evidence-source adapters for independent claim verification.

The model may propose a reference and claim relation, but source identity,
independence group, method and observed content are assigned by configured
adapters. Authentication re-reads the source and compares its current content.
"""
from __future__ import annotations

import hashlib
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from independent_verifier import evidence_sha256


class EvidenceSourceError(ValueError):
    """Invalid source configuration or evidence observation."""


class EvidenceSourceAdapter(Protocol):
    source_id: str
    independence_group: str
    method: str

    def observe(self, reference: str, *, relation: str = "supports") -> dict[str, Any]: ...
    def authenticate(self, evidence: dict[str, Any]) -> bool: ...


class LocalFileEvidenceSource:
    """Read-only adapter for regular UTF-8 files below one configured root."""

    method = "local_file_read"

    def __init__(self, source_id: str, independence_group: str,
                 root: str | os.PathLike[str], *, max_bytes: int = 1_000_000):
        if not isinstance(source_id, str) or not source_id.strip():
            raise EvidenceSourceError("source_id must be non-empty text.")
        if not isinstance(independence_group, str) or not independence_group.strip():
            raise EvidenceSourceError("independence_group must be non-empty text.")
        if (isinstance(max_bytes, bool) or not isinstance(max_bytes, int)
                or not 1 <= max_bytes <= 10_000_000):
            raise EvidenceSourceError("max_bytes must be between 1 and 10000000.")
        self.source_id = source_id
        self.independence_group = independence_group
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise EvidenceSourceError("Evidence root must be a directory.")
        self.max_bytes = max_bytes

    def _read(self, reference: str) -> dict[str, Any]:
        if (not isinstance(reference, str) or not reference.strip()
                or "\x00" in reference or Path(reference).is_absolute()):
            raise EvidenceSourceError("A valid relative file reference is required.")
        candidate = self.root / reference
        for parent in (candidate, *candidate.parents):
            if parent == self.root.parent:
                break
            if parent != self.root and parent.is_symlink():
                raise EvidenceSourceError("Symlinks are not accepted in evidence paths.")
            if parent == self.root:
                break
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as error:
            raise EvidenceSourceError("Evidence reference does not resolve to an existing file.") from error
        try:
            resolved.relative_to(self.root)
        except ValueError as error:
            raise EvidenceSourceError("Evidence reference escapes the configured root.") from error
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        try:
            descriptor = os.open(candidate, flags)
        except OSError as error:
            raise EvidenceSourceError("Evidence file cannot be opened safely.") from error
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > self.max_bytes:
                raise EvidenceSourceError("Evidence must be a bounded regular file.")
            chunks = []
            remaining = self.max_bytes + 1
            while remaining:
                chunk = os.read(descriptor, min(65536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
            if len(raw) > self.max_bytes:
                raise EvidenceSourceError("Evidence file exceeds configured size limit.")
        finally:
            os.close(descriptor)
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise EvidenceSourceError("Evidence file must be UTF-8 text.") from error
        return {
            "path": resolved.relative_to(self.root).as_posix(),
            "content": content,
            "file_sha256": hashlib.sha256(raw).hexdigest(),
        }

    def observe(self, reference: str, *, relation: str = "supports") -> dict[str, Any]:
        if relation not in {"supports", "contradicts"}:
            raise EvidenceSourceError("relation must be supports or contradicts.")
        content = self._read(reference)
        return {
            "source_id": self.source_id,
            "independence_group": self.independence_group,
            "method": self.method,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "reference": reference,
            "content": content,
            "sha256": evidence_sha256(content),
            "relation": relation,
        }

    def authenticate(self, evidence: dict[str, Any]) -> bool:
        if not isinstance(evidence, dict):
            return False
        if (evidence.get("source_id") != self.source_id
                or evidence.get("independence_group") != self.independence_group
                or evidence.get("method") != self.method):
            return False
        try:
            current = self._read(evidence.get("reference"))
            return evidence_sha256(current) == evidence_sha256(evidence.get("content"))
        except (EvidenceSourceError, OSError, TypeError, ValueError):
            return False


class EvidenceSourceRegistry:
    """Registry of explicitly configured source adapters."""

    def __init__(self, adapters=()):
        self._adapters: dict[str, EvidenceSourceAdapter] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: EvidenceSourceAdapter) -> None:
        source_id = getattr(adapter, "source_id", None)
        group = getattr(adapter, "independence_group", None)
        if (not isinstance(source_id, str) or not source_id.strip()
                or not isinstance(group, str) or not group.strip()
                or not callable(getattr(adapter, "observe", None))
                or not callable(getattr(adapter, "authenticate", None))):
            raise EvidenceSourceError("Adapter must expose identity, independence group, observe and authenticate.")
        if source_id in self._adapters:
            raise EvidenceSourceError("Duplicate evidence source_id.")
        self._adapters[source_id] = adapter

    @property
    def source_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

    def observe(self, source_id: str, reference: str, *,
                relation: str = "supports") -> dict[str, Any]:
        adapter = self._adapters.get(source_id)
        if adapter is None:
            raise EvidenceSourceError("Evidence source is not configured.")
        item = adapter.observe(reference, relation=relation)
        if (not isinstance(item, dict)
                or item.get("source_id") != adapter.source_id
                or item.get("independence_group") != adapter.independence_group
                or item.get("method") != adapter.method):
            raise EvidenceSourceError("Adapter returned inconsistent provenance.")
        return item

    def authenticate(self, evidence: dict[str, Any]) -> bool:
        if not isinstance(evidence, dict):
            return False
        adapter = self._adapters.get(evidence.get("source_id"))
        if adapter is None:
            return False
        if (evidence.get("independence_group") != adapter.independence_group
                or evidence.get("method") != adapter.method):
            return False
        try:
            return adapter.authenticate(dict(evidence)) is True
        except Exception:
            return False


__all__ = [
    "EvidenceSourceError", "EvidenceSourceAdapter",
    "LocalFileEvidenceSource", "EvidenceSourceRegistry",
]
