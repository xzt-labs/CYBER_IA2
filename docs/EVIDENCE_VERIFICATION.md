# Evidence verification and consolidation

## Consolidated architecture

The current branch is based on the validated sequential planner/execution stack.
It preserves the existing task contract, checkpoint/reconciliation behavior,
tool runtime, deterministic acceptance comparator, supervisor and append-only
execution ledger. It does not merge historical branches wholesale.

The independent evidence verifier adds a separate evidence trust boundary:

1. The executor proposes claims and evidence envelopes.
2. A source-authenticator adapter independently retrieves or checks the
   referenced source. Executor-provided provenance fields are untrusted.
3. Evidence content is checked against its SHA-256 digest.
4. Distinct independence groups are counted, not merely distinct URLs or IDs.
5. Each claim becomes `verified`, `rejected`, or `indeterminate`.
6. A missing adapter, failed authentication, insufficient independent sources,
   malformed evidence, or unresolved conflict cannot produce a verified result.

## Evidence envelope

Each claim has a unique `id`, a non-empty `statement`, and an `evidence` list.
Each evidence item declares `source_id`, `independence_group`, `method`,
timezone-aware `observed_at`, JSON `content`, `sha256`, and a relation
(`supports` or `contradicts`).

The digest proves only that the submitted content matches its digest. The
source-authenticator must independently establish source identity, content,
integrity, and provenance. It must not trust the executor's declaration.

Two records from the same independence group count as one source. Independent
contradictions at the configured threshold reject the claim. A mixed or
insufficient record is indeterminate, never silently accepted.

## Integration contract

Planner-produced steps carry a verification requirement. The supervised executor
must be configured with an evidence verifier; otherwise it blocks the step.
Deterministic acceptance checks remain necessary but are not treated as proof
of truth. Existing legacy/manual steps can opt into the same gate by setting
`verification.required: true`.

The verifier does not itself browse the web, access host state, or establish
truth without a trusted source adapter. The adapter must bind evidence to the
claim context and independently validate the relation; otherwise it must return
false. A boolean authenticator is a trust boundary, not proof that the adapter is
correctly implemented. No generic verifier can infer source
independence from URLs alone; the adapter/operator must define independence
groups based on ownership and origin.

## Historical work retained as design input

- The autonomous goal loop contributes bounded plan/execute/verify/investigate
  iteration and checkpoint-before-resume principles.
- Host/network diagnostics contribute concrete read-only probes for their own
  domains, not a universal truth oracle.
- The older planner proposal contributes capability-gap and evidence planning
  requirements, but its incompatible plan-v1 structure is not copied into the
  active planner contract.
- The active planner's sequential execution, per-step allowlists and budgets
  remain authoritative until a separately designed and tested DAG executor exists.

## Limits

This engine verifies evidence envelopes only when a trusted adapter authenticates
sources. It cannot prove mathematical truth, scientific validity, code correctness,
or real-world facts without domain-specific verification methods. A green test
suite proves only the tests that actually ran.
