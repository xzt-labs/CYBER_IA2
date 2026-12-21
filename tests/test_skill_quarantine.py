import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from skill_contract import SKILL_SCHEMA
from skill_quarantine import SkillQuarantineError, SkillQuarantineStore


def valid_spec():
    return {
        "schema": SKILL_SCHEMA, "schema_version": 1, "id": "WEB_AUDIT",
        "version": "0.1.0", "name": "Auditoría web pasiva",
        "description": "Procedimiento de revisión documental.",
        "objective": "Evaluar un objetivo dentro del alcance autorizado.",
        "inputs": ["objetivo", "alcance", "restricciones"],
        "steps": ["Validar alcance.", "Reunir evidencia.", "Verificar hallazgos."],
        "outputs": ["informe"], "acceptance": ["Cada afirmación tiene evidencia."],
        "allowed_tools": ["workspace.read_text"],
        "safety_constraints": ["No ejecutar código.", "No exceder el alcance."],
    }


def provenance():
    return {
        "source_type": "repository", "source_ref": "https://example.org/skills/web-audit",
        "acquisition_method": "manual_reviewed_import",
        "source_sha256": hashlib.sha256(b"original skill source").hexdigest(),
    }


class SkillQuarantineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "quarantine.sqlite3"
        self.store = SkillQuarantineStore(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def propose(self):
        return self.store.propose(valid_spec(), provenance(),
                                  available_tools={"workspace.read_text"}, actor="acquirer")

    def gates(self):
        return {key: True for key in (
            "contract_tests_passed", "scenario_tests_passed",
            "independent_review_passed", "security_review_passed", "provenance_recorded")}

    def approve(self):
        self.propose()
        self.store.transition("WEB_AUDIT", "0.1.0", "acquired", actor="acquirer")
        self.store.transition("WEB_AUDIT", "0.1.0", "validated",
                              actor="reviewer", evidence=self.gates())
        return self.store.transition("WEB_AUDIT", "0.1.0", "approved",
                                     actor="operator", evidence={"operator_approved": True})

    def test_proposal_is_persistent_and_never_selectable(self):
        item = self.propose()
        self.assertEqual(item["state"], "proposed")
        self.assertFalse(item["selectable"])
        self.assertFalse(item["grants_permissions"])
        self.assertEqual(len(item["events"]), 1)
        self.store.close()
        self.store = SkillQuarantineStore(self.path)
        self.assertEqual(self.store.get("WEB_AUDIT", "0.1.0")["spec_sha256"], item["spec_sha256"])

    def test_duplicate_identity_version_rejected(self):
        self.propose()
        with self.assertRaisesRegex(SkillQuarantineError, "already exist"):
            self.propose()

    def test_tool_inventory_is_mandatory(self):
        with self.assertRaises(TypeError):
            self.store.propose(valid_spec(), provenance())

    def test_unavailable_tool_is_rejected(self):
        with self.assertRaisesRegex(SkillQuarantineError, "unavailable tools"):
            self.store.propose(valid_spec(), provenance(), available_tools=set())
        self.assertEqual(self.store.list_candidates(), [])

    def test_provenance_required_and_strict(self):
        bad_values = [{}, {**provenance(), "extra": "x"},
                      {**provenance(), "source_sha256": "invalid"},
                      {**provenance(), "source_ref": "https://user:pass@example.org/x"}]
        for bad in bad_values:
            with self.subTest(bad=bad), self.assertRaises(SkillQuarantineError):
                self.store.propose(valid_spec(), bad, available_tools={"workspace.read_text"})

    def test_stored_content_is_detached_from_caller_mutations(self):
        spec, origin = valid_spec(), provenance()
        self.store.propose(spec, origin, available_tools={"workspace.read_text"})
        spec["steps"][0] = "tampered"
        origin["source_ref"] = "https://evil.example/"
        loaded = self.store.get("WEB_AUDIT", "0.1.0")
        self.assertEqual(loaded["spec"]["steps"][0], "Validar alcance.")
        self.assertEqual(loaded["provenance"], provenance())

    def test_illegal_transition_rejected(self):
        self.propose()
        with self.assertRaisesRegex(SkillQuarantineError, "Illegal lifecycle"):
            self.store.transition("WEB_AUDIT", "0.1.0", "validated", actor="reviewer")

    def test_validation_requires_all_true_gates(self):
        self.propose()
        self.store.transition("WEB_AUDIT", "0.1.0", "acquired", actor="acquirer")
        bad = self.gates()
        bad["security_review_passed"] = False
        with self.assertRaisesRegex(SkillQuarantineError, "every explicit"):
            self.store.transition("WEB_AUDIT", "0.1.0", "validated", actor="reviewer", evidence=bad)
        result = self.store.transition("WEB_AUDIT", "0.1.0", "validated",
                                       actor="reviewer", evidence=self.gates())
        self.assertEqual(result["state"], "validated")

    def test_approval_requires_explicit_operator_evidence(self):
        self.propose()
        self.store.transition("WEB_AUDIT", "0.1.0", "acquired", actor="acquirer")
        self.store.transition("WEB_AUDIT", "0.1.0", "validated",
                              actor="reviewer", evidence=self.gates())
        with self.assertRaisesRegex(SkillQuarantineError, "operator_approved"):
            self.store.transition("WEB_AUDIT", "0.1.0", "approved", actor="reviewer")
        result = self.store.transition("WEB_AUDIT", "0.1.0", "approved",
                                       actor="operator", evidence={"operator_approved": True})
        self.assertEqual(result["state"], "approved")
        self.assertFalse(result["selectable"])

    def test_rejected_is_terminal(self):
        self.propose()
        self.store.transition("WEB_AUDIT", "0.1.0", "rejected", actor="reviewer")
        with self.assertRaisesRegex(SkillQuarantineError, "Illegal lifecycle"):
            self.store.transition("WEB_AUDIT", "0.1.0", "acquired", actor="acquirer")

    def test_event_log_is_append_only(self):
        self.propose()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store._db.execute("UPDATE events SET actor='forged' WHERE event_id=1")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store._db.execute("DELETE FROM events WHERE event_id=1")

    def test_list_filter(self):
        self.propose()
        self.assertEqual(len(self.store.list_candidates(states=["proposed"])), 1)
        with self.assertRaisesRegex(SkillQuarantineError, "Unsupported lifecycle filter"):
            self.store.list_candidates(states=["active"])

    def test_tampered_specification_fails_digest_check(self):
        self.propose()
        self.store._db.execute(
            "UPDATE candidates SET spec_json=? WHERE skill_id=? AND version=?",
            ('{"id":"TAMPERED"}', "WEB_AUDIT", "0.1.0"),
        )
        with self.assertRaisesRegex(SkillQuarantineError, "digest mismatch"):
            self.store.get("WEB_AUDIT", "0.1.0")

    def test_unknown_candidate_rejected(self):
        with self.assertRaisesRegex(SkillQuarantineError, "Unknown candidate"):
            self.store.get("MISSING", "1.0.0")

    def test_approval_does_not_activate(self):
        result = self.approve()
        self.assertEqual(result["state"], "approved")
        self.assertNotIn("active", {event["to_state"] for event in result["events"]})
        self.assertFalse(result["selectable"])


if __name__ == "__main__":
    unittest.main()
