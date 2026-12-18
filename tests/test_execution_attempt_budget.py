import unittest

from execution_attempt_budget import ExecutionAttemptBudget


class FakeExecutor:
    def __init__(self, result=None):
        self.calls = 0
        self.result = result or {"status": "failed"}

    def execute(self, task, step):
        self.calls += 1
        return dict(self.result)


class ExecutionAttemptBudgetTests(unittest.TestCase):
    def test_counts_failed_invocations(self):
        executor = FakeExecutor()
        budget = ExecutionAttemptBudget(executor, max_attempts=2)
        budget.execute({}, {})
        budget.execute({}, {})
        self.assertEqual(budget.attempts, 2)
        self.assertEqual(executor.calls, 2)
        self.assertTrue(budget.exhausted)

    def test_blocks_invocation_after_budget(self):
        executor = FakeExecutor()
        budget = ExecutionAttemptBudget(executor, max_attempts=1)
        first = budget.execute({}, {})
        second = budget.execute({}, {})
        self.assertEqual(first["status"], "failed")
        self.assertEqual(second["reason"], "global_execution_attempt_budget_exhausted")
        self.assertEqual(executor.calls, 1)
        self.assertEqual(budget.attempts, 1)

    def test_successful_final_attempt_remains_successful(self):
        executor = FakeExecutor({"status": "completed"})
        budget = ExecutionAttemptBudget(executor, max_attempts=1)
        result = budget.execute({}, {})
        self.assertEqual(result["status"], "completed")
        self.assertTrue(budget.exhausted)


if __name__ == "__main__":
    unittest.main()
