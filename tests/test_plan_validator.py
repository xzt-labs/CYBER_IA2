import copy
import unittest

from plan_contract import PLAN_SCHEMA, PlanContractError, validate_plan_shape
from plan_validator import PlanValidationError, load_skill_catalog, validate_plan


def valid_plan():
    return {
        "schema": PLAN_SCHEMA,
        "schema_version": 1,
        "plan_id": "plan-001",
        "objective": "Inspect a local source file and report its structure",
        "assumptions": [],
        "knowledge_assessment": {"available_skills": ["IMPLEMENTATION"], "gaps": []},
        "research": {"required": False, "questions": []},
        "subtasks": [
            {
                "id": "inspect",
                "objective": "Inspect the requested source",
                "description": "Read the source and identify its structure.",
                "depends_on": [],
                "skill_ids": ["IMPLEMENTATION"],
                "agent_role": "workspace_executor",
                "required_capabilities": ["read_files"],
                "allowed_tools": ["workspace.read_text"],
                "expected_evidence": ["source excerpt with path and line range"],
                "acceptance": {"checks": [
                    {"path": "status", "operator": "equals", "value": "completed"},
                    {"path": "output", "operator": "non_empty"},
                ]},
                "budget": {
                    "max_attempts": 2,
                    "max_model_turns": 4,
                    "max_tool_calls": 5,
                    "time_limit_seconds": 120,
                },
                "stop_conditions": ["Required file is absent or outside workspace."],
            },
            {
                "id": "report",
                "objective": "Produce a concise evidence-based report",
                "description": "Summarize findings from the inspected source.",
                "depends_on": ["inspect"],
                "skill_ids": ["IMPLEMENTATION"],
                "agent_role": "reporting_executor",
                "required_capabilities": ["technical_writing"],
                "allowed_tools": [],
                "expected_evidence": ["report tied to inspection evidence"],
                "acceptance": {"checks": [
                    {"path": "status", "operator": "equals", "value": "completed"},
                    {"path": "output", "operator": "non_empty"},
                ]},
                "budget": {
                    "max_attempts": 2,
                    "max_model_turns": 3,
                    "max_tool_calls": 0,
                    "time_limit_seconds": 90,
                },
                "stop_conditions": ["Inspection evidence is unavailable."],
            },
        ],
    }


class PlanContractTests(unittest.TestCase):
    def test_accepts_valid_sequential_plan(self):
        plan = valid_plan()
        self.assertEqual(validate_plan_shape(plan)["plan_id"], "plan-001")

    def test_rejects_duplicate_ids_and_missing_dependencies(self):
        plan = valid_plan()
        plan["subtasks"][1]["id"] = "inspect"
        with self.assertRaises(PlanContractError):
            validate_plan_shape(plan)
        plan = valid_plan()
        plan["subtasks"][1]["depends_on"] = ["missing"]
        with self.assertRaises(PlanContractError):
            validate_plan_shape(plan)

    def test_rejects_dependency_that_appears_after_dependent(self):
        plan = valid_plan()
        plan["subtasks"][0]["depends_on"] = ["report"]
        with self.assertRaisesRegex(PlanContractError, "topologically ordered"):
            validate_plan_shape(plan)

    def test_rejects_invalid_budget_and_missing_acceptance(self):
        plan = valid_plan()
        plan["subtasks"][0]["budget"]["max_tool_calls"] = -1
        with self.assertRaises(PlanContractError):
            validate_plan_shape(plan)
        plan = valid_plan()
        plan["subtasks"][0]["acceptance"]["checks"] = []
        with self.assertRaises(PlanContractError):
            validate_plan_shape(plan)

    def test_rejects_research_questions_when_research_not_required(self):
        plan = valid_plan()
        plan["research"]["questions"] = ["Find a source"]
        with self.assertRaises(PlanContractError):
            validate_plan_shape(plan)


class PlanValidatorTests(unittest.TestCase):
    def test_validates_skill_catalog_and_tool_allowlist(self):
        plan = valid_plan()
        checked = validate_plan(
            plan,
            expected_objective=plan["objective"],
            available_tools={"workspace.read_text"},
        )
        self.assertEqual(len(checked["subtasks"]), 2)

    def test_rejects_unknown_skill(self):
        plan = valid_plan()
        plan["subtasks"][0]["skill_ids"] = ["NONEXISTENT"]
        with self.assertRaises(PlanValidationError):
            validate_plan(plan)

    def test_rejects_tool_not_available_to_agent(self):
        with self.assertRaisesRegex(PlanValidationError, "unavailable"):
            validate_plan(valid_plan(), available_tools={"workspace.list_files"})

    def test_rejects_objective_mutation(self):
        with self.assertRaisesRegex(PlanValidationError, "changed the requested objective"):
            validate_plan(valid_plan(), expected_objective="Different objective")

    def test_loads_existing_playbooks_as_templates(self):
        catalog = load_skill_catalog()
        self.assertIn("WEB-RESEARCH", catalog)
        self.assertIn("IMPLEMENTATION", catalog)
        self.assertIn("TEST-DEBUG", catalog)


if __name__ == "__main__":
    unittest.main()
