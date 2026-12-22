import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from chrome_gpt_commands import (
    CommandRejected, build_command, canonical_payload, execute_command,
    validate_command,
)


class ChromeGPTCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "workspace"
        self.root.mkdir()
        self.db = Path(self.tmp.name) / "commands.sqlite3"
        self.calls = 0

    def tearDown(self):
        self.tmp.cleanup()

    def executor(self, root):
        self.calls += 1
        return {"status": " M example.txt"}

    def test_valid_command_executes_and_persists_real_result(self):
        command = build_command("task-1", "action-1")
        result = execute_command(command, self.root, self.db, executor=self.executor)
        self.assertEqual(result["estado"], "completado")
        self.assertEqual(result["resultado"], {"status": " M example.txt"})
        self.assertFalse(result["repetida"])
        self.assertTrue(result["no_confiable"])
        self.assertEqual(self.calls, 1)

    def test_duplicate_returns_persisted_result_without_execution(self):
        command = build_command("task-1", "action-1")
        first = execute_command(command, self.root, self.db, executor=self.executor)
        second = execute_command(command, self.root, self.db, executor=self.executor)
        self.assertEqual(second["resultado"], first["resultado"])
        self.assertTrue(second["repetida"])
        self.assertEqual(self.calls, 1)

    def test_same_id_with_different_stored_hash_is_rejected(self):
        command = build_command("task-1", "action-1")
        execute_command(command, self.root, self.db, executor=self.executor)
        with sqlite3.connect(self.db) as db:
            db.execute(
                "UPDATE chrome_gpt_commands SET payload_hash=? WHERE task_id=? AND action_id=?",
                ("0" * 64, "task-1", "action-1"),
            )
        with self.assertRaises(CommandRejected):
            execute_command(command, self.root, self.db, executor=self.executor)
        self.assertEqual(self.calls, 1)

    def test_rejects_extra_fields_other_tools_and_nonempty_arguments(self):
        valid = build_command("task-1", "action-1")
        variants = []
        variants.append(dict(valid, extra=True))
        variants.append(dict(valid, accion={"herramienta": "shell.exec", "argumentos": {}}))
        variants.append(dict(valid, accion={"herramienta": "git.status", "argumentos": {"x": 1}}))
        for invalid in variants:
            with self.subTest(invalid=invalid):
                with self.assertRaises(CommandRejected):
                    validate_command(invalid)

    def test_rejects_modified_payload_and_malformed_identifiers(self):
        command = build_command("task-1", "action-1")
        changed = dict(command, disparador="NO")
        with self.assertRaises(CommandRejected):
            validate_command(changed)
        changed = build_command("../unsafe", "action-2")
        with self.assertRaises(CommandRejected):
            validate_command(changed)

    def test_canonical_hash_is_order_independent_and_matches_contract(self):
        command = build_command("task-1", "action-1")
        expected = hashlib.sha256(canonical_payload(command)).hexdigest()
        self.assertEqual(command["payload_hash"], expected)
        reordered = dict(reversed(list(command.items())))
        self.assertEqual(validate_command(reordered), reordered)

    def test_concurrent_duplicate_is_not_executed_twice(self):
        command = build_command("task-1", "action-1")
        entered = threading.Event()
        release = threading.Event()
        outcomes = []

        def slow_executor(root):
            self.calls += 1
            entered.set()
            release.wait(3)
            return {"status": "clean"}

        first = threading.Thread(target=lambda: outcomes.append(
            execute_command(command, self.root, self.db, executor=slow_executor)
        ))
        first.start()
        self.assertTrue(entered.wait(2))
        second = execute_command(command, self.root, self.db, executor=slow_executor)
        self.assertEqual(second["estado"], "in_progress")
        release.set()
        first.join(3)
        self.assertEqual(self.calls, 1)
        self.assertEqual(len(outcomes), 1)
        repeated = execute_command(command, self.root, self.db, executor=slow_executor)
        self.assertTrue(repeated["repetida"])
        self.assertEqual(self.calls, 1)

    def test_failed_execution_is_terminal_and_not_retried(self):
        command = build_command("task-1", "action-1")

        def fail(root):
            self.calls += 1
            raise RuntimeError("private detail must not be returned")

        first = execute_command(command, self.root, self.db, executor=fail)
        second = execute_command(command, self.root, self.db, executor=fail)
        self.assertEqual(first["estado"], "fallido")
        self.assertNotIn("private detail", json.dumps(first))
        self.assertEqual(second["estado"], "fallido")
        self.assertTrue(second["repetida"])
        self.assertEqual(self.calls, 1)


if __name__ == "__main__":
    unittest.main()
