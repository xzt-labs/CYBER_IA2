import json
import unittest
from pathlib import Path
from skill_contract import validate_skill_spec

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills" / "audit-team-a"
EXPECTED = {"AUDIT_SCOPE", "ASSET_INVENTORY", "WEB_APP_REVIEW", "API_SECURITY_REVIEW",
            "NETWORK_CONFIG_REVIEW", "VULN_TRIAGE", "CONTROLLED_VALIDATION", "EVIDENCE_REPORTING"}


class AuditTeamASkillTests(unittest.TestCase):
    def test_catalog(self):
        data = json.loads((SKILLS / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual({x["id"] for x in data["skills"]}, EXPECTED)
        self.assertEqual(data["lifecycle"], "draft")
        self.assertEqual(data["activation"], "none")

    def test_manifests_validate_and_are_inactive(self):
        fields = {"schema", "schema_version", "id", "version", "name", "description", "objective",
                  "inputs", "steps", "outputs", "acceptance", "allowed_tools", "safety_constraints"}
        found = set()
        for path in SKILLS.glob("*/manifest.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            spec = validate_skill_spec({k: v for k, v in data.items() if k in fields})
            found.add(spec["id"])
            self.assertEqual(data["lifecycle"], "draft")
            self.assertFalse(data["executable"])
            self.assertFalse(data["permissions_granted"])
            self.assertIn(spec["id"], path.with_name("SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(found, EXPECTED)

    def test_controlled_validation_is_lab_only_and_authorized(self):
        data = json.loads((SKILLS / "controlled_validation" / "manifest.json").read_text())
        text = " ".join(data["steps"] + data["safety_constraints"]).lower()
        self.assertIn("autorización", text)
        self.assertIn("laboratorio", text)
        self.assertIn("bloquear", text)

    def test_scope_blocks_missing_or_expired_authorization(self):
        data = json.loads((SKILLS / "audit_scope" / "manifest.json").read_text())
        text = " ".join(data["steps"] + data["acceptance"]).lower()
        self.assertIn("autorización", text)
        self.assertIn("expirado", text)

    def test_all_skills_have_safety_constraints(self):
        for path in SKILLS.glob("*/manifest.json"):
            data = json.loads(path.read_text())
            self.assertTrue(data["safety_constraints"])


if __name__ == "__main__":
    unittest.main()
