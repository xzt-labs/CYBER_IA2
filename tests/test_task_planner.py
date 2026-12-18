import json
import unittest
from model_gateway import ModelResponse
from plan_contract import PLAN_SCHEMA, PlanContractError, validate_plan
from task_planner import ModelTaskPlanner, TaskPlannerError

CAPS = [{"id":"python.testing","evidence_refs":["eval:python-testing-v2"]}]
SKILLS = [{"id":"python-test-skill","status":"validated","version":"1.0"}]
TOOLS = ["workspace.read_text"]

def sample():
    return {
      "schema": PLAN_SCHEMA, "objective":"Build a tested component",
      "capability_assessment":{
        "status":"sufficient","known_capabilities":["python.testing"],
        "knowledge_gaps":[],"selected_skills":["python-test-skill"],
        "research_required":False,"research_questions":[],
        "rationale":"Evidence in the supplied inventory covers this work."
      },
      "tasks":[
        {"id":"inspect","objective":"Inspect current component","depends_on":[],
         "scope":{"paths":["src/"]},"constraints":["Read only"],
         "allowed_tools":["workspace.read_text"],
         "acceptance":{"checks":[{"path":"status","operator":"equals","value":"completed"}]},
         "evidence_requirements":["File references"],"max_attempts":2,
         "timeout_seconds":120,"risk":"low","stop_conditions":["Files unavailable"],
         "verification":{"mode":"independent","methods":["file review","inventory check"],"independent":True}},
        {"id":"test","objective":"Run targeted tests","depends_on":["inspect"],
         "scope":{"paths":["tests/"]},"constraints":["No network"],"allowed_tools":[],
         "acceptance":{"checks":[{"path":"tests.failed","operator":"equals","value":0}]},
         "evidence_requirements":["Command and raw test output"],"max_attempts":3,
         "timeout_seconds":600,"risk":"low","stop_conditions":["Runner unavailable"],
         "verification":{"mode":"multi_source","methods":["test runner","independent result inspection"],"independent":True}}
      ]
    }

class FakeGateway:
    provider="fake"
    model="planner-test"
    def __init__(self, content): self.content, self.calls = content, []
    def generate(self, messages, *, tools=None, options=None):
        self.calls.append({"messages":messages,"tools":tools,"options":options})
        return ModelResponse(content=self.content,provider=self.provider,model=self.model)

class PlanContractTests(unittest.TestCase):
    def check(self,p):
        return validate_plan(p,expected_objective="Build a tested component",
          available_capabilities=CAPS,available_skills=SKILLS,available_tools=TOOLS)
    def test_valid_dag(self): self.assertEqual(len(self.check(sample())["tasks"]),2)
    def test_duplicate_ids(self):
        p=sample(); p["tasks"][1]["id"]="inspect"
        with self.assertRaises(PlanContractError): self.check(p)
    def test_unknown_dependency(self):
        p=sample(); p["tasks"][1]["depends_on"]=["missing"]
        with self.assertRaises(PlanContractError): self.check(p)
    def test_cycle(self):
        p=sample(); p["tasks"][0]["depends_on"]=["test"]
        with self.assertRaises(PlanContractError): self.check(p)
    def test_unregistered_tool(self):
        p=sample(); p["tasks"][0]["allowed_tools"]=["shell.execute"]
        with self.assertRaises(PlanContractError): self.check(p)
    def test_unvalidated_skill(self):
        p=sample(); p["capability_assessment"]["selected_skills"]=["draft-skill"]
        with self.assertRaises(PlanContractError): self.check(p)
    def test_missing_acceptance(self):
        p=sample(); del p["tasks"][0]["acceptance"]
        with self.assertRaises(PlanContractError): self.check(p)
    def test_one_verification_method(self):
        p=sample(); p["tasks"][0]["verification"]["methods"]=["unit tests"]
        with self.assertRaises(PlanContractError): self.check(p)
    def test_gap_requires_research(self):
        p=sample(); p["capability_assessment"]["knowledge_gaps"]=["Unknown API"]
        with self.assertRaises(PlanContractError): self.check(p)
    def test_sufficient_requires_evidence(self):
        p=sample(); p["capability_assessment"]["known_capabilities"]=[]
        with self.assertRaises(PlanContractError): self.check(p)
    def test_research_requires_questions(self):
        p=sample(); a=p["capability_assessment"]
        a.update(status="partial",knowledge_gaps=["Unknown protocol"],
                 research_required=True,research_questions=[])
        with self.assertRaises(PlanContractError): self.check(p)

class ModelTaskPlannerTests(unittest.TestCase):
    def test_model_proposes_only_and_output_is_validated(self):
        gateway=FakeGateway(json.dumps(sample()))
        result=ModelTaskPlanner(gateway).plan("Build a tested component",
            available_capabilities=CAPS,available_skills=SKILLS,available_tools=TOOLS)
        self.assertEqual(result["schema"],PLAN_SCHEMA)
        self.assertIsNone(gateway.calls[0]["tools"])
        self.assertIn("Build a tested component",gateway.calls[0]["messages"][1]["content"])
    def test_non_json_is_rejected(self):
        with self.assertRaises(TaskPlannerError):
            ModelTaskPlanner(FakeGateway("Here is JSON {}")).plan("Build a tested component")
    def test_objective_cannot_be_changed(self):
        p=sample(); p["objective"]="Different objective"
        with self.assertRaises(TaskPlannerError):
            ModelTaskPlanner(FakeGateway(json.dumps(p))).plan("Build a tested component",
                available_capabilities=CAPS,available_skills=SKILLS,available_tools=TOOLS)

if __name__ == "__main__": unittest.main()
