# Autonomous task control

The autonomous controller is an outer policy layer, not a second task engine.

## Composition

- `TaskPlanner` creates a strict, validated plan and converts it to governed task steps.
- `SupervisedStepExecutor` enforces deterministic acceptance checks, bounded retries,
  and the mandatory independent-evidence verification gate.
- `task_orchestrator.run_task` owns sequential execution, task lifecycle and per-step
  durable checkpoints.
- An explicit investigator callback analyzes failed task results and supplies findings
  as untrusted context to the next planning iteration.

The controller never grants tools. The planner's tool allowlists and the existing
ToolRuntime remain the authorization boundary. Skills and investigation findings do
not confer permissions.

## Stop policy

- A task is successful only when every step is completed, acceptance passes, and the
  evidence verifier returns `verified`.
- A blocked task is terminal for the controller. Approval requirements, missing
  verifier adapters, and indeterminate/rejected evidence cannot be bypassed by
  automatic replanning.
- Only a task marked `failed` is eligible for investigation and a new plan.
- Repeated identical plans, iteration/action/time budgets, invalid investigations,
  and missing verification stop the controller.
- Execution is sequential. No DAG or concurrent task execution is introduced.

## Persistence limitation

Each iteration is checkpointed by the existing task orchestrator under a deterministic
child task ID (`<parent>.iN`). This initial controller does not yet persist a separate
parent-controller checkpoint or automatically resume its investigation/replanning
phase after a process crash. An interrupted in-flight child task must use the existing
explicit reconciliation procedure; it must never be replayed blindly. Parent-level
resume is a follow-up capability and is not claimed by this implementation.

## Cold-test scope

Unit tests use deterministic fake planners, executors and verifiers. They validate
control flow, budget enforcement, stop conditions and integration contracts without
loading Ollama, making network calls, or authenticating real-world evidence sources.
