import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from execution_resource_budget import (
    ResourceBudget, ResourceBudgetError, ResourceBudgetExhausted,
)


class ResourceBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "private" / "budget.sqlite3"

    def make_budget(self, budget_id="test", *, model_turns=4, tool_calls=3,
                    tokens=None, max_tokens_per_call=None):
        return ResourceBudget(
            budget_id,
            {"model_turns": model_turns, "tool_calls": tool_calls, "tokens": tokens},
            path=self.path,
            max_tokens_per_call=max_tokens_per_call,
        )

    def test_atomic_reserve_and_settle_counts_actual_usage(self):
        budget = self.make_budget(tokens=100, max_tokens_per_call=64)
        budget.reserve_model_turn("model:1")
        budget.settle_model_turn("model:1", {"tokens": 27})
        budget.reserve_tool_call("tool:1")
        budget.settle_tool_call("tool:1")
        snapshot = budget.snapshot()
        self.assertEqual(snapshot["used"], {
            "model_turns": 1, "tool_calls": 1, "tokens": 27,
        })
        self.assertEqual(snapshot["remaining"], {
            "model_turns": 3, "tool_calls": 2, "tokens": 73,
        })
        self.assertEqual(snapshot["inflight"], [])
        self.assertEqual(snapshot["unmetered_token_operations"], 0)

    def test_unsettled_reservation_survives_reopen_and_blocks_replay(self):
        budget = self.make_budget(model_turns=1)
        budget.reserve_model_turn("model:crash")
        reopened = self.make_budget(model_turns=1)
        self.assertEqual(len(reopened.snapshot()["inflight"]), 1)
        with self.assertRaises(ResourceBudgetExhausted):
            reopened.reserve_model_turn("model:after-crash")
        with self.assertRaisesRegex(ResourceBudgetError, "replay"):
            reopened.reserve_model_turn("model:crash")

    def test_unknown_token_usage_charges_full_reservation_and_is_marked_unknown(self):
        budget = self.make_budget(model_turns=2, tokens=100, max_tokens_per_call=40)
        budget.reserve_model_turn("model:unknown")
        budget.settle_model_turn("model:unknown", None)
        snapshot = budget.snapshot()
        self.assertEqual(snapshot["used"]["tokens"], 40)
        self.assertEqual(snapshot["unmetered_token_operations"], 1)

    def test_policy_cannot_be_changed_on_resume(self):
        self.make_budget(model_turns=2)
        with self.assertRaisesRegex(ResourceBudgetError, "differs"):
            self.make_budget(model_turns=3)

    def test_concurrent_reservations_cannot_overspend(self):
        budget = self.make_budget(model_turns=1)
        def reserve(index):
            try:
                budget.reserve_model_turn(f"concurrent:{index}")
                return "reserved"
            except ResourceBudgetExhausted:
                return "blocked"
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(reserve, range(8)))
        self.assertEqual(results.count("reserved"), 1)
        self.assertEqual(results.count("blocked"), 7)
        self.assertEqual(budget.snapshot()["used"]["model_turns"], 1)

    def test_duplicate_operation_id_with_different_payload_is_rejected(self):
        budget = self.make_budget()
        budget.reserve("operation:1", "model_turn", {"model_turns": 1})
        with self.assertRaisesRegex(ResourceBudgetError, "replay"):
            budget.reserve("operation:1", "tool_call", {"tool_calls": 1})

    def test_token_limit_requires_pre_inference_reservation_ceiling(self):
        with self.assertRaisesRegex(ResourceBudgetError, "max_tokens_per_call"):
            ResourceBudget(
                "invalid-token-budget",
                {"model_turns": 1, "tool_calls": 1, "tokens": 100},
                path=self.path,
            )

    def test_rejects_boolean_and_negative_resource_counts(self):
        budget = self.make_budget()
        for amounts in ({"model_turns": True}, {"tokens": -1}):
            with self.subTest(amounts=amounts), self.assertRaises(ResourceBudgetError):
                budget.reserve("bad:" + str(amounts), "test", amounts)

    def test_operation_status_reports_inflight_and_settled(self):
        budget = self.make_budget()
        budget.reserve_tool_call("tool:status")
        self.assertEqual(budget.operation_status("tool:status")["status"], "reserved")
        budget.settle_tool_call("tool:status")
        self.assertEqual(budget.operation_status("tool:status")["status"], "settled")

    def test_settlement_requires_a_live_reservation(self):
        budget = self.make_budget()
        with self.assertRaisesRegex(ResourceBudgetError, "unsettled reservation"):
            budget.settle_tool_call("missing")


    def test_reopen_preserves_usage_and_does_not_reset_remaining_capacity(self):
        budget = self.make_budget(model_turns=1, tool_calls=1)
        budget.reserve_tool_call("tool:one")
        budget.settle_tool_call("tool:one")
        reopened = self.make_budget(model_turns=1, tool_calls=1)
        self.assertEqual(reopened.snapshot()["used"]["tool_calls"], 1)
        with self.assertRaises(ResourceBudgetExhausted):
            reopened.reserve_tool_call("tool:two")

    def test_operation_ids_are_scoped_to_budget_identity(self):
        first = self.make_budget("first-budget", model_turns=1)
        second = self.make_budget("second-budget", model_turns=1)
        first.reserve_model_turn("same-operation")
        second.reserve_model_turn("same-operation")
        self.assertEqual(first.snapshot()["used"]["model_turns"], 1)
        self.assertEqual(second.snapshot()["used"]["model_turns"], 1)

if __name__ == "__main__":
    unittest.main()
