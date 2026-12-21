import hashlib
import tempfile
import unittest
from pathlib import Path

from capability_acquisition import (
    CapabilityAcquisitionError,
    acquire_missing_skills,
    create_capability_gap_handler,
)
from skill_contract import SKILL_SCHEMA
from skill_quarantine import SkillQuarantineStore


def skill_spec():
    return {
        "schema": SKILL_SCHEMA,
        "schema_version": 1,
        "id": "LOCAL_AUDIT",
        "version": "0.1.0",
        "name": "Auditoría local declarativa",
        "description": "Procedimiento de auditoría sin ejecución automática.",
        "objective": "Documentar evidencia local autorizada.",
        "inputs": ["objetivo", "alcance"],
        "steps": ["Confirmar alcance.", "Revisar evidencia entregada."],
        "outputs": ["informe"],
        "acceptance": ["Las afirmaciones incluyen evidencia."],
        "allowed_tools": ["workspace.read_text"],
        "safety_constraints": ["No ejecutar código.", "No acceder a secretos."],
    }


def provenance():
    return {
        "source_type": "local_input",
        "source_ref": "operator-provided:LOCAL_AUDIT",
        "acquisition_method": "local_candidate_input",
        "source_sha256": hashlib.sha256(b"local candidate source").hexdigest(),
    }


def catalog_entry(*, tools=None, skills=None, lifecycle="approved"):
    return {
        "id": "linux.audit",
        "description": "Auditoría local declarativa.",
        "required_tools": list(tools or []),
        "required_skills": list(["LOCAL_AUDIT"] if skills is None else skills),
        "lifecycle": lifecycle,
        "validation": {},
        "provenance": {},
    }


class CapabilityAcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SkillQuarantineStore(Path(self.tmp.name) / "quarantine.sqlite3")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def acquire(self, assessment, *, tools=None, specs=None, origins=None, catalog=None):
        return acquire_missing_skills(
            assessment,
            capability_catalog=catalog or {"linux.audit": catalog_entry()},
            candidate_specs=specs if specs is not None else {"LOCAL_AUDIT": skill_spec()},
            provenance_by_skill=origins if origins is not None else {"LOCAL_AUDIT": provenance()},
            available_tools_by_capability=tools if tools is not None else {
                "linux.audit": ["workspace.read_text"]
            },
            store=self.store,
        )

    def test_missing_skill_is_quarantined_and_plan_stays_blocked(self):
        result = self.acquire({
            "available": [],
            "missing": [{
                "id": "linux.audit", "reason": "capability_not_active",
                "lifecycle": "approved",
            }],
            "unknown": [],
        })
        self.assertEqual(result["status"], "candidates_quarantined")
        self.assertFalse(result["plan_unblocked"])
        self.assertFalse(result["activation_performed"])
        self.assertFalse(result["tool_registration_performed"])
        self.assertFalse(result["permissions_granted"])
        self.assertEqual(result["acquired_candidates"][0]["state"], "acquired")
        self.assertFalse(result["acquired_candidates"][0]["selectable"])
        self.assertEqual(self.store.get("LOCAL_AUDIT", "0.1.0")["state"], "acquired")

    def test_planner_gap_handler_quarantines_local_candidate_without_unblocking(self):
        handler = create_capability_gap_handler(
            capability_catalog={"linux.audit": catalog_entry()},
            candidate_specs={"LOCAL_AUDIT": skill_spec()},
            provenance_by_skill={"LOCAL_AUDIT": provenance()},
            store=self.store,
        )
        result = handler({
            "available": [],
            "missing": [{
                "id": "linux.audit", "reason": "capability_not_active",
                "lifecycle": "approved",
            }],
            "unknown": [],
        }, step_id="inspect", agent_role="workspace_executor",
           available_tools=("workspace.read_text",))
        self.assertEqual(result["acquired_candidates"][0]["state"], "acquired")
        self.assertEqual(result["trigger"], {
            "step_id": "inspect", "agent_role": "workspace_executor",
        })
        self.assertFalse(result["plan_unblocked"])
        self.assertFalse(result["activation_performed"])
        self.assertFalse(result["tool_registration_performed"])
        self.assertFalse(result["permissions_granted"])

    def test_missing_tool_blocks_skill_acquisition(self):
        result = self.acquire({
            "available": [],
            "missing": [{
                "id": "linux.audit", "reason": "runtime_dependencies_unavailable",
                "missing_tools": ["pcap.capture"], "missing_skills": ["LOCAL_AUDIT"],
            }],
            "unknown": [],
        })
        self.assertEqual(result["acquired_candidates"], [])
        self.assertEqual(
            result["blocked"][0]["reason"],
            "missing_tools_require_separate_adapter_work",
        )
        self.assertEqual(self.store.list_candidates(), [])

    def test_unknown_capability_is_not_guessed(self):
        result = self.acquire({
            "available": [],
            "missing": [{"id": "unknown.cap", "reason": "capability_not_active"}],
            "unknown": [{"id": "unknown.cap", "reason": "not_in_capability_catalog"}],
        })
        self.assertEqual(result["acquired_candidates"], [])
        self.assertEqual(result["blocked"][0]["reason"], "unknown_capability")

    def test_missing_local_candidate_is_reported_without_guessing(self):
        result = self.acquire({
            "available": [],
            "missing": [{"id": "linux.audit", "reason": "capability_not_active"}],
            "unknown": [],
        }, specs={}, origins={})
        self.assertEqual(result["acquired_candidates"], [])
        self.assertEqual(
            result["blocked"][0]["reason"],
            "local_candidate_or_provenance_missing",
        )

    def test_candidate_cannot_request_tool_outside_capability_allowlist(self):
        with self.assertRaises(CapabilityAcquisitionError):
            self.acquire({
                "available": [],
                "missing": [{"id": "linux.audit", "reason": "capability_not_active"}],
                "unknown": [],
            }, tools={"linux.audit": []})
        self.assertEqual(self.store.list_candidates(), [])

    def test_candidate_key_must_match_skill_id(self):
        spec = skill_spec()
        spec["id"] = "OTHER_SKILL"
        with self.assertRaisesRegex(CapabilityAcquisitionError, "mapping key"):
            self.acquire({
                "available": [],
                "missing": [{"id": "linux.audit", "reason": "capability_not_active"}],
                "unknown": [],
            }, specs={"LOCAL_AUDIT": spec})
        self.assertEqual(self.store.list_candidates(), [])

    def test_only_declared_missing_skill_dependencies_can_be_acquired(self):
        assessment = {
            "available": [],
            "missing": [{
                "id": "linux.audit", "reason": "runtime_dependencies_unavailable",
                "missing_tools": [], "missing_skills": ["UNDECLARED_SKILL"],
            }],
            "unknown": [],
        }
        with self.assertRaisesRegex(CapabilityAcquisitionError, "not declared"):
            self.acquire(assessment)
        self.assertEqual(self.store.list_candidates(), [])

    def test_empty_skill_dependency_does_not_create_candidate(self):
        catalog = {"linux.audit": catalog_entry(skills=[])}
        result = self.acquire({
            "available": [],
            "missing": [{"id": "linux.audit", "reason": "capability_not_active"}],
            "unknown": [],
        }, catalog=catalog)
        self.assertEqual(result["acquired_candidates"], [])
        self.assertEqual(
            result["blocked"][0]["reason"],
            "no_missing_skill_dependency_to_acquire",
        )

    def test_malformed_assessment_rejected(self):
        with self.assertRaises(CapabilityAcquisitionError):
            self.acquire({"missing": [], "unknown": []})

    def test_candidate_is_not_acquired_when_provenance_is_absent(self):
        result = self.acquire({
            "available": [],
            "missing": [{"id": "linux.audit", "reason": "capability_not_active"}],
            "unknown": [],
        }, origins={})
        self.assertEqual(result["acquired_candidates"], [])
        self.assertEqual(self.store.list_candidates(), [])


if __name__ == "__main__":
    unittest.main()
