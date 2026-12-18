import base64
import hashlib
import json
import shutil
import tempfile
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pathlib import Path

from audit_skill_registry import AuditSkillRegistry, AuditSkillRegistryError
from plan_validator import PlanValidationError, load_skill_catalog, validate_plan
from task_planner import TaskPlanner
from agent_executor import ToolEnabledAgentExecutor


ROOT = Path(__file__).resolve().parents[1]
AUDIT_ROOT = ROOT / "skills" / "audit-team-a"
PROMOTION_CHECKS = (
    "cold_tests_passed", "regression_tests_passed", "independent_review_passed",
    "security_review_passed", "documentation_complete", "provenance_recorded",
    "operator_approved",
)


def _sign_activation(catalog, root, *, domain=b"CYBER_IA2_AUDIT_SKILL_ACTIVATION_V1" + bytes([0])):
    digests = {}
    for entry in catalog["skills"]:
        manifest_path = _manifest_path(root, entry["manifest"])
        skill_path = _manifest_path(root, entry["path"])
        digests[entry["id"]] = {
            "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "skill_sha256": hashlib.sha256(skill_path.read_bytes()).hexdigest(),
        }
    catalog["package_digests"] = digests
    key = Ed25519PrivateKey.generate()
    payload = domain + json.dumps(
        catalog, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    catalog["activation_signature"] = base64.b64encode(key.sign(payload)).decode("ascii")
    return key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )


def _manifest_path(root, catalog_path):
    relative = Path(catalog_path)
    if relative.parts[:2] == ("skills", "audit-team-a"):
        relative = Path(*relative.parts[2:])
    return root / relative


class DummyGateway:
    provider = "test"
    model = "dummy"

    def generate(self, messages, *, tools=None, options=None):
        raise AssertionError("Prompt-only test must not call the gateway.")


