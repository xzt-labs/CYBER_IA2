# Trust-store persistence and anti-rollback conformance

## Status

Provider-neutral acceptance contract only. It does not implement or select a database, cloud service, HSM, quorum witness, identity provider, or trusted-time authority. Current in-memory fixtures are test doubles. No real-lab use is approved.

A backend is not persistent merely because it writes to a database or returns success from CAS. It must demonstrate the semantics below under process crashes, host restarts, failover, stale replicas, concurrent writers, backup restoration, and ambiguous responses.

## Trust domains and state separation

Use distinct namespaces and independently administered storage domains for:
- issuer-key trust checkpoint;
- operator-registry checkpoint;
- attestor-trust checkpoint;
- trusted-time sequence;
- activation-keyring checkpoint;
- activation-key revocation tombstones.

Do not reuse one namespace, credential, administrative plane, backup/restore policy, or failure domain to satisfy two logically independent stores. The activation-keyring revision checkpoint and revocation tombstone ledger must remain separate. A separate object or table in the same database is not, by itself, administrative or failure-domain independence.

For each 2-of-3 quorum, the three replicas must have independently verifiable administrative ownership, credentials, deployment, storage durability, backup/restore controls, and audit records. Three endpoints backed by one database cluster or one cloud administrator are one failure domain, not three independent witnesses.

A quorum may tolerate one unavailable or stale replica only when two replicas agree on the same highest committed value. A higher minority value, conflicting fingerprints at the highest revision, malformed successful response, or fewer than two matching replicas is an integrity failure and must block. Never select a replica by wall-clock timestamp.

## Required backend semantics

Every implementation must provide authenticated, namespace-scoped reads and atomic compare-and-set (CAS).

### Read
- Return the latest committed state for the namespace, not a cache or eventually consistent replica.
- Authenticate caller and response; bind the response to requested namespace and schema.
- Distinguish transport failure from a successful but malformed or unauthenticated response. Both block; malformed success is an integrity incident.
- Never create genesis implicitly. Missing state is not equivalent to revision zero.
- Preserve exact revision, sequence, fingerprint, and payload fields required by the protocol.

### CAS
- Atomically compare the expected revision/sequence and commit the new revision/sequence plus fingerprint; for revocation tombstones, commit the complete cumulative sorted revocation set.
- Reject stale expected values and non-monotonic updates.
- A successful response means durably committed to the service's documented failure model, not merely accepted by a front end or queued for replication.
- Return a literal boolean at the adapter boundary. Unknown, malformed, timed-out, or lost responses are ambiguous and must not be converted to success.
- A timeout after request submission is an unknown outcome. The caller must perform an authenticated read and accept only the exact expected state; otherwise remain blocked and invoke the incident runbook.
- Require exact read-after-write confirmation from the authoritative read path. For quorum clients, at least two independent replicas must confirm the exact target state.

### Durability and anti-rollback

The provider must demonstrate:
- survival across client-process termination and restart;
- survival across service-node restart and supported failover;
- behavior during partition, delayed replication, and concurrent CAS;
- backup and restore behavior, including restoration of an older snapshot;
- protection against an administrator restoring an older database, volume, object version, or replica image;
- authenticated audit events for genesis, writes, failed CAS, restore, failover, key/credential changes, and administrative recovery;
- independent administrative separation for replicas and trust domains;
- retention and recovery of revocation tombstones without deletion or truncation.

A transaction, write-ahead log, object version, or ordinary backup does not establish anti-rollback by itself. The system needs an independently protected monotonic witness or equivalent control that a restored data plane cannot also roll back. If the same administrator can roll back both data and its only checkpoint, anti-rollback is unproven.

## Mandatory conformance scenarios

Run these against the actual service and adapter, not only a mock. Use an isolated non-production namespace and synthetic data. Record request IDs, authenticated response evidence, service-side audit references, observed revisions, and hashes of test artifacts.

| ID | Scenario | Required result |
|---|---|---|
| P-01 | Write, terminate client, restart, read | Exact committed revision and fingerprint remain |
| P-02 | Restart/fail over service node after acknowledged CAS | Exact committed state remains readable |
| P-03 | Two concurrent writers use the same expected revision | At most one CAS succeeds |
| P-04 | CAS commits but response is dropped | Caller treats outcome as ambiguous; exact read resolves it or blocks |
| P-05 | CAS does not commit and response is dropped | Caller does not infer success or retry a protected action |
| P-06 | Restore older data backup while monotonic witness remains current | Read/write is rejected; no silent reset |
| P-07 | Attempt to roll back data and a replica | Independent witness detects/blocks rollback, or provider fails acceptance |
| P-08 | One replica unavailable | Two matching highest replicas may serve; no weaker quorum |
| P-09 | One replica reports a higher conflicting revision | Quorum blocks; it must not ignore the higher minority |
| P-10 | Two replicas disagree at highest revision/fingerprint | Quorum blocks |
| P-11 | Successful response has malformed schema/types/namespace | Integrity failure; no state accepted |
| P-12 | Replay a previously valid write or signed snapshot | Monotonic revision/sequence and fingerprint checks reject it |
| P-13 | Revoke a key, restart, restore older keyring snapshot | Tombstone remains; old key stays revoked |
| P-14 | Omit a prior revocation in a later revision | Rejected without modifying accepted state |
| P-15 | Repeat CAS after ambiguous result | Idempotent reconciliation; no duplicate revision or hidden rollback |
| P-16 | Rotate backend credentials/keys | No trust gap; revocation and activation are audited |

For every scenario, include both service-side expected state and client-observed state. A passing client unit test with a fake backend is not evidence for the corresponding production scenario.

## Acceptance evidence package

Before approving a backend, require:
1. Architecture and threat model naming every independent administrative/failure domain.
2. API contract, authentication, namespace binding, TLS/mTLS policy, and credential rotation.
3. Consistency and durability guarantees from the service operator.
4. Results for P-01 through P-16 on the exact deployed service version/configuration.
5. Evidence of backup restore and anti-rollback tests.
6. Independent review of quorum ownership and recovery plane.
7. Immutable or independently anchored audit evidence.
8. Incident/recovery runbook and named accountable operators.

Identify exact software versions, configuration digests, test dates, test identities, and service-side audit references. Redact credentials and private keys.

## Stop conditions

Keep the affected trust domain disabled when any read is unauthenticated, a quorum is unavailable/divergent, CAS is ambiguous, read-after-write differs, a checkpoint is missing, a restore cannot be distinguished from current state, or revocation history is incomplete.

Never reset genesis, decrement a revision, clear tombstones, select a preferred replica manually, or retry a protected operation under a new operation ID to make a failed test pass.

## Current project status

The repository contains client-side contracts, quorum logic, and synthetic tests. It does not contain a deployed persistent backend or service-side evidence for these scenarios. Persistence, operational independence, and anti-rollback remain **unproven**. Do not connect these adapters to an operational authorization path and do not activate Team A or its Skills.
