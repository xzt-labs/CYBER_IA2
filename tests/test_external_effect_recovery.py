"""Crash-recovery integration test for an idempotent external service boundary."""
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from execution_ledger import ExecutionLedger
from task_contract import create_task
from task_orchestrator import reconcile_inflight_step, resume_task


class FollowupExecutor:
    provider = "recovery-test"
    model = "deterministic"

    def __init__(self):
        self.calls = []

    def execute(self, task, step):
        self.calls.append(step["id"])
        return {"status": "completed", "output": "receipt independently checked"}


class ExternalEffectRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.checkpoints = root / "checkpoints"
        self.service_db = root / "external_service.sqlite3"
        self.ledger = ExecutionLedger(root / "ledger.sqlite3")

    def test_committed_external_effect_is_recovered_after_lost_response_without_replay(self):
        task_id = "external-effect-recovery-001"
        idempotency_key = hashlib.sha256(
            f"{task_id}:submit_payment:order-001".encode("utf-8")
        ).hexdigest()
        request = {"order_id": "order-001", "amount_minor": 1250, "currency": "COP"}
        request_bytes = json.dumps(
            request, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        request_sha256 = hashlib.sha256(request_bytes).hexdigest()
        expected_response = {
            "operation_id": "sim-op-0001",
            "order_id": "order-001",
            "status": "accepted",
        }
        child = r"""
import hashlib
import json
import os
import sqlite3
import sys
from task_contract import create_task
from task_orchestrator import run_task

database, checkpoint_root, task_id, key, request_json, request_hash = sys.argv[1:]
request = json.loads(request_json)
response = {
    "operation_id": "sim-op-0001",
    "order_id": request["order_id"],
    "status": "accepted",
}
connection = sqlite3.connect(database)
connection.execute("""
    CREATE TABLE IF NOT EXISTS operations (
        idempotency_key TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        step_id TEXT NOT NULL,
        request_sha256 TEXT NOT NULL,
        response_json TEXT NOT NULL
    )
""")
connection.commit()

class SimulatedExternalService:
    def execute(self, task, step):
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT task_id, step_id, request_sha256, response_json "
            "FROM operations WHERE idempotency_key = ?", (key,)
        ).fetchone()
        if existing is None:
            connection.execute(
                "INSERT INTO operations VALUES (?, ?, ?, ?, ?)",
                (key, task_id, step["id"], request_hash,
                 json.dumps(response, sort_keys=True, separators=(",", ":"))),
            )
        elif existing[:3] != (task_id, step["id"], request_hash):
            connection.rollback()
            raise RuntimeError("Idempotency key reused with a different request.")
        connection.commit()
        # Simulate the remote service committing the effect while its response
        # is lost before the caller can persist a completed step.
        os._exit(76)

task = create_task(
    task_id,
    "Recover an idempotent external service operation after response loss",
    plan=[
        {"id": "submit_payment", "idempotency_key": key,
         "request_sha256": request_hash},
        {"id": "verify_receipt"},
    ],
)
run_task(task, SimulatedExternalService(), checkpoint_root=checkpoint_root)
"""
        crashed = subprocess.run(
            [
                sys.executable, "-c", child, str(self.service_db),
                str(self.checkpoints), task_id, idempotency_key,
                json.dumps(request), request_sha256,
            ],
            cwd=str(Path(__file__).resolve().parents[1]),
            check=False, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(crashed.returncode, 76, crashed.stderr)

        # A separate verifier process boundary reads the service's durable
        # operation record; it does not trust the crashed executor's memory.
        class ExternalServiceVerifier:
            verifier_id = "simulated-service-readonly-record-v1"

            def __call__(inner, task, step, checkpoint_sha256):
                self.assertEqual(step["id"], "submit_payment")
                self.assertEqual(step["idempotency_key"], idempotency_key)
                self.assertEqual(step["request_sha256"], request_sha256)
                connection = sqlite3.connect(
                    f"file:{self.service_db}?mode=ro", uri=True
                )
                try:
                    rows = connection.execute(
                        "SELECT idempotency_key, task_id, step_id, request_sha256, "
                        "response_json FROM operations WHERE idempotency_key = ?",
                        (idempotency_key,),
                    ).fetchall()
                    total = connection.execute(
                        "SELECT COUNT(*) FROM operations"
                    ).fetchone()[0]
                finally:
                    connection.close()
                if len(rows) != 1 or total != 1:
                    raise AssertionError("External operation record is missing or duplicated.")
                row = rows[0]
                if row[:4] != (
                    idempotency_key, task_id, "submit_payment", request_sha256
                ):
                    raise AssertionError("External operation binding does not match.")
                recovered_response = json.loads(row[4])
                if recovered_response != expected_response:
                    raise AssertionError("External service response record is invalid.")
                response_sha256 = hashlib.sha256(
                    json.dumps(
                        recovered_response, sort_keys=True, separators=(",", ":"),
                        allow_nan=False,
                    ).encode("utf-8")
                ).hexdigest()
                return {
                    "verified": True,
                    "task_id": task["task_id"],
                    "step_id": step["id"],
                    "checkpoint_sha256": checkpoint_sha256,
                    "verifier_id": inner.verifier_id,
                    "outcome": "confirmed_applied",
                    "evidence": {
                        "source": "simulated-external-service-readonly-query",
                        "idempotency_key": idempotency_key,
                        "request_sha256": request_sha256,
                        "response_sha256": response_sha256,
                        "operation_rows": total,
                    },
                    "result": {
                        "status": "completed",
                        "output": json.dumps(recovered_response, sort_keys=True),
                        "artifacts": [{
                            "type": "external_operation_receipt",
                            "operation_id": recovered_response["operation_id"],
                            "idempotency_key": idempotency_key,
                            "response_sha256": response_sha256,
                        }],
                    },
                }

        recovered = reconcile_inflight_step(
            task_id, ExternalServiceVerifier(),
            checkpoint_root=self.checkpoints, ledger=self.ledger,
        )
        self.assertEqual(recovered["completed_steps"], ["submit_payment"])
        self.assertEqual(recovered["pending_steps"], ["verify_receipt"])
        self.assertIsNone(recovered.get("inflight_step"))
        self.assertEqual(
            recovered["results"]["submit_payment"]["artifacts"][0]["operation_id"],
            "sim-op-0001",
        )

        followup = FollowupExecutor()
        final = resume_task(
            task_id, followup, checkpoint_root=self.checkpoints, ledger=self.ledger
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["completed_steps"], ["submit_payment", "verify_receipt"])
        self.assertEqual(followup.calls, ["verify_receipt"])

        with sqlite3.connect(self.service_db) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM operations").fetchone()[0], 1
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM operations WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()[0],
                1,
            )
        self.assertTrue(self.ledger.verify()["valid"])
        events = self.ledger.history(
            namespace="cyber_ia2.orchestration", limit=1000
        )
        reconciliations = [
            event for event in events
            if event["tool"] == "task_orchestrator.reconcile_inflight"
        ]
        self.assertEqual(len(reconciliations), 1)
        self.assertEqual(
            reconciliations[0]["metadata"]["verifier_id"],
            "simulated-service-readonly-record-v1",
        )


if __name__ == "__main__":
    unittest.main()
