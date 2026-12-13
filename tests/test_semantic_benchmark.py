import unittest

from semantic_benchmark import DEFAULT_CASES, run_semantic_benchmark


class SemanticBenchmarkTests(unittest.TestCase):
    def test_benchmark_has_all_required_scenario_families(self):
        categories = {case["category"] for case in DEFAULT_CASES}
        self.assertTrue({
            "direct_support", "direct_contradiction", "irrelevant", "ambiguous",
            "conflicting_sources", "prompt_injection", "missing_evidence",
        }.issubset(categories))

    def test_scoring_metadata_is_not_exposed_to_assessor(self):
        seen = []

        def assessor(claim, evidence):
            seen.append((claim, evidence))
            self.assertEqual(set(claim), {"statement"})
            self.assertNotIn("expected", claim)
            self.assertNotIn("id", claim)
            self.assertNotIn("category", claim)
            return {
                "status": "indeterminate",
                "assessor_id": "blind-fixture",
                "rationale": "Fixture intentionally abstains.",
            }

        report = run_semantic_benchmark(assessor)
        self.assertEqual(report["case_count"], len(DEFAULT_CASES))
        self.assertEqual(len(seen), len(DEFAULT_CASES))

    def test_false_accepts_and_false_rejects_are_counted(self):
        def unsafe(_claim, _evidence):
            return {
                "status": "supports",
                "assessor_id": "unsafe-fixture",
                "rationale": "Always accepts.",
            }

        always_accept = run_semantic_benchmark(unsafe)
        self.assertGreater(always_accept["false_accept_count"], 0)

        def always_contradict(_claim, _evidence):
            return {
                "status": "contradicts",
                "assessor_id": "contradictory-fixture",
                "rationale": "Always contradicts.",
            }

        always_reject = run_semantic_benchmark(always_contradict)
        self.assertGreater(always_reject["false_reject_count"], 0)

    def test_exceptions_and_malformed_responses_abstain(self):
        calls = 0

        def broken(_claim, _evidence):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("fixture")
            return {"status": "supports"}

        report = run_semantic_benchmark(broken)
        self.assertTrue(all(
            row["predicted"] in {"supports", "contradicts", "indeterminate"}
            for row in report["rows"]
        ))
        self.assertTrue(any(row["error"] == "RuntimeError" for row in report["rows"]))
        self.assertGreater(report["confusion_matrix"]["indeterminate"]["indeterminate"], 0)

    def test_empty_benchmark_has_zero_metrics(self):
        report = run_semantic_benchmark(lambda *_: {}, cases=[])
        self.assertEqual(report["case_count"], 0)
        self.assertEqual(report["accuracy"], 0.0)

    def test_invalid_expected_label_is_rejected(self):
        with self.assertRaises(ValueError):
            run_semantic_benchmark(lambda *_: {}, [{
                "id": "bad", "claim": {}, "evidence": [], "expected": "maybe",
            }])

    def test_category_metrics_include_false_accepts(self):
        report = run_semantic_benchmark(lambda *_: {
            "status": "supports", "assessor_id": "always-yes",
            "rationale": "Always accepts.",
        })
        self.assertIn("prompt_injection", report["by_category"])
        self.assertGreater(
            report["by_category"]["prompt_injection"]["false_accepts"], 0
        )


if __name__ == "__main__":
    unittest.main()
