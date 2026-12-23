import json
import unittest

from chrome_gpt_session import (
    CAPABILITIES, CONTRACT_VERSION, SessionContractError,
    build_session_contract, render_session_message,
)


class ChromeGPTSessionContractTests(unittest.TestCase):
    def test_supervised_requires_approval_and_disables_autonomous_execution(self):
        contract = build_session_contract("Inspect repository state", "supervised", "task-1")
        self.assertEqual(contract["protocol"], CONTRACT_VERSION)
        self.assertFalse(contract["policy"]["autonomous_execution"])
        self.assertTrue(contract["policy"]["human_approval_per_step"])
        self.assertEqual(contract["policy"]["allowed_tools"], ["git.status"])

    def test_autonomous_mode_is_opted_in_but_still_strictly_allowlisted(self):
        contract = build_session_contract("Inspect repository state", "autonomous", "task-2")
        self.assertTrue(contract["policy"]["autonomous_execution"])
        self.assertFalse(contract["policy"]["human_approval_per_step"])
        self.assertEqual(contract["policy"]["allowed_tools"], ["git.status"])
        self.assertEqual([item["name"] for item in contract["capabilities"]], ["git.status"])
        self.assertTrue(contract["policy"]["default_deny"])

    def test_capabilities_are_isolated_between_contracts(self):
        first = build_session_contract("Check status", "autonomous", "task-isolation-1")
        first["capabilities"][0]["name"] = "shell"
        first["capabilities"][0]["available_in"].append("untrusted")
        first["capabilities"][0]["arguments_schema"]["unexpected"] = True

        second = build_session_contract("Check status", "autonomous", "task-isolation-2")
        self.assertEqual(
            second["capabilities"],
            [{
                "name": "git.status",
                "arguments_schema": {},
                "effect": "read_only",
                "available_in": ["supervised", "autonomous"],
            }],
        )

    def test_contract_binds_provider_role_and_keeps_execution_in_cyber(self):
        contract = build_session_contract("Check status", "autonomous", "task-3")
        self.assertEqual(contract["provider_protocol"]["protocol"], "CYBER_MODEL_EXCHANGE_V1")
        self.assertEqual(contract["provider_protocol"]["provider"], "chatgpt-web")
        self.assertEqual(contract["provider_protocol"]["execution_owner"], "CYBER")
        self.assertEqual(contract["provider_protocol"]["native_tools"], [])
        self.assertTrue(contract["state"]["provider_is_not_execution_owner"])
        self.assertNotIn("command_protocol", contract)

    def test_rejects_unknown_modes_invalid_objectives_and_identifiers(self):
        invalid = [
            ("x", "unattended", "task-1"),
            ("x", [], "task-1"),
            ("x", {}, "task-1"),
            (" ", "supervised", "task-1"),
            ("x" * 8001, "supervised", "task-1"),
            ("x", "autonomous", "../unsafe"),
            (None, "autonomous", "task-1"),
        ]
        for objective, mode, task_id in invalid:
            with self.subTest(mode=mode, task_id=task_id):
                with self.assertRaises(SessionContractError):
                    build_session_contract(objective, mode, task_id)

    def test_live_user_input_preserves_task_identity_and_never_expands_policy(self):
        contract = build_session_contract("Inspect repository state", "autonomous", "task-live")
        self.assertEqual(contract["live_user_input"]["enabled"], True)
        self.assertTrue(contract["live_user_input"]["preserve_task_id"])
        self.assertTrue(contract["live_user_input"]["preserve_contract_and_policy"])
        self.assertFalse(contract["live_user_input"]["may_grant_capabilities"])
        self.assertTrue(contract["live_user_input"]["activation_required"])
        self.assertEqual(contract["live_user_input"]["activation_phrase"], "NEXUS-7 ACTIVAR CYBER")
        self.assertEqual(contract["live_user_input"]["instruction_prefix"], "CYBER:")
        self.assertTrue(contract["live_user_input"]["normal_messages_ignored"])
        self.assertEqual(contract["policy"]["allowed_tools"], ["git.status"])
        self.assertEqual(contract["limits"]["max_actions_per_task"], 1)
        self.assertEqual(contract["limits"]["max_tasks_per_session"], 12)

    def test_rendered_message_contains_full_contract_and_no_implicit_send(self):
        contract = build_session_contract("Check status", "autonomous", "task-4")
        message = render_session_message(contract)
        self.assertIn("CONTRATO ESTRUCTURADO", message)
        self.assertIn('"autonomous_execution": true', message)
        self.assertIn("CYBER_MODEL_EXCHANGE_V1", message)
        self.assertIn("git.status", message)
        self.assertIn("No inventes capacidades", message)
        self.assertIn("NEXUS-7 ACTIVAR CYBER", message)
        self.assertIn("comiencen con CYBER:", message)
        self.assertIn("No comiences el trabajo", message)
        self.assertNotIn("CYBER_EXECUTE_V1", message)
        self.assertNotIn("CYBER_EXEC_V1", message)


if __name__ == "__main__":
    unittest.main()
