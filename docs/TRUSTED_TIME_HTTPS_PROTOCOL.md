# HTTPS contract for trusted time and sequence checkpoints

## Status and scope

This document defines a provider-neutral HTTPS wire contract and the client adapters in
`trusted_time_https.py`. It is not a time authority, a hosted database, or proof that a
deployed service has the required security properties. No external endpoint, key, account,
or provider is selected or configured by this change.

The client uses certificate- and hostname-verified HTTPS, rejects redirects, requires
JSON, limits request/response bodies to 64 KiB, and bounds each request timeout to at
most 10 seconds. An optional caller-supplied `ssl.SSLContext` may add mutual TLS client
authentication, but it must retain certificate verification, hostname checking, and
TLS 1.2 or newer.

## Time sample service

Base URL is configured out of band. The client sends:

```json
{
  "schema": "cyber-ia2-time-request-v1",
  "namespace": "cyber-ia2-production",
  "challenge": "<64 lowercase hexadecimal characters>"
}
```

Endpoint: `POST /v1/time/sample`.

The service returns HTTP 200 with `Content-Type: application/json` and exactly:

```json
{
  "sample": {
    "schema": "cyber-ia2-trusted-time-sample-v1",
    "source_id": "pinned-authority-id",
    "sequence": 1,
    "challenge": "<the exact request challenge>",
    "utc_time": "2026-12-18T20:00:00Z",
    "uncertainty_ms": 100,
    "valid_for_ms": 2000
  },
  "source_id": "pinned-authority-id",
  "algorithm": "Ed25519",
  "signature": "<base64 Ed25519 signature over the canonical sample>"
}
```

The signature domain separation, canonical JSON and sample field validation are defined
by `trusted_time.py`. The signing key must be held by the authority, not by CYBER_IA2.
The authority must only issue a sample after obtaining a trustworthy UTC estimate. Its
`utc_time` is the conservative upper bound defined by the trusted-time contract; the
uncertainty value must already be incorporated in that bound. It must never be a raw
unqualified host wall clock.

The authority must:
- Bind every response to the exact 256-bit challenge and pinned source identity.
- Allocate a strictly increasing sequence across all replicas and restarts.
- Derive UTC from an independently secured and monitored time source; document source
  diversity, synchronization, holdover, leap-second handling and uncertainty calculation.
- Protect the Ed25519 signing key, audit signing operations, and support controlled
  rotation/revocation with an out-of-band trust update.
- Enforce short sample validity and refuse to sign when its time-quality policy fails.
- Prevent a stale replica from issuing old sequence values or stale time after failover.

The client verifies signature, source, challenge, sequence, UTC monotonicity, uncertainty,
validity, elapsed-time budget and durable sequence CAS. It does not independently measure
the authority's clock accuracy.

## Sequence checkpoint service

Use a dedicated namespace for each trust domain and environment. The service exposes:

- `POST /v1/checkpoint/read` with
  `{"schema":"cyber-ia2-sequence-read-v1","namespace":"..."}`.
- `POST /v1/checkpoint/cas` with
  `{"schema":"cyber-ia2-sequence-cas-v1","namespace":"...","expected_sequence":N,"new_sequence":M,"utc_time":"...","fingerprint":"<sha256>"}`.

A successful read returns HTTP 200 and exactly:

```json
{
  "schema": "cyber-ia2-sequence-read-result-v1",
  "namespace": "cyber-ia2-production",
  "checkpoint": {
    "sequence": 0,
    "utc_time": null,
    "fingerprint": "<the fixed trusted-time genesis fingerprint>"
  }
}
```

The `checkpoint` may be null only at the transport layer; the verifier rejects it.
Genesis must be provisioned out of band with dual control. An uninitialized service must
not silently create a genesis record on first read.

