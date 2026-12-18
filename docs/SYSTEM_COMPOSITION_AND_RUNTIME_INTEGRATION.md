# System composition and runtime integration

## Scope

This document describes the executable integration path assembled by `system_composition.py`. It reuses the existing planner, orchestrator, supervisor, executor, verifier, checkpoint, ledger, and tool-runtime components. It does not enable Audit Team A, promote Skills, or configure external trust providers.

## Runtime path

1. `TaskPlanner` calls the planning-only model gateway and validates the returned plan against the deterministic plan contract, available tool allowlist, skill catalog, dependencies, acceptance checks, and per-step limits.
2. `TaskPlanner.to_task_steps()` preserves `agent_role`, `allowed_tools`, `skill_ids`, `expected_evidence`, `verification`, `acceptance`, and per-step budgets.
3. `RoleBasedStepExecutor` selects the exact executor registered for `agent_role`. Unknown or missing roles return blocked; there is no default fallback unless a caller explicitly configures one.
4. The selected `ToolEnabledAgentExecutor` still applies its own agent identity, runtime registry, per-step allowlist, approval policy, model-turn, tool-call, and time limits. Role selection does not grant permissions.
5. `ExecutionAttemptBudget` counts every invocation of the selected step executor, including failed calls and supervisor retries. The controller's `action_count` is retained for compatibility and is explicitly measured in `executor_invocations`; `executor_attempt_count` is the clearer alias. Model turns and tool calls remain separately bounded by the specialist executor's own per-step ceilings.
6. `SupervisedStepExecutor` evaluates deterministic acceptance checks. When the step requires independent verification, it passes the complete executor result to the configured verifier. A task cannot pass merely because the executor returned status=completed.
7. `IndependentEvidenceVerifier` requires a source-authenticator adapter. The executor may return a structured JSON `claims` array, but all evidence fields supplied by the model remain untrusted until independently authenticated by that adapter.
8. `TaskOrchestrator` persists task transitions and step results, and refuses to replay an in-flight operation after a crash without explicit reconciliation.

## Evidence response contract

When `verification.required` is true, the executor prompt requests a single JSON object containing a `claims` array. Each claim contains `id`, `statement`, and `evidence`. Each evidence item contains `source_id`, `independence_group`, `method`, `observed_at`, `content`, `sha256`, and `relation`.

The executor extracts only the structured claims array from the model's JSON response. It does not authenticate the evidence, certify source independence, or manufacture missing claims. Non-JSON or unstructured output has no claims and therefore cannot pass the independent evidence gate.

The source authenticator must independently retrieve or validate the declared source and bind it to the claim. A production source authenticator is not supplied by this composition root.

## Specialist configuration

Callers provide an explicit mapping such as:

- `planner` -> planner/executor adapter;
- `researcher` -> research executor with only approved research tools;
- `coder` -> coding executor with only workspace tools;
- `verifier` -> independent verifier adapter, if a verifier role is explicitly used as a task executor.

These are role names, not hard-coded model names. A deployment may map roles to different providers/models, but each executor must be constructed with its own agent identity, ToolRuntime, allowlists, and budgets. The planner cannot select arbitrary executors or expand their tool permissions.

## Composition API

`build_autonomous_controller()` accepts:
- a planner model gateway;
- a non-empty mapping of role names to configured step executors;
- a configured independent evidence verifier;
- a separate investigator callback;
- planner and controller options.

It constructs the existing `TaskPlanner`, `RoleBasedStepExecutor`, and `AutonomousTaskController`. It does not create a second task orchestrator or executor implementation.

## Explicit non-goals and remaining gates

- This does not connect a real web research provider. Research-required plans remain blocked unless a configured research adapter is present and assigned.
- This does not make the orchestrator parallel; dependencies are still executed sequentially.
- This does not automatically fail over between models. A role maps to one configured executor for the duration of the composition.
- This does not make local SQLite/checkpoint files rollback-resistant or remotely persistent.
- This does not integrate activation-keyring trust with the Skill registry. Audit Team A and its Skills remain disabled.
- This does not provide a real source-authentication adapter, trusted-time authority, checkpoint service, attestor, or lab isolation measurement.

Experience history is optional at the API boundary: pass an initialized `ExecutionLedger` through `controller_options={"ledger": ledger}` to persist structured outcomes. If no ledger is supplied, the controller does not claim to have recorded experience.

## Validation

Cold tests cover exact role dispatch, fail-closed unknown roles, attempt accounting across retries, composition construction, and structured claims extraction. CI additionally runs external-effect recovery, attestor trust, and Audit Team A disabled-state suites. Passing these tests establishes code-level integration only, not production provider guarantees.
