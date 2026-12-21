import json
import unittest

from model_gateway import ModelResponse, ToolCall
from task_planner import TaskPlanner, TaskPlanningError


def sample_plan():
    return {
        "schema": "cyber-ia2-plan-v1",
        "schema_version": 1,
        "plan_id": "planner-test-001",
        "objective": "Inspect a local source file and report its structure",
        "assumptions": [],
        "knowledge_assessment": {"available_skills": ["IMPLEMENTATION"], "gaps": []},
        "research": {"required": False, "questions": []},
        "subtasks": [{
            "id": "inspect",
            "objective": "Inspect source",
            "description": "Read and inspect the requested file.",
            "depends_on": [],
            "skill_ids": ["IMPLEMENTATION"],
            "agent_role": "workspace_executor",
            "required_capabilities": ["read_files"],
            "allowed_tools": ["workspace.read_text"],
            "expected_evidence": ["source excerpt"],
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
            "stop_conditions": ["File does not exist."],
        }],
    }


class FakeGateway:
    provider = "fake"
    model = "planner"

    def __init__(self, response):
        self.response = response
        self.calls = []

    def generate(self, messages, *, tools=None, options=None):
        self.calls.append({"messages": messages, "tools": tools})
        return self.response


class TaskPlannerTests(unittest.TestCase):
    def test_generates_validated_plan_without_tool_execution(self):
        plan = sample_plan()
        gateway = FakeGateway(ModelResponse(content=json.dumps(plan)))
        planner = TaskPlanner(
            gateway,
            available_tools={"workspace.read_text"},
            max_subtasks=4,
        )
        result = planner.create_plan(plan["objective"], context={"file": "module.py"})
        self.assertEqual(result["plan_id"], plan["plan_id"])
        self.assertEqual(gateway.calls[0]["tools"], None)
        steps = planner.to_task_steps(result)
        self.assertEqual(steps[0]["allowed_tools"], ["workspace.read_text"])
        self.assertEqual(steps[0]["budget"]["max_tool_calls"], 5)
        self.assertEqual(steps[0]["verification"], {"required": True, "min_independent_sources": 2})



    def test_capability_inventory_accepts_only_active_declared_runtime_capabilities(self):
        plan = sample_plan()
        gates = {
            "contract_tests_passed": True,
            "scenario_tests_passed": True,
            "independent_review_passed": True,
            "security_review_passed": True,
            "provenance_recorded": True,
            "operator_approved": True,
        }
        catalog = {
            "read_files": {
                "id": "read_files",
                "description": "Read files through the registered workspace reader.",
                "required_tools": ["workspace.read_text"],
                "required_skills": [],
                "lifecycle": "active",
                "validation": gates,
                "provenance": {"source": "test-fixture"},
            }
        }
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            capability_catalog=catalog,
        )
        checked = planner.create_plan(plan["objective"])
        self.assertEqual(checked["subtasks"][0]["required_capabilities"], ["read_files"])
        self.assertEqual(planner.to_task_steps(checked)[0]["required_capabilities"], ["read_files"])

    def test_capability_inventory_does_not_treat_playbook_template_as_active_skill(self):
        plan = sample_plan()
        gates = {
            "contract_tests_passed": True,
            "scenario_tests_passed": True,
            "independent_review_passed": True,
            "security_review_passed": True,
            "provenance_recorded": True,
            "operator_approved": True,
        }
        catalog = {
            "read_files": {
                "id": "read_files",
                "description": "Read files using the active audited skill.",
                "required_tools": ["workspace.read_text"],
                "required_skills": ["IMPLEMENTATION"],
                "lifecycle": "active",
                "validation": gates,
                "provenance": {"source": "test-fixture"},
            }
        }
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            capability_catalog=catalog,
        )
        with self.assertRaisesRegex(TaskPlanningError, "runtime_dependencies_unavailable"):
            planner.create_plan(plan["objective"])

    def test_task_step_conversion_rechecks_capability_requirements(self):
        plan = sample_plan()
        gates = {
            "contract_tests_passed": True,
            "scenario_tests_passed": True,
            "independent_review_passed": True,
            "security_review_passed": True,
            "provenance_recorded": True,
            "operator_approved": True,
        }
        catalog = {
            "read_files": {
                "id": "read_files",
                "description": "Read files through the registered workspace reader.",
                "required_tools": ["workspace.read_text"],
                "required_skills": [],
                "lifecycle": "active",
                "validation": gates,
                "provenance": {"source": "test-fixture"},
            }
        }
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            capability_catalog=catalog,
        )
        checked = planner.create_plan(plan["objective"])
        checked["subtasks"][0]["required_capabilities"] = ["unregistered_capability"]
        with self.assertRaisesRegex(TaskPlanningError, "unknown or unavailable capabilities"):
            planner.to_task_steps(checked)


    def test_capability_gap_handler_receives_read_only_assessment_and_plan_stays_blocked(self):
        plan = sample_plan()
        catalog = {
            "read_files": {
                "id": "read_files",
                "description": "Read files through the registered workspace reader.",
                "required_tools": ["workspace.read_text"],
                "required_skills": [],
                "lifecycle": "approved",
                "validation": {},
                "provenance": {"source": "test-fixture"},
            }
        }
        calls = []
        def handler(assessment, **context):
            calls.append((assessment, context))
            return {
                "status": "candidates_quarantined",
                "plan_unblocked": False,
                "activation_performed": False,
                "tool_registration_performed": False,
                "permissions_granted": False,
            }
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            capability_catalog=catalog,
            capability_gap_handler=handler,
        )
        with self.assertRaisesRegex(TaskPlanningError, "plan remains blocked"):
            planner.create_plan(plan["objective"])
        self.assertEqual(len(calls), 1)
        assessment, context = calls[0]
        self.assertEqual(assessment["missing"][0]["id"], "read_files")
        self.assertEqual(context["step_id"], "inspect")
        self.assertEqual(context["agent_role"], "workspace_executor")
        self.assertEqual(context["available_tools"], ("workspace.read_text",))

    def test_capability_gap_handler_failure_fails_closed(self):
        plan = sample_plan()
        catalog = {
            "read_files": {
                "id": "read_files",
                "description": "Read files through the registered workspace reader.",
                "required_tools": ["workspace.read_text"],
                "required_skills": [],
                "lifecycle": "approved",
                "validation": {},
                "provenance": {},
            }
        }
        def handler(assessment, **context):
            raise RuntimeError("quarantine unavailable")
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            capability_catalog=catalog,
            capability_gap_handler=handler,
        )
        with self.assertRaisesRegex(TaskPlanningError, "handling failed closed"):
            planner.create_plan(plan["objective"])

    def test_capability_gap_handler_cannot_claim_activation_or_unblock(self):
        plan = sample_plan()
        catalog = {
            "read_files": {
                "id": "read_files",
                "description": "Read files through the registered workspace reader.",
                "required_tools": ["workspace.read_text"],
                "required_skills": [],
                "lifecycle": "approved",
                "validation": {},
                "provenance": {},
            }
        }
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            capability_catalog=catalog,
            capability_gap_handler=lambda assessment, **context: {
                "plan_unblocked": True,
                "activation_performed": False,
                "tool_registration_performed": False,
                "permissions_granted": False,
            },
        )
        with self.assertRaisesRegex(TaskPlanningError, "non-activation contract"):
            planner.create_plan(plan["objective"])

    def test_capability_inventory_rejects_unknown_capability(self):
        plan = sample_plan()
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            capability_catalog={},
        )
        with self.assertRaisesRegex(TaskPlanningError, "unknown or unavailable capabilities"):
            planner.create_plan(plan["objective"])

    def test_capability_inventory_rejects_missing_runtime_tool(self):
        plan = sample_plan()
        gates = {
            "contract_tests_passed": True,
            "scenario_tests_passed": True,
            "independent_review_passed": True,
            "security_review_passed": True,
            "provenance_recorded": True,
            "operator_approved": True,
        }
        catalog = {
            "read_files": {
                "id": "read_files",
                "description": "Read files through a configured file reader.",
                "required_tools": ["workspace.list_files"],
                "required_skills": [],
                "lifecycle": "active",
                "validation": gates,
                "provenance": {"source": "test-fixture"},
            }
        }
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            capability_catalog=catalog,
        )
        with self.assertRaisesRegex(TaskPlanningError, "runtime_dependencies_unavailable"):
            planner.create_plan(plan["objective"])


    def test_passes_remaining_wall_deadline_to_timeout_aware_gateway(self):
        class TimedGateway(FakeGateway):
            def generate_with_timeout(self, messages, *, tools=None, options=None, timeout_seconds):
                self.calls.append({"messages": messages, "tools": tools,
                                   "timeout_seconds": timeout_seconds})
                return self.response
        plan = sample_plan()
        gateway = TimedGateway(ModelResponse(content=json.dumps(plan)))
        planner = TaskPlanner(gateway, available_tools={"workspace.read_text"})
        planner.create_plan(plan["objective"], timeout_seconds=3.25)
        self.assertEqual(gateway.calls[0]["timeout_seconds"], 3.25)

    def test_rejects_planner_tool_calls(self):
        gateway = FakeGateway(ModelResponse(
            content=json.dumps(sample_plan()),
            tool_calls=(ToolCall(id="call-1", name="workspace.read_text", arguments={"path": "x"}),),
        ))
        planner = TaskPlanner(gateway, available_tools={"workspace.read_text"})
        with self.assertRaisesRegex(TaskPlanningError, "tool call"):
            planner.create_plan(sample_plan()["objective"])

    def test_rejects_non_json_and_invalid_plan(self):
        planner = TaskPlanner(FakeGateway(ModelResponse(content="not json")))
        with self.assertRaisesRegex(TaskPlanningError, "strict JSON"):
            planner.create_plan("Inspect a source file")
        invalid = sample_plan()
        invalid["subtasks"][0]["allowed_tools"] = ["shell.exec"]
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(invalid))),
            available_tools={"workspace.read_text"},
        )
        with self.assertRaisesRegex(TaskPlanningError, "unavailable"):
            planner.create_plan(invalid["objective"])

    def test_research_plan_fails_closed_without_research_adapter(self):
        plan = sample_plan()
        plan["research"] = {"required": True, "questions": ["Find primary sources"]}
        plan["knowledge_assessment"]["available_skills"] = ["IMPLEMENTATION", "WEB-RESEARCH"]
        plan["subtasks"][0]["skill_ids"] = ["WEB-RESEARCH"]
        plan["subtasks"][0]["allowed_tools"] = []
        planner = TaskPlanner(FakeGateway(ModelResponse(content=json.dumps(plan))))
        with self.assertRaisesRegex(TaskPlanningError, "no configured research adapter"):
            planner.create_plan(plan["objective"])

    def test_rejects_empty_objective(self):
        planner = TaskPlanner(FakeGateway(ModelResponse(content="{}")))
        with self.assertRaises(TaskPlanningError):
            planner.create_plan("  ")


    def test_rejects_execution_budget_above_configured_ceiling(self):
        plan = sample_plan()
        plan["subtasks"][0]["budget"]["max_attempts"] = 4
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            max_execution_attempts=3,
        )
        with self.assertRaisesRegex(TaskPlanningError, "exceeds configured execution budget"):
            planner.create_plan(plan["objective"])



    def test_rejects_tools_not_allowed_for_the_selected_specialist_role(self):
        plan = sample_plan()
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            allowed_tools_by_role={"workspace_executor": []},
        )
        with self.assertRaisesRegex(TaskPlanningError, "unavailable to role"):
            planner.create_plan(plan["objective"])

    def test_rejects_unconfigured_specialist_role(self):
        plan = sample_plan()
        planner = TaskPlanner(
            FakeGateway(ModelResponse(content=json.dumps(plan))),
            available_tools={"workspace.read_text"},
            allowed_tools_by_role={"another_role": ["workspace.read_text"]},
        )
        with self.assertRaisesRegex(TaskPlanningError, "unconfigured agent role"):
            planner.create_plan(plan["objective"])



    def test_global_resource_budget_counts_planner_turn(self):
        import tempfile
        from pathlib import Path
        from execution_resource_budget import ResourceBudget
        class Gateway:
            provider = "fake"
            model = "planner-budget"
            def generate(self, messages, *, tools=None, options=None):
                from model_gateway import ModelResponse
                return ModelResponse(content=json.dumps(sample_plan()), provider=self.provider, model=self.model)
        with tempfile.TemporaryDirectory() as root:
            budget = ResourceBudget(
                "planner-budget", {"model_turns": 1, "tool_calls": 0, "tokens": None},
                path=Path(root) / "budget.sqlite3",
            )
            planner = TaskPlanner(Gateway(), available_tools={"workspace.read_text"},
                                  resource_budget=budget)
            planner.create_plan("Inspect a local source file and report its structure")
            self.assertEqual(budget.snapshot()["used"]["model_turns"], 1)
            with self.assertRaises(TaskPlanningError):
                planner.create_plan("Inspect a local source file and report its structure")

    def test_resource_budget_policy_cannot_be_reset_on_reopen(self):
        import tempfile
        from pathlib import Path
        from execution_resource_budget import ResourceBudget, ResourceBudgetError
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "budget.sqlite3"
            ResourceBudget("immutable", {"model_turns": 3, "tool_calls": 2, "tokens": None}, path=path)
            with self.assertRaisesRegex(ResourceBudgetError, "differs"):
                ResourceBudget("immutable", {"model_turns": 30, "tool_calls": 2, "tokens": None}, path=path)

if __name__ == "__main__":
    unittest.main()
