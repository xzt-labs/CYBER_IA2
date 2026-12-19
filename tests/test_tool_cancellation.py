import threading
import time
import unittest

from tool_runtime import (
    ToolExecutionCancelled,
    ToolExecutionContext,
    ToolRegistry,
    ToolRuntime,
    ToolSpec,
)


class ToolCancellationTests(unittest.TestCase):
    def _runtime(self, handler, *, supports_cancellation=True):
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="test.cooperative",
            description="Test cooperative cancellation.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handler,
            supports_cancellation=supports_cancellation,
        ))
        return ToolRuntime(registry)

    def test_cancelled_event_is_observed_before_handler_starts(self):
        invoked = []
        runtime = self._runtime(
            lambda args, context=None: invoked.append(True) or {"ok": True}
        )
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(ToolExecutionCancelled):
            runtime.invoke("tester", "test.cooperative", {}, cancellation_event=cancelled)
        self.assertEqual(invoked, [])

    def test_cooperative_handler_can_stop_at_safe_checkpoint(self):
        effects = []
        def handler(args, *, context: ToolExecutionContext):
            effects.append("started")
            context.check_cancelled()
            effects.append("committed")
            return {"ok": True}
        runtime = self._runtime(handler)
        cancelled = threading.Event()
        def cancel_at_checkpoint(args, *, context: ToolExecutionContext):
            effects.append("started")
            cancelled.set()
            context.check_cancelled()
            effects.append("committed")
            return {"ok": True}
        runtime = self._runtime(cancel_at_checkpoint)
        with self.assertRaises(ToolExecutionCancelled):
            runtime.invoke("tester", "test.cooperative", {}, cancellation_event=cancelled)
        self.assertEqual(effects, ["started"])

    def test_expired_deadline_prevents_handler_invocation(self):
        invoked = []
        runtime = self._runtime(
            lambda args, context=None: invoked.append(True) or {"ok": True}
        )
        with self.assertRaises(ToolExecutionCancelled):
            runtime.invoke("tester", "test.cooperative", {},
                           deadline=time.monotonic() - 1)
        self.assertEqual(invoked, [])

    def test_legacy_handler_contract_remains_compatible(self):
        runtime = self._runtime(
            lambda args: {"value": args.get("value", 7)},
            supports_cancellation=False,
        )
        self.assertEqual(
            runtime.invoke("tester", "test.cooperative", {}),
            {"value": 7},
        )

    def test_cancellation_support_flag_must_be_boolean(self):
        with self.assertRaises(ValueError):
            ToolSpec(
                name="test.invalid",
                description="Invalid cancellation flag.",
                input_schema={"type": "object"},
                handler=lambda args: {},
                supports_cancellation=1,
            )

    def test_cancellation_handler_must_accept_context_keyword(self):
        with self.assertRaisesRegex(ValueError, "must accept"):
            ToolSpec(
                name="test.invalid",
                description="Invalid cancellation handler.",
                input_schema={"type": "object"},
                handler=lambda args: {},
                supports_cancellation=True,
            )


if __name__ == "__main__":
    unittest.main()
