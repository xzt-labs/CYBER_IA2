"""Signed, separately stored checkpoints for the lab-authorization ledger.

The signing key is supplied by the operator and is never generated or persisted
by this module. The anchor file must live outside the SQLite directory.
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)

_DOMAIN = b"CYBER_IA2_AUTHORIZATION_LEDGER_ANCHOR_V1\x00"
_GENESIS = "0" * 64


class LedgerAnchorError(ValueError):
    """A signed checkpoint is missing, invalid, rolled back or inconsistent."""


def _canonical(value: dict) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def _record_hash(record: dict) -> str:
    return hashlib.sha256(_canonical(record)).hexdigest()


class SignedFileLedgerAnchor:
    """Append-only signed checkpoint chain in a separate, private file.

    This detects SQLite replacement/rollback while the latest anchor remains
    intact. It does not resist an attacker able to roll back both files or
    compromise the signing key; use a remote monotonic anchor/HSM for that.
    """

    def __init__(
        self, path: str | os.PathLike,
        signing_key: Ed25519PrivateKey,
        trusted_public_key: Ed25519PublicKey,
    ):
        if not isinstance(signing_key, Ed25519PrivateKey):
            raise LedgerAnchorError("An externally provisioned Ed25519 signing key is required.")
        if not isinstance(trusted_public_key, Ed25519PublicKey):
            raise LedgerAnchorError("A trusted Ed25519 public key is required.")
        if signing_key.public_key().public_bytes_raw() != trusted_public_key.public_bytes_raw():
            raise LedgerAnchorError("Signing key does not match the trusted public key.")
        self.path = Path(os.path.abspath(os.fspath(path)))
        self.signing_key = signing_key
        self.trusted_public_key = trusted_public_key

    def _read_verified(self) -> tuple[list[dict], str]:
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return [], _GENESIS
        except OSError as error:
            raise LedgerAnchorError("Anchor metadata is unavailable.") from error
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise LedgerAnchorError("Anchor must be a regular, non-symlink file.")
        if os.name != "nt":
            if info.st_uid != os.geteuid() or info.st_nlink != 1:
                raise LedgerAnchorError("Anchor ownership or link count is unsafe.")
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise LedgerAnchorError("Anchor permissions must be private (0600).")
        records = []
        previous = _GENESIS
        expected_sequence = 1
        try:
            with self.path.open("rb") as stream:
                for raw in stream:
                    if not raw.endswith(b"\n") or len(raw) > 8192:
                        raise LedgerAnchorError("Anchor contains a partial or oversized record.")
                    record = json.loads(raw)
                    if not isinstance(record, dict) or set(record) != {
                        "payload", "signature",
                    }:
                        raise LedgerAnchorError("Anchor record envelope is malformed.")
                    payload = record["payload"]
                    if not isinstance(payload, dict) or set(payload) != {
                        "version", "checkpoint_sequence", "ledger_sequence",
                        "ledger_hash", "previous_anchor_hash",
                    }:
                        raise LedgerAnchorError("Anchor checkpoint is malformed.")
                    if (not isinstance(payload["version"], int)
                            or isinstance(payload["version"], bool) or payload["version"] != 1
                            or not isinstance(payload["checkpoint_sequence"], int)
                            or isinstance(payload["checkpoint_sequence"], bool)
                            or payload["checkpoint_sequence"] != expected_sequence
                            or isinstance(payload["ledger_sequence"], bool)
                            or not isinstance(payload["ledger_sequence"], int)
                            or payload["ledger_sequence"] < 1
                            or (records and payload["ledger_sequence"] <= records[-1]["payload"]["ledger_sequence"])
                            or not isinstance(payload["ledger_hash"], str)
                            or not re.fullmatch(r"[0-9a-f]{64}", payload["ledger_hash"])
                            or payload["previous_anchor_hash"] != previous):
                        raise LedgerAnchorError("Anchor sequence or chain is invalid.")
                    try:
                        signature = base64.b64decode(record["signature"], validate=True)
                        self.trusted_public_key.verify(
                            signature, _DOMAIN + _canonical(payload),
                        )
                    except (ValueError, InvalidSignature, TypeError) as error:
                        raise LedgerAnchorError("Anchor signature is invalid.") from error
                    previous = _record_hash(record)
                    expected_sequence += 1
                    records.append(record)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise LedgerAnchorError("Anchor is unavailable or corrupt.") from error
        try:
            empty_file = self.path.stat().st_size == 0
        except OSError as error:
            raise LedgerAnchorError("Anchor metadata is unavailable.") from error
        if not records and not empty_file:
            raise LedgerAnchorError("Anchor contains no valid checkpoints.")
        return records, previous

    def verify_matches(self, sequence: int, ledger_hash: str) -> dict:
        records, anchor_hash = self._read_verified()
        if not records:
            if sequence == 0 and ledger_hash == _GENESIS:
                return {"valid": True, "sequence": 0, "anchor_hash": _GENESIS}
            raise LedgerAnchorError("No external anchor exists for this non-empty ledger.")
        head = records[-1]["payload"]
        if head["ledger_sequence"] != sequence or head["ledger_hash"] != ledger_hash:
            raise LedgerAnchorError("SQLite ledger and external anchor disagree; operation denied.")
        return {"valid": True, "sequence": sequence, "anchor_hash": anchor_hash}

    def append(self, sequence: int, ledger_hash: str) -> dict:
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise LedgerAnchorError("Ledger sequence is invalid.")
        if not isinstance(ledger_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", ledger_hash):
            raise LedgerAnchorError("Checkpoint ledger hash is invalid.")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent = self.path.parent.lstat()
        if stat.S_ISLNK(parent.st_mode) or not stat.S_ISDIR(parent.st_mode):
            raise LedgerAnchorError("Anchor directory must be a real directory.")
        if os.name != "nt" and (
            parent.st_uid != os.geteuid() or stat.S_IMODE(parent.st_mode) & 0o077
        ):
            raise LedgerAnchorError("Anchor directory must be owned by the process user and private (0700).")
        flags = os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(self.path, flags, 0o600)
        try:
            if os.name != "nt":
                os.fchmod(descriptor, 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            records, previous = self._read_verified()
            checkpoint_sequence = len(records) + 1
            if records and sequence <= records[-1]["payload"]["ledger_sequence"]:
                raise LedgerAnchorError("Ledger sequence must advance monotonically.")
            payload = {
                "version": 1, "checkpoint_sequence": checkpoint_sequence,
                "ledger_sequence": sequence, "ledger_hash": ledger_hash,
                "previous_anchor_hash": previous,
            }
            signature = self.signing_key.sign(_DOMAIN + _canonical(payload))
            record = {
                "payload": payload,
                "signature": base64.b64encode(signature).decode("ascii"),
            }
            encoded = _canonical(record) + b"\n"
            written = os.write(descriptor, encoded)
            if written != len(encoded):
                raise LedgerAnchorError("Anchor checkpoint write was incomplete.")
            os.fsync(descriptor)
            directory_fd = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            return {"sequence": checkpoint_sequence, "ledger_sequence": sequence,
                    "anchor_hash": _record_hash(record)}
        except OSError as error:
            raise LedgerAnchorError("Could not durably append external anchor.") from error
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)


__all__ = ["LedgerAnchorError", "SignedFileLedgerAnchor"]
