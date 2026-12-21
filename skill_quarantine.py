"""Persistent quarantine for declarative Skills; never executes or activates them."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

from skill_contract import SkillContractError, validate_skill_spec

_STATES = {"proposed", "acquired", "validated", "approved", "rejected", "disabled"}
_TRANSITIONS = {
    "proposed": {"acquired", "rejected"},
    "acquired": {"validated", "rejected"},
    "validated": {"approved", "rejected"},
    "approved": {"disabled"},
    "rejected": set(), "disabled": set(),
}
_GATES = {"contract_tests_passed", "scenario_tests_passed",
          "independent_review_passed", "security_review_passed", "provenance_recorded"}
_PROVENANCE = {"source_type", "source_ref", "acquisition_method", "source_sha256"}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class SkillQuarantineError(ValueError):
    """Invalid candidate, provenance or lifecycle transition."""


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise SkillQuarantineError("Metadata must be finite JSON data.") from error


def _check_provenance(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or set(value) != _PROVENANCE:
        raise SkillQuarantineError("Provenance requires exactly source_type, source_ref, acquisition_method and source_sha256.")
    limits = {"source_type": 40, "source_ref": 1000, "acquisition_method": 120}
    result = {}
    for key, limit in limits.items():
        item = value.get(key)
        if not isinstance(item, str) or not item.strip() or len(item) > limit:
            raise SkillQuarantineError(f"Invalid provenance field: {key}.")
        result[key] = item.strip()
    digest = value.get("source_sha256")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise SkillQuarantineError("source_sha256 must be a lowercase SHA-256 digest.")
    result["source_sha256"] = digest
    parsed = urlsplit(result["source_ref"])
    if parsed.scheme and (parsed.username is not None or parsed.password is not None):
        raise SkillQuarantineError("Source URLs must not contain embedded credentials.")
    return result


class SkillQuarantineStore:
    """SQLite quarantine; approval is recorded but never implies activation."""

    def __init__(self, database: str | Path):
        value = str(database)
        if value != ":memory:":
            path = Path(database).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            value = str(path)
        self._lock = threading.RLock()
        try:
            self._db = sqlite3.connect(value, timeout=10, isolation_level=None,
                                       check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA busy_timeout=10000")
            if value != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS candidates (
                    skill_id TEXT NOT NULL, version TEXT NOT NULL,
                    spec_json TEXT NOT NULL, spec_sha256 TEXT NOT NULL,
                    provenance_json TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN
                      ('proposed','acquired','validated','approved','rejected','disabled')),
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY(skill_id, version)
                );
                CREATE TABLE IF NOT EXISTS events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    skill_id TEXT NOT NULL, version TEXT NOT NULL,
                    from_state TEXT, to_state TEXT NOT NULL, actor TEXT NOT NULL,
                    evidence_json TEXT NOT NULL, occurred_at TEXT NOT NULL,
                    FOREIGN KEY(skill_id, version) REFERENCES candidates(skill_id, version)
                );
                CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
                BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
                BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
            """)
        except (OSError, sqlite3.Error) as error:
            raise SkillQuarantineError("Unable to initialize quarantine database.") from error

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def propose(self, spec: Any, provenance: Any, *,
                available_tools: Iterable[str], actor: str = "acquisition") -> dict:
        if isinstance(available_tools, (str, bytes)):
            raise SkillQuarantineError("available_tools must be an iterable, not a string.")
        try:
            checked = validate_skill_spec(spec, available_tools=available_tools)
        except (SkillContractError, TypeError) as error:
            raise SkillQuarantineError(str(error)) from error
        origin = _check_provenance(provenance)
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 128:
            raise SkillQuarantineError("actor must be non-empty text of at most 128 characters.")
        raw = _json(checked)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        now = self._now()
        try:
            with self._lock:
                self._db.execute("BEGIN IMMEDIATE")
                try:
                    self._db.execute(
                        "INSERT INTO candidates VALUES (?, ?, ?, ?, ?, 'proposed', ?, ?)",
                        (checked["id"], checked["version"], raw, digest, _json(origin), now, now))
                    self._db.execute(
                        "INSERT INTO events (skill_id,version,from_state,to_state,actor,evidence_json,occurred_at) VALUES (?,?,NULL,'proposed',?,'{}',?)",
                        (checked["id"], checked["version"], actor.strip(), now))
                    self._db.execute("COMMIT")
                except Exception:
                    self._db.execute("ROLLBACK")
                    raise
        except sqlite3.IntegrityError as error:
            raise SkillQuarantineError("Candidate ID and version already exist.") from error
        except sqlite3.Error as error:
            raise SkillQuarantineError("Candidate insertion failed atomically.") from error
        return self.get(checked["id"], checked["version"])

    def transition(self, skill_id: str, version: str, to_state: str, *,
                   actor: str, evidence: dict | None = None) -> dict:
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 128:
            raise SkillQuarantineError("actor must be non-empty text of at most 128 characters.")
        if to_state not in _STATES or not isinstance(evidence if evidence is not None else {}, dict):
            raise SkillQuarantineError("Invalid lifecycle state or evidence.")
        evidence = evidence or {}
        encoded = _json(evidence)
        now = self._now()
        try:
            with self._lock:
                self._db.execute("BEGIN IMMEDIATE")
                try:
                    row = self._db.execute(
                        "SELECT state FROM candidates WHERE skill_id=? AND version=?",
                        (skill_id, version)).fetchone()
                    if row is None:
                        raise SkillQuarantineError("Unknown candidate.")
                    current = row["state"]
                    if to_state not in _TRANSITIONS[current]:
                        raise SkillQuarantineError(f"Illegal lifecycle transition: {current} -> {to_state}.")
                    if to_state == "validated" and (
                        set(evidence) != _GATES or any(evidence.get(key) is not True for key in _GATES)
                    ):
                        raise SkillQuarantineError("Validation requires every explicit test, review and provenance gate.")
                    if to_state == "approved" and (
                        set(evidence) != {"operator_approved"} or evidence.get("operator_approved") is not True
                    ):
                        raise SkillQuarantineError("Approval requires explicit operator_approved=true evidence.")
                    self._db.execute(
                        "UPDATE candidates SET state=?,updated_at=? WHERE skill_id=? AND version=?",
                        (to_state, now, skill_id, version))
                    self._db.execute(
                        "INSERT INTO events (skill_id,version,from_state,to_state,actor,evidence_json,occurred_at) VALUES (?,?,?,?,?,?,?)",
                        (skill_id, version, current, to_state, actor.strip(), encoded, now))
                    self._db.execute("COMMIT")
                except Exception:
                    self._db.execute("ROLLBACK")
                    raise
        except sqlite3.Error as error:
            raise SkillQuarantineError("Lifecycle transition failed atomically.") from error
        return self.get(skill_id, version)

    def get(self, skill_id: str, version: str) -> dict:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM candidates WHERE skill_id=? AND version=?",
                (skill_id, version)).fetchone()
            if row is None:
                raise SkillQuarantineError("Unknown candidate.")
            raw = row["spec_json"]
            if hashlib.sha256(raw.encode("utf-8")).hexdigest() != row["spec_sha256"]:
                raise SkillQuarantineError("Stored candidate digest mismatch.")
            events = self._db.execute(
                "SELECT from_state,to_state,actor,evidence_json,occurred_at FROM events WHERE skill_id=? AND version=? ORDER BY event_id",
                (skill_id, version)).fetchall()
        return {
            "skill_id": row["skill_id"], "version": row["version"],
            "spec": json.loads(raw), "spec_sha256": row["spec_sha256"],
            "provenance": json.loads(row["provenance_json"]), "state": row["state"],
            "selectable": False, "grants_permissions": False,
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "events": [{"from_state": e["from_state"], "to_state": e["to_state"],
                        "actor": e["actor"], "evidence": json.loads(e["evidence_json"]),
                        "occurred_at": e["occurred_at"]} for e in events],
        }

    def list_candidates(self, *, states: Iterable[str] | None = None) -> list[dict]:
        if states is None:
            query, params = "SELECT skill_id,version FROM candidates ORDER BY skill_id,version", ()
        else:
            if isinstance(states, (str, bytes)):
                raise SkillQuarantineError("states must be an iterable.")
            selected = tuple(states)
            if not selected or any(state not in _STATES for state in selected):
                raise SkillQuarantineError("Unsupported lifecycle filter.")
            marks = ",".join("?" for _ in selected)
            query, params = f"SELECT skill_id,version FROM candidates WHERE state IN ({marks}) ORDER BY skill_id,version", selected
        with self._lock:
            rows = self._db.execute(query, params).fetchall()
        return [self.get(row["skill_id"], row["version"]) for row in rows]


__all__ = ["SkillQuarantineError", "SkillQuarantineStore"]
