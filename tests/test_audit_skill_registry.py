import json
import shutil
import tempfile
import unittest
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
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")

            active = AuditSkillRegistry(target).as_active_catalog()
            self.assertIn("AUDIT_SCOPE", active)
            self.assertEqual(active["AUDIT_SCOPE"]["lifecycle"], "active")
            self.assertFalse(active["AUDIT_SCOPE"]["grants_permissions"])
            self.assertEqual(active["AUDIT_SCOPE"]["allowed_tools"], ["workspace.read_text"])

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
    def _plan(self):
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
                "agent_role": "NEXO", "required_capabilities": ["scope_validation"],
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

    def test_draft_skill_cannot_be_selected_by_plan(self):
        plan = self._plan()
        with self.assertRaises(PlanValidationError):
            validate_plan(plan, available_tools={"workspace.read_text"})

    def test_active_skill_requires_its_declared_tools_in_step_allowlist(self):
        plan = self._plan()
        active = {"AUDIT_SCOPE": {
            "id": "AUDIT_SCOPE", "name": "Audit scope",
            "goal": "Check authorization.", "steps": ["Check scope."],
            "acceptance": ["Permission is current."],
            "allowed_tools": ["workspace.read_text"],
            "lifecycle": "active", "grants_permissions": False,
        }}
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

        class Gateway(DummyGateway):
            pass

        executor = ToolEnabledAgentExecutor("audit-worker", Gateway(), Runtime())
        result = executor.execute(
            {"objective": "Review a lab", "scope": {}, "constraints": []},
            {"id": "review", "description": "Review scope",
             "skill_ids": ["AUDIT_SCOPE"], "allowed_tools": [], "budget": {}},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unknown_step_skill")


if __name__ == "__main__":
    unittest.main()