class AuditSkillRegistryTests(unittest.TestCase):
    def test_drafts_are_visible_but_not_selectable(self):
        registry = AuditSkillRegistry(AUDIT_ROOT)
        candidates = registry.list_candidates()
        self.assertEqual(len(candidates), 8)
        self.assertTrue(all(item["lifecycle"] == "draft" for item in candidates))
        self.assertTrue(all(item["selectable"] is False for item in candidates))
        self.assertTrue(all(item["grants_permissions"] is False for item in candidates))
        self.assertEqual(registry.as_active_catalog(), {})

    def test_specialist_role_metadata_is_preserved_for_active_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "audit-team-a"
            shutil.copytree(AUDIT_ROOT, target)
            catalog_path = target / "catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["activation"] = "approved"
            entry = next(item for item in catalog["skills"] if item["id"] == "EVIDENCE_REPORTING")
            entry["lifecycle"] = "active"
            entry["approved"] = True
            entry["validation"] = {key: True for key in PROMOTION_CHECKS}
            manifest_path = _manifest_path(target, entry["manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"] = "active"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            activation_key = _sign_activation(catalog, target)
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            active = AuditSkillRegistry(target, activation_public_key=activation_key).as_active_catalog()
            self.assertEqual(active["EVIDENCE_REPORTING"]["role"], "ECO + REPORTERO")
            self.assertEqual(active["EVIDENCE_REPORTING"]["roles"], ["ECO", "REPORTERO"])

    def test_rejects_malformed_specialist_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "audit-team-a"
            shutil.copytree(AUDIT_ROOT, target)
            catalog_path = target / "catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["skills"][0]["role"] = "FARO + "
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            with self.assertRaises(AuditSkillRegistryError):
                AuditSkillRegistry(target)

    def test_planner_catalog_contains_playbooks_but_not_draft_audit_skills(self):
        catalog = load_skill_catalog(audit_skill_root=AUDIT_ROOT)
        self.assertIn("WEB-RESEARCH", catalog)
        self.assertNotIn("AUDIT_SCOPE", catalog)

    def test_active_skill_requires_all_approval_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "audit-team-a"
            shutil.copytree(AUDIT_ROOT, target)
            catalog_path = target / "catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["activation"] = "approved"
            entry = next(item for item in catalog["skills"] if item["id"] == "AUDIT_SCOPE")
            entry["lifecycle"] = "active"
            entry["approved"] = True
            entry["validation"] = {key: True for key in PROMOTION_CHECKS}
            manifest_path = _manifest_path(target, entry["manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"] = "active"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            activation_key = _sign_activation(catalog, target)
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")

            active = AuditSkillRegistry(target, activation_public_key=activation_key).as_active_catalog()
            self.assertIn("AUDIT_SCOPE", active)
            self.assertEqual(active["AUDIT_SCOPE"]["lifecycle"], "active")
            self.assertFalse(active["AUDIT_SCOPE"]["grants_permissions"])
            self.assertEqual(active["AUDIT_SCOPE"]["allowed_tools"], ["workspace.read_text"])

    def test_signed_approval_is_required_even_when_boolean_gates_are_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "audit-team-a"
            shutil.copytree(AUDIT_ROOT, target)
            catalog_path = target / "catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["activation"] = "approved"
            entry = next(item for item in catalog["skills"] if item["id"] == "AUDIT_SCOPE")
            entry["lifecycle"] = "active"
            entry["approved"] = True
            entry["validation"] = {key: True for key in PROMOTION_CHECKS}
            manifest_path = _manifest_path(target, entry["manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"] = "active"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            self.assertEqual(AuditSkillRegistry(target).as_active_catalog(), {})

    def test_rejects_signature_without_activation_domain_separator(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "audit-team-a"
            shutil.copytree(AUDIT_ROOT, target)
            catalog_path = target / "catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["activation"] = "approved"
            entry = next(item for item in catalog["skills"] if item["id"] == "AUDIT_SCOPE")
            entry["lifecycle"] = "active"
            entry["approved"] = True
            entry["validation"] = {key: True for key in PROMOTION_CHECKS}
            manifest_path = _manifest_path(target, entry["manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"] = "active"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            legacy_key = _sign_activation(catalog, target, domain=b"")
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")

            self.assertEqual(
                AuditSkillRegistry(target, activation_public_key=legacy_key).as_active_catalog(),
                {},
            )

    def test_signed_approval_is_bound_to_exact_skill_document_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "audit-team-a"
            shutil.copytree(AUDIT_ROOT, target)
            catalog_path = target / "catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["activation"] = "approved"
            entry = next(item for item in catalog["skills"] if item["id"] == "AUDIT_SCOPE")
            entry["lifecycle"] = "active"
            entry["approved"] = True
            entry["validation"] = {key: True for key in PROMOTION_CHECKS}
            manifest_path = _manifest_path(target, entry["manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"] = "active"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            activation_key = _sign_activation(catalog, target)
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            skill_path = _manifest_path(target, entry["path"])
            skill_path.write_text(skill_path.read_text(encoding="utf-8") + "\\nTampered after approval.")
            self.assertEqual(
                AuditSkillRegistry(target, activation_public_key=activation_key).as_active_catalog(),
                {},
            )

    def test_missing_approval_gate_keeps_skill_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "audit-team-a"
            shutil.copytree(AUDIT_ROOT, target)
            catalog_path = target / "catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["activation"] = "approved"
            entry = next(item for item in catalog["skills"] if item["id"] == "AUDIT_SCOPE")
            entry.update({"lifecycle": "active", "approved": True,
                          "validation": {key: True for key in PROMOTION_CHECKS if key != "operator_approved"}})
            manifest_path = _manifest_path(target, entry["manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"] = "active"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            self.assertEqual(AuditSkillRegistry(target).as_active_catalog(), {})

    def test_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "audit-team-a"
            shutil.copytree(AUDIT_ROOT, target)
            catalog_path = target / "catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            catalog["skills"][0]["manifest"] = "../../outside.json"
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            with self.assertRaises(AuditSkillRegistryError):
                AuditSkillRegistry(target)

    def test_planner_prompt_explains_draft_candidates_are_not_selectable(self):
        planner = TaskPlanner(DummyGateway(), available_tools={"workspace.read_text"})
        prompt = planner._planning_prompt("Review an authorized lab", None)
        self.assertIn("AUDIT_SCOPE", prompt)
        self.assertIn("NOT selectable", prompt)
        self.assertNotIn("AUDIT_SCOPE", planner.skill_catalog)


class AuditSkillPlanValidationTests(unittest.TestCase):
    def _plan(self, role="NEXO"):
        return {
            "schema": "cyber-ia2-plan-v1", "schema_version": 1,
            "plan_id": "audit-skill-test", "objective": "Review an authorized lab",
            "assumptions": [],
            "knowledge_assessment": {"available_skills": ["AUDIT_SCOPE"], "gaps": []},
            "research": {"required": False, "questions": []},
            "subtasks": [{
                "id": "scope", "objective": "Validate lab scope",
                "description": "Check the explicit written authorization.",
                "depends_on": [], "skill_ids": ["AUDIT_SCOPE"],
                "agent_role": role, "required_capabilities": ["scope_validation"],
                "allowed_tools": [], "expected_evidence": ["approved scope contract"],
                "acceptance": {"checks": [
                    {"path": "status", "operator": "equals", "value": "completed"},
                    {"path": "output", "operator": "non_empty"},
                ]},
                "budget": {"max_attempts": 1, "max_model_turns": 2,
                           "max_tool_calls": 1, "time_limit_seconds": 60},
                "stop_conditions": ["Authorization is absent or expired."],
            }],
        }

    def _active_scope(self):
        return {"AUDIT_SCOPE": {
            "id": "AUDIT_SCOPE", "name": "Audit scope", "role": "NEXO",
            "goal": "Check authorization.", "steps": ["Check scope."],
            "acceptance": ["Permission is current."],
            "allowed_tools": ["workspace.read_text"],
            "lifecycle": "active", "grants_permissions": False,
        }}

    def test_plan_must_assign_skill_to_declared_specialist(self):
        plan = self._plan(role="FARO")
        with self.assertRaisesRegex(PlanValidationError, "required specialist role: NEXO"):
            validate_plan(plan, available_tools={"workspace.read_text"}, skill_catalog=self._active_scope())

    def test_plan_accepts_matching_specialist_role(self):
        plan = self._plan(role="NEXO")
        plan["subtasks"][0]["allowed_tools"] = ["workspace.read_text"]
        checked = validate_plan(
            plan, available_tools={"workspace.read_text"}, skill_catalog=self._active_scope()
        )
        self.assertEqual(checked["subtasks"][0]["agent_role"], "NEXO")

    def test_multi_role_skill_accepts_either_declared_specialist(self):
        plan = self._plan(role="REPORTERO")
        plan["knowledge_assessment"]["available_skills"] = ["EVIDENCE_REPORTING"]
        plan["subtasks"][0]["skill_ids"] = ["EVIDENCE_REPORTING"]
        catalog = {"EVIDENCE_REPORTING": {
            "id": "EVIDENCE_REPORTING", "role": "ECO + REPORTERO",
            "roles": ["ECO", "REPORTERO"], "allowed_tools": [],
        }}
        checked = validate_plan(plan, skill_catalog=catalog)
        self.assertEqual(checked["subtasks"][0]["agent_role"], "REPORTERO")

    def test_draft_skill_cannot_be_selected_by_plan(self):
        with self.assertRaises(PlanValidationError):
            validate_plan(self._plan(), available_tools={"workspace.read_text"})

    def test_active_skill_requires_its_declared_tools_in_step_allowlist(self):
        plan = self._plan()
        active = self._active_scope()
        with self.assertRaisesRegex(PlanValidationError, "omits tools declared"):
            validate_plan(plan, available_tools={"workspace.read_text"}, skill_catalog=active)
        plan["subtasks"][0]["allowed_tools"] = ["workspace.read_text"]
        checked = validate_plan(plan, available_tools={"workspace.read_text"}, skill_catalog=active)
        self.assertEqual(checked["subtasks"][0]["skill_ids"], ["AUDIT_SCOPE"])


class DraftSkillExecutionBoundaryTests(unittest.TestCase):
    def test_executor_rejects_draft_skill_even_if_directly_requested(self):
        class Registry:
            def discover(self, agent_id):
                return []

        class Runtime:
            registry = Registry()

        executor = ToolEnabledAgentExecutor(
            "audit-worker", DummyGateway(), Runtime()
        )
        result = executor.execute(
            {"objective": "Review a lab", "scope": {}, "constraints": []},
            {"id": "review", "description": "Review scope",
             "skill_ids": ["AUDIT_SCOPE"], "allowed_tools": [], "budget": {}},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unknown_step_skill")


if __name__ == "__main__":
    unittest.main()
