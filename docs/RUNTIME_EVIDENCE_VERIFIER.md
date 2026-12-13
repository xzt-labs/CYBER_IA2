# Runtime evidence-verifier composition

## Explicit composition

`build_independent_evidence_verifier(adapters)` accepts only adapters supplied
by the application/operator. It creates an `EvidenceSourceRegistry` and binds
its `authenticate` method to `IndependentEvidenceVerifier`. An empty adapter
set is rejected. The model cannot register adapters or choose the registry.

`build_supervised_ollama_workspace_agent(..., evidence_source_adapters=...)`
composes the Ollama workspace executor with `SupervisedStepExecutor` and the
configured independent verifier. Steps with `verification.required=true`
must pass both their deterministic acceptance checks and source authentication.
If the evidence is missing, unauthenticated, stale, or below the configured
independence threshold, the supervisor does not mark the step complete.

The returned supervisor exposes `agent_executor`, `evidence_verifier`, and
`evidence_sources` for application lifecycle management. Close
`evidence_sources` when retiring the agent; this closes adapters that expose
a `close()` method. The caller remains responsible for source-root selection
and for assigning independence groups based on real administrative control.

## Security boundary

Evidence adapters are not model tools. No network access or arbitrary source
selection is added. Existing workspace/network tool permissions remain
unchanged. The source registry is configured by the trusted application layer,
not by planner or executor output.

## Limits

The current local-file adapter authenticates configured file content and
provenance. It does not perform semantic entailment, establish truth, or prove
that sources are epistemically independent merely because configuration uses
different identifiers. Domain-specific semantic evaluators remain necessary.