CAS returns HTTP 200 and exactly
`{"schema":"cyber-ia2-sequence-cas-result-v1","namespace":"...","accepted":true|false}`.
HTTP 409 means the compare-and-set lost a race and is treated as rejection. No other
status or truthy value is success. A timeout or lost response is ambiguous and fails
closed; the client never assumes the write failed or succeeded. It requires exact
read-after-write equality before accepting time.

The service must guarantee:
- Authenticated reads and writes, authorization scoped to the one namespace, and audit logs.
- Linearizable reads and atomic compare-and-set across concurrent clients.
- Durability across process/host restarts, failover, backup restoration and disaster recovery.
- No rollback after stale backup restore, replica promotion, administrative reset or
  namespace recreation. Restore procedures must reconcile against a separately protected
  monotonic anchor before serving reads/writes.
- Durable commit before returning `accepted: true`; exact read-after-write visibility.
- Genesis provisioning and recovery under independent dual control, with no client-side
  bootstrap or rollback override.

A conventional database transaction or a persistent local SQLite file is not, by itself,
evidence of these properties. TLS authenticates the endpoint and protects transport; it
does not prove the service's internal linearizability, durability or anti-rollback design.

## Required conformance and operational evidence

Before a real endpoint can be trusted, the operator must supply independently reviewable
evidence and run tests against the actual service for:

1. Concurrent CAS from multiple processes/hosts: exactly one winner for a shared expected
   sequence.
2. Process restart, host restart, replica failover and disaster-recovery restore: the
   sequence and fingerprint never move backwards.
3. Lost response after commit: the caller fails closed; a fresh read observes the committed
   record; a later higher sequence can proceed without resetting the checkpoint.
4. Lost response before commit, duplicate request, delayed request and out-of-order request.
5. Stale replica reads, split brain, network partition, service unavailability and TLS
   certificate rotation/expiry.
6. Namespace isolation, unauthorized read/write, genesis replacement and privileged
   operator audit.
7. Authority source loss, excessive uncertainty, time step/backward correction, sequence
   collision, stale signer replica, key compromise and key rotation.
8. Measured p50/p95/p99 latency under load; transport and checkpoint timeouts must remain
   within the authorization operation's total time budget.

CI tests in this repository use synthetic fixtures and mocked HTTPS responses. They verify
client behavior and wire-format rejection, not a deployed service's guarantees. Until
provider identity, key custody, service controls, anti-rollback behavior and actual
endpoint conformance are reviewed, the system remains **NO APTO for real lab operations**.
Equipo A and its Skills remain disabled.


## 2-of-3 independent checkpoint quorum

trusted_time_quorum.py adds QuorumTrustedTimeSequenceStore, a provider-neutral
2-of-3 register over three independently operated implementations of
TrustedTimeSequenceStore.

The wrapper applies these rules:

- Exactly three distinct replica instances are required.
- A read must observe at least two replicas and at least two must agree on the
  exact highest sequence, UTC value and fingerprint.
- A minority replica reporting a higher sequence is **not ignored**. The read
  fails closed instead of returning the lower majority.
- Equal sequence values with different fingerprints are a conflict and fail closed.
- A write is attempted against all three replicas. A replica that is behind a
  quorum-confirmed checkpoint may be advanced directly to the new record.
- A write is accepted only after read-after-write observes the exact new record
  on at least two replicas. Truthy non-boolean responses are not accepted.
- A partial write that leaves one replica ahead of two others blocks subsequent
  reads. The wrapper deliberately requires audited out-of-band reconciliation;
  it does not guess which state should win.

### Required deployment topology

The three replicas must not be three tables, namespaces, or accounts controlled
by one database administrator or one cloud recovery plane. They must have
independent administrative credentials, backup/restore authority, failure
domains and audit trails. Each underlying CAS must be linearizable and durable
before returning success. The genesis record must be provisioned independently
on all three replicas with dual control.

