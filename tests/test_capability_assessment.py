import unittest

from capability_assessment import (
    CapabilityAssessmentError,
    CapabilityInventory,
    validate_capability_catalog,
)


def entry(*, lifecycle="active", tools=None, skills=None, validation=None):
    return {
        "id": "network.diagnostics",
        "description": "Read-only network diagnostics",
        "required_tools": tools or ["network.snapshot"],
        "required_skills": skills or ["NETWORK_CONFIG_REVIEW"],
        "lifecycle": lifecycle,
        "validation": validation if validation is not None else {
            "contract_tests_passed": True,
            "scenario_tests_passed": True,
            "independent_review_passed": True,
            "security_review_passed": True,
            "provenance_recorded": True,
            "operator_approved": True,
        },
        "provenance": {"source": "operator-reviewed"},
    }


class CapabilityAssessmentTests(unittest.TestCase):
    def test_active_capability_requires_runtime_dependencies(self):
        inventory = CapabilityInventory({"network.diagnostics": entry()})
        result = inventory.assess(
            ["network.diagnostics"],
            available_tools=["network.snapshot"],
            active_skill_ids=["NETWORK_CONFIG_REVIEW"],
        )
        self.assertEqual(len(result["available"]), 1)
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["unknown"], [])

    def test_missing_tool_or_skill_blocks_capability(self):
        inventory = CapabilityInventory({"network.diagnostics": entry()})
        result = inventory.assess(
            ["network.diagnostics"],
            available_tools=[],
            active_skill_ids=[],
        )
        self.assertEqual(result["available"], [])
        self.assertEqual(result["missing"][0]["missing_tools"], ["network.snapshot"])
        self.assertEqual(result["missing"][0]["missing_skills"], ["NETWORK_CONFIG_REVIEW"])

    def test_unknown_capability_is_not_assumed_available(self):
        inventory = CapabilityInventory({})
        result = inventory.assess(
            ["pcap.analysis"],
            available_tools=["shell.exec"],
            active_skill_ids=["ANYTHING"],
        )
        self.assertEqual(result["unknown"], [
            {"id": "pcap.analysis", "reason": "not_in_capability_catalog"}
        ])

    def test_draft_capability_never_becomes_available(self):
        inventory = CapabilityInventory({
            "network.diagnostics": entry(lifecycle="validated")
        })
        result = inventory.assess(
            ["network.diagnostics"],
            available_tools=["network.snapshot"],
            active_skill_ids=["NETWORK_CONFIG_REVIEW"],
        )
        self.assertEqual(result["missing"][0]["reason"], "capability_not_active")

    def test_active_entry_requires_all_approval_gates(self):
        gates = {
            "contract_tests_passed": True,
            "scenario_tests_passed": True,
            "independent_review_passed": True,
            "security_review_passed": True,
            "provenance_recorded": True,
            "operator_approved": False,
        }
        with self.assertRaises(CapabilityAssessmentError):
            validate_capability_catalog({
                "network.diagnostics": entry(validation=gates)
            })

    def test_invalid_catalog_fields_fail_closed(self):
        item = entry()
        item["unexpected"] = True
        with self.assertRaises(CapabilityAssessmentError):
            validate_capability_catalog({"network.diagnostics": item})


if __name__ == "__main__":
    unittest.main()
