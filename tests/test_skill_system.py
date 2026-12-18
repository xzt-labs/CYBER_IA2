import json
import tempfile
import unittest
from pathlib import Path

from skill_builder import (
    SkillBuilderError, build_candidate, evaluate_promotion_evidence,
    render_skill_markdown,
)
from skill_contract import SKILL_SCHEMA, SkillContractError, validate_skill_spec
from skill_registry import SkillRegistry, SkillRegistryError


def valid_spec():
    return {
        "schema": SKILL_SCHEMA,
        "schema_version": 1,
        "id": "WEB_AUDIT",
        "version": "0.1.0",
        "name": "Auditoría web pasiva",
        "description": "Procedimiento de reconocimiento y revisión documental.",
        "objective": "Evaluar una aplicación dentro del alcance autorizado.",
        "inputs": ["objetivo", "alcance autorizado", "restricciones"],
        "steps": ["Validar el alcance.", "Recopilar evidencia pública.", "Verificar y reportar."],
        "outputs": ["inventario", "registro de hallazgos", "informe"],
        "acceptance": ["Cada afirmación tiene evidencia.", "Los pendientes se identifican."],
        "allowed_tools": ["workspace.read_text"],
        "safety_constraints": ["No probar activos fuera del alcance.", "No ejecutar código de la Skill."],
    }


class SkillContractTests(unittest.TestCase):
    def test_accepts_valid_declarative_skill(self):
        self.assertEqual(validate_skill_spec(valid_spec())["id"], "WEB_AUDIT")

    def test_rejects_unknown_fields_and_missing_safety_constraints(self):
        spec = valid_spec()
        spec["python"] = "arbitrary code"
        with self.assertRaises(SkillContractError):
            validate_skill_spec(spec)
        spec = valid_spec()
        del spec["safety_constraints"]
        with self.assertRaises(SkillContractError):
            validate_skill_spec(spec)

    def test_rejects_invalid_identifier_and_version(self):
        spec = valid_spec()
        spec["id"] = "../escape"
        with self.assertRaises(SkillContractError):
            validate_skill_spec(spec)
        spec = valid_spec()
        spec["version"] = "latest"
        with self.assertRaises(SkillContractError):
            validate_skill_spec(spec)

    def test_rejects_tools_outside_agent_allowlist(self):
        with self.assertRaisesRegex(SkillContractError, "unavailable tools"):
            validate_skill_spec(valid_spec(), available_tools={"workspace.list_files"})

    def test_rejects_string_as_tool_allowlist(self):
        with self.assertRaisesRegex(SkillContractError, "not a string"):
            validate_skill_spec(valid_spec(), available_tools="workspace.read_text")

    def test_rejects_duplicate_steps(self):
        spec = valid_spec()
        spec["steps"].append(spec["steps"][0])
        with self.assertRaises(SkillContractError):
            validate_skill_spec(spec)


class SkillRegistryTests(unittest.TestCase):
    def test_reads_existing_playbook_catalog_without_granting_permissions(self):
        registry = SkillRegistry()
        templates = registry.list_templates()
        self.assertTrue(templates)
        self.assertTrue(all(item["lifecycle"] == "template" for item in templates))
        self.assertTrue(all(item["grants_permissions"] is False for item in templates))
        self.assertIn("WEB-RESEARCH", registry.as_catalog())

    def test_unknown_skill_is_rejected(self):
        with self.assertRaises(SkillRegistryError):
            SkillRegistry().get_template("NOT-A-SKILL")


class SkillBuilderTests(unittest.TestCase):
    def test_builds_immutable_non_executable_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            result = build_candidate(valid_spec(), directory, available_tools={"workspace.read_text"})
            package = Path(result["package_path"])
            manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["lifecycle"], "draft")
            self.assertFalse(manifest["executable"])
            self.assertFalse(manifest["permissions_granted"])
            self.assertIn("Activation policy", (package / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((package / "VALIDATION.json").read_text())["status"],
                             "candidate_only")
            with self.assertRaises(SkillBuilderError):
                build_candidate(valid_spec(), directory)

    def test_rejects_candidate_outside_tool_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(SkillBuilderError):
                build_candidate(valid_spec(), directory, available_tools=set())

    def test_promotion_requires_every_explicit_gate(self):
        evidence = {key: True for key in (
            "cold_tests_passed", "regression_tests_passed", "independent_review_passed",
            "security_review_passed", "documentation_complete", "provenance_recorded",
            "operator_approved",
        )}
        result = evaluate_promotion_evidence(evidence)
        self.assertTrue(result["eligible"])
        self.assertFalse(result["activation_performed"])
        evidence["operator_approved"] = False
        result = evaluate_promotion_evidence(evidence)
        self.assertFalse(result["eligible"])
        self.assertIn("operator_approved", result["failed_checks"])

    def test_missing_promotion_evidence_is_not_assumed_true(self):
        with self.assertRaises(SkillBuilderError):
            evaluate_promotion_evidence({"cold_tests_passed": True})


if __name__ == "__main__":
    unittest.main()