This design tolerates one unavailable or stale replica and detects a single
replica that reports a higher checkpoint than the quorum. It does **not** protect
against compromise or rollback of two replicas, collusion by two administrators,
a shared provider control plane that can roll back all replicas, or a malicious
client that has authority to rewrite trust roots. A 2-of-3 quorum is not a
cryptographic proof of the cloud provider's internal behavior.

### Recovery policy

If replicas diverge without a two-replica quorum for the highest record, the
system remains blocked. Recovery requires independent review of audit logs and
the last externally retained signed checkpoint, then a two-person,
out-of-band reconciliation procedure. Never reset all replicas to genesis or
accept the lower value merely to restore availability.

The conformance suite in tests/test_trusted_time_quorum.py covers majority
reads, stale replicas, minority rollback/high-watermark detection, conflicting
fingerprints, unavailable replicas, strict CAS results, lost responses and
partial-write lockout. These are synthetic tests of the client algorithm;
they do not establish that deployed replicas are independent, durable or
linearizable.

**Production status remains NO APTO** until the actual three services and their
administrative separation pass the external conformance and recovery review.


### Consumer wiring

The existing TrustedTimeVerifier consumes one TrustedTimeSequenceStore. The
quorum wrapper can be supplied without changing that verifier:

```python
from trusted_time import TrustedTimeVerifier
from trusted_time_https import HTTPSignedTimeSampleProvider, HTTPSignedTimeSequenceStore
from trusted_time_quorum import QuorumTrustedTimeSequenceStore

sequence_store = QuorumTrustedTimeSequenceStore([
    HTTPSignedTimeSequenceStore(replica_a_url, namespace="cyber-ia2-time"),
    HTTPSignedTimeSequenceStore(replica_b_url, namespace="cyber-ia2-time"),
    HTTPSignedTimeSequenceStore(replica_c_url, namespace="cyber-ia2-time"),
])
time_verifier = TrustedTimeVerifier(
    HTTPSignedTimeSampleProvider(time_authority_url, namespace="cyber-ia2-time"),
    trusted_source_id=pinned_source_id,
    trusted_public_key=pinned_ed25519_public_key,
    sequence_store=sequence_store,
)
```

This is a wiring example only. The three URLs, TLS/mTLS identities, pinned
signing key and genesis values must be provisioned out of band. Do not point
the three entries at aliases of one database or one administrative plane.


## Time authority implementation requirements

The existing Ed25519 envelope is the intended evidence format for this verifier.
An RFC 3161 TSA token is not a drop-in replacement: its serial number is unique
under the TSA policy but is not guaranteed to be a globally increasing sequence,
and its CMS signature/policy validation is a different verification path. Do not
copy a TSA serial number into the current signed-sample sequence field and assume
it is monotonic.

A future time-authority service should be isolated from CYBER_IA2 and should:

- Discipline its UTC estimate from multiple independent upstream sources.
  NTS (RFC 8915) can authenticate NTP exchanges and protect against packet
  spoofing/replay; it does not prove that a source is accurate and does not
  itself produce the Ed25519 sample required by this protocol.
- Require multiple healthy sources from independent operators/networks, bound
  source disagreement and estimated uncertainty, and stop signing when source
  quality falls outside policy.
- Define holdover limits, leap-second handling, clock-step policy, monitoring,
  and conservative upper-bound calculation. Never use an unqualified host wall
  clock as the sole root of time.
- Protect the Ed25519 signing key outside the CYBER_IA2 process. A signing HSM
  protects key material but does not establish clock accuracy or sequence
  monotonicity.
- Allocate the signed sample sequence durably across authority restarts and
  failover. A rollback in the authority's own sequence state must cause signing
  to stop, not issue an old sequence.
- Keep its signing/audit administration separate from the checkpoint witness
  administration. A single operator must not be able to roll back both trust
  domains unnoticed.

Reference: RFC 8915, Network Time Security (NTS):
https://www.rfc-editor.org/rfc/rfc8915.html
