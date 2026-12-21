# Capability acquisition and recovery lifecycle

## Purpose

Allow CYBER_IA2 to identify a missing capability, request a candidate procedure or implementation, validate it, test it, and make it available only after independent checks and explicit approval.

This lifecycle extends the existing planner, skill registries, tool runtime, supervisor, evidence verifier, and execution ledger. It must not create a parallel execution path or bypass existing authorization.

## Existing foundations

- `TaskPlanner` already receives the active skill catalog, tool allowlist, and informational audit-skill candidates. Its plan contract includes `knowledge_assessment.gaps` and each step's `required_capabilities`.
- `plan_validator.py` deterministically rejects unknown skills, unavailable tools, missing skill tools, invalid acceptance checks, and invalid role assignments.
- `SkillRegistry` exposes existing playbooks as templates and explicitly does not treat them as proof of capability.
- `AuditSkillRegistry` exposes audit packages as selectable only when lifecycle, validation gates, package digests, and an Ed25519 operator approval all verify. Drafts remain non-selectable.
- `ToolRuntime` executes only explicitly registered handlers, checks agent allowlists, validates arguments, and requires a one-use signed approval for tools configured as approval-required.
- `AutonomousTaskController` uses an injected investigator callback. It does not itself provide an Internet or OpenAI connection. It does not automatically investigate policy-blocked tasks.
- `experience_integration.py` records supervised outcomes; it does not mutate Skills, train models, or promote playbooks.

## Capability types

Keep three types separate:

1. **Procedure/knowledge Skill**: declarative instructions and acceptance criteria that use already registered tools. It cannot execute code or grant permissions.
2. **Tool adapter**: reviewed implementation that adds a new operation to `ToolRegistry`. A Skill cannot create, register, or authorize one by itself.
3. **External service integration**: an explicitly configured provider adapter with credentials, network policy, quotas, timeouts, and audit records.

A missing tool must remain blocked even if a generated Skill describes how to use that tool.

## Required lifecycle

1. **Assess**: deterministically compare a task's required capabilities with the configured capability inventory, active Skills, and tools actually discoverable by the assigned agent. Unknown or ambiguous mappings are reported as unknown, never assumed available.
2. **Request**: create a bounded acquisition request containing the objective, missing capability, existing interfaces, constraints, available test fixtures, and forbidden actions.
3. **Research/generate**: an optional OpenAI Responses API adapter may consult a model and hosted `web_search`. The API credential is read from the process environment or a secret provider; it is never embedded in source, prompts, logs, or reports. Responses and URL citations are retained as untrusted provenance.
4. **Acquire**: fetch only explicitly selected HTTPS resources through a bounded downloader. Enforce host policy, redirect policy, byte/time limits, content type checks, SHA-256, and quarantine storage. Do not execute archives or install dependencies during acquisition.
5. **Validate**: parse a versioned declarative Skill contract; reject unknown fields, path traversal, undeclared tools, missing provenance, and attempts to grant permissions. Store candidates outside the active catalog.
6. **Test**: run deterministic contract tests and scenario tests against fixtures and existing authorized tools. If executable adapter code is proposed, it follows a separate implementation/review path and runs only in an OS-isolated test environment with no secrets and no network by default.
7. **Verify**: an independent verifier checks test evidence, expected outcomes, negative cases, scope adherence, package hashes, and reproducibility. The creator/model cannot approve its own output.
8. **Approve/promote**: require explicit operator approval and a signature bound to the exact package hashes and validation report. Promotion must reuse the existing signed activation pattern or a generalized equivalent. Approval never grants tools; tool permissions remain separately configured in `ToolRegistry`.
9. **Observe/revoke**: record every use, failure, version, model, tool, and evidence reference. Disable a candidate on integrity mismatch or policy violation. Keep prior versions and a rollback path.

## States

`proposed -> acquired -> validated -> approved -> active`

Failure paths are `rejected`, `disabled`, and `deprecated`. A transition requires evidence and is not inferred from a model response. `acquired` does not mean safe; `validated` does not mean approved; `approved` does not grant permissions.

## Correction and learning loop

For each failed task, record:
- the unmet capability and exact failure class;
- the model, prompt/version, tools discovered, and skill version;
- the failed acceptance check and evidence references;
- whether the cause was missing knowledge, missing tool, permission denial, environment constraint, model error, or insufficient evidence;
- the correction proposed and the regression case that must pass next time.

Use this history to prioritize future acquisition requests. Do not automatically rewrite active Skills or alter model weights from a single failure. A correction becomes a new candidate version and must pass the same gates.

## OpenAI integration boundary

The current code has a provider-neutral `ModelGateway` contract and an injected investigator callback, but the inspected composition root builds an Ollama gateway. There is no verified OpenAI Responses adapter in this branch. The official Responses API supports hosted web search through `tools: [{"type":"web_search"}]` and returns source URL annotations; CYBER must preserve these citations as provenance and treat returned content as untrusted input.

## First implementation increments

1. Add a deterministic capability inventory/gap assessment contract without changing tool permissions.
2. Add a quarantined declarative Skill candidate store with provenance, hashes, state transitions, and rejection of undeclared tools.
3. Add an OpenAI Responses investigator adapter with optional web search, strict time/token/tool budgets, citation extraction, and fake-transport tests.
4. Add a bounded HTTPS acquisition adapter and scenario-test runner.
5. Integrate candidate validation with the existing signed activation gate; never activate or grant tools automatically.
6. Run cold tests, then local integration tests, then the full suite. Do not claim the lifecycle is operational until all stages have real evidence.

## Non-goals and safety invariants

- No arbitrary shell execution, dynamic imports, or execution of downloaded code.
- No automatic package installation.
- No secret exposure to generated Skills, external pages, or subprocesses.
- No self-approval, silent permission expansion, or automatic bypass of blocked tasks.
- No claim that a playbook, Skill, citation, or model answer proves a capability.
- No modification of the main branch or merging without explicit approval.
