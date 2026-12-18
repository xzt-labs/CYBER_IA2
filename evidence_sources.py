"""Trusted, read-only local-file evidence adapter.

This adapter authenticates the identity and current bytes of a configured file.
It does not determine whether those bytes semantically support a claim.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import stat
from datetime import datetime, timezone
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
    """Read bounded UTF-8 regular files beneath a pinned directory descriptor."""

    method = "local_file_read"

    def __init__(
        self,
        source_id: str,
        independence_group: str,
        root: str | os.PathLike[str],
        *,
        max_bytes: int = 1_000_000,
    ):
        if not isinstance(source_id, str) or not source_id.strip():
            raise EvidenceSourceError("source_id must be non-empty text.")
        if not isinstance(independence_group, str) or not independence_group.strip():
            raise EvidenceSourceError("independence_group must be non-empty text.")
        if (
            isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or not 1 <= max_bytes <= 10_000_000
        ):
            raise EvidenceSourceError("max_bytes must be between 1 and 10000000.")

        try:
            resolved_root = os.path.realpath(os.fspath(root), strict=True)
            root_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            root_flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            root_fd = os.open(resolved_root, root_flags)
        except (OSError, TypeError, ValueError) as error:
            raise EvidenceSourceError("Evidence root must be an accessible directory.") from error
        if not stat.S_ISDIR(os.fstat(root_fd).st_mode):
            os.close(root_fd)
            raise EvidenceSourceError("Evidence root must be a directory.")

        self.source_id = source_id
        self.independence_group = independence_group
        self.root = resolved_root
        self.max_bytes = max_bytes
        self._root_fd = root_fd

    def close(self) -> None:
        """Release the pinned root directory descriptor."""
        descriptor = getattr(self, "_root_fd", None)
        if descriptor is not None:
            self._root_fd = None
            os.close(descriptor)

    def __enter__(self) -> "LocalFileEvidenceSource":
        if self._root_fd is None:
            raise EvidenceSourceError("Evidence source is closed.")
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    @staticmethod
    def _path_parts(reference: str) -> list[str]:
        if (
            not isinstance(reference, str)
            or not reference
            or "\x00" in reference
            or reference.startswith("/")
        ):
            raise EvidenceSourceError("A valid relative file reference is required.")
        parts = reference.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise EvidenceSourceError("Empty, dot and traversal path components are not accepted.")
        return parts

    def _read(self, reference: str) -> dict[str, Any]:
        parts = self._path_parts(reference)
        if self._root_fd is None:
            raise EvidenceSourceError("Evidence source is closed.")

        directory_fd = os.dup(self._root_fd)
        file_fd = None
        try:
            directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            directory_flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            for component in parts[:-1]:
                next_fd = os.open(component, directory_flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = next_fd

            file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            file_flags |= getattr(os, "O_CLOEXEC", 0)
            file_fd = os.open(parts[-1], file_flags, dir_fd=directory_fd)
            before = os.fstat(file_fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size > self.max_bytes:
                raise EvidenceSourceError("Evidence must be a bounded regular file.")

            chunks: list[bytes] = []
            remaining = self.max_bytes + 1
            while remaining:
                chunk = os.read(file_fd, min(65536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
            after = os.fstat(file_fd)
            stable_before = (before.st_dev, before.st_ino, before.st_size,
                             before.st_mtime_ns, before.st_ctime_ns)
            stable_after = (after.st_dev, after.st_ino, after.st_size,
                            after.st_mtime_ns, after.st_ctime_ns)
            if len(raw) > self.max_bytes:
                raise EvidenceSourceError("Evidence file exceeds configured size limit.")
            if stable_before != stable_after or len(raw) != after.st_size:
                raise EvidenceSourceError("Evidence file changed while it was being read.")
        except EvidenceSourceError:
            raise
        except OSError as error:
            raise EvidenceSourceError("Evidence path could not be opened safely.") from error
        finally:
            if file_fd is not None:
                os.close(file_fd)
            os.close(directory_fd)

        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise EvidenceSourceError("Evidence file must contain UTF-8 text.") from error

        return {
            "path": "/".join(parts),
            "content": decoded,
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
        if (
            evidence.get("source_id") != self.source_id
            or evidence.get("independence_group") != self.independence_group
            or evidence.get("method") != self.method
        ):
            return False
        try:
            current = self._read(evidence.get("reference"))
            return hmac.compare_digest(
                evidence_sha256(current),
                evidence_sha256(evidence.get("content")),
            )
        except (EvidenceSourceError, OSError, TypeError, ValueError):
            return False


class EvidenceSourceRegistry:
    """Registry of explicitly configured evidence source adapters."""

    def __init__(self, adapters=()):
        self._adapters: dict[str, EvidenceSourceAdapter] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: EvidenceSourceAdapter) -> None:
        source_id = getattr(adapter, "source_id", None)
        group = getattr(adapter, "independence_group", None)
        method = getattr(adapter, "method", None)
        if (
            not isinstance(source_id, str) or not source_id.strip()
            or not isinstance(group, str) or not group.strip()
            or not isinstance(method, str) or not method.strip()
            or not callable(getattr(adapter, "observe", None))
            or not callable(getattr(adapter, "authenticate", None))
        ):
            raise EvidenceSourceError(
                "Adapter must expose source_id, independence_group, method, observe and authenticate."
            )
        if source_id in self._adapters:
            raise EvidenceSourceError("Duplicate evidence source_id.")
        self._adapters[source_id] = adapter

    @property
    def source_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

    def observe(self, source_id: str, reference: str, *, relation: str = "supports") -> dict[str, Any]:
        adapter = self._adapters.get(source_id)
        if adapter is None:
            raise EvidenceSourceError("Evidence source is not configured.")
        item = adapter.observe(reference, relation=relation)
        if (
            not isinstance(item, dict)
            or item.get("source_id") != adapter.source_id
            or item.get("independence_group") != adapter.independence_group
            or item.get("method") != adapter.method
        ):
            raise EvidenceSourceError("Adapter returned inconsistent provenance.")
        return item

    def authenticate(self, evidence: dict[str, Any]) -> bool:
        if not isinstance(evidence, dict):
            return False
        adapter = self._adapters.get(evidence.get("source_id"))
        if adapter is None:
            return False
        if (
            evidence.get("independence_group") != adapter.independence_group
            or evidence.get("method") != adapter.method
        ):
            return False
        try:
            return adapter.authenticate(dict(evidence)) is True
        except Exception:
            return False

    def close(self) -> None:
        """Close configured adapters that expose an explicit close method."""
        errors = []
        for adapter in self._adapters.values():
            close = getattr(adapter, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as error:
                    errors.append(type(error).__name__)
        if errors:
            raise EvidenceSourceError(
                "One or more evidence source adapters could not be closed: "
                + ", ".join(errors)
            )


__all__ = [
    "EvidenceSourceError", "EvidenceSourceAdapter",
    "LocalFileEvidenceSource", "EvidenceSourceRegistry",
]
