# Authorization anchor incident and recovery runbook

## Status and scope

This is a fail-closed operator procedure for an ambiguous or inconsistent authorization-ledger checkpoint. It is not an automated recovery implementation and does not authorize lab activity. Until a production checkpoint provider, its administrative controls, and a separately reviewed recovery utility exist, the only safe outcome for an unresolved mismatch is to keep the adapter disabled.

## Trigger conditions

Stop the affected authorization path when any of these occurs:

- a remote compare-and-set response is lost or ambiguous and read-after-write cannot confirm the exact requested checkpoint;
- the remote checkpoint is ahead of SQLite;
- SQLite is ahead of the remote checkpoint;
- quorum replicas disagree on revision, sequence, fingerprint, event hash, or operation ID;
- the ledger hash chain fails verification;
- a provider is unavailable, returns malformed data, or cannot establish an authoritative read.

Do not retry the protected operation with a new operation ID. Do not reset, recreate, decrement, or silently bootstrap any checkpoint.

## Required containment

1. Disable the affected adapter and prevent workers from submitting further operations against the authorization namespace.
2. Preserve the SQLite database, WAL/SHM files if present, local anchor artifacts, provider responses, transport/request IDs, and relevant process logs. Preserve originals read-only and calculate SHA-256 hashes of collected artifacts.
3. Record the authorization ID and digest, operation ID, asset and operation identifiers, local ledger sequence/hash, remote checkpoint revision/sequence/hash, and trusted-time sample metadata. Do not copy private keys, credentials, signed authorization payloads, or secrets into ordinary logs.
4. Notify two separately authorized operators. One performs collection; the second independently verifies artifact hashes and provider observations.

## Read-only reconciliation

1. Obtain authenticated, authoritative checkpoint reads from the provider's administrative plane. For quorum stores, require the configured read quorum to agree exactly; a majority with conflicting fingerprints or sequences is not a valid recovery state.
2. Verify the local SQLite event chain and authorization-history invariants without writing to the database.
3. Compare the last committed local authorization event with the remote checkpoint, including revision, sequence, event hash, and operation ID.
4. Classify the state:
   - **Exact agreement:** local and remote state match and both verifications pass. This is evidence for review, not automatic permission to resume.
   - **Remote ahead:** treat the remote checkpoint as consumed/committed. Do not lower it. The corresponding local event may have been lost before SQLite commit; no automatic replay is permitted.
   - **Local ahead:** do not advance the remote checkpoint from local state. The local database may contain an event that was never externally committed.
   - **Quorum split or unavailable authority:** remain blocked. Do not choose a replica or infer the latest state.
5. If the operation's outcome cannot be proven from independently retained records, classify it as **indeterminate** and keep the authorization namespace disabled.

## Conditions for any future administrative repair

No repair command is currently provided. A future recovery utility must be separately reviewed and must require:

- two-person approval from identities independent of the service operator;
- authenticated, fresh provider reads and trusted time;
- a signed incident record containing before/after state, evidence hashes, authorization digest, operation ID, reason, and approvers;
- an append-only external audit record;
- exact monotonic compare-and-set and read-after-write confirmation;
- no rollback, no automatic replay, and no silent genesis/reset path;
- deterministic tests for remote-ahead, local-ahead, partial quorum, lost response, process crash, and repeated recovery attempts.

Only after independent review of the incident record and proof that the repaired state is consistent may an operator consider re-enabling the namespace. This runbook itself does not supply that proof.

## Explicit prohibitions

- Never reduce or overwrite a remote sequence to match SQLite.
- Never initialize an empty checkpoint over a non-empty ledger.
- Never infer success from a timeout, HTTP response alone, or one replica.
- Never repeat a potentially consumed operation using a fresh operation ID.
- Never enable Team A, its Skills, or a real lab adapter as part of incident recovery.

## Current implementation limit

The current client deliberately fails closed when the external anchor is ahead of SQLite and does not reconcile automatically. The provider implementations in tests are synthetic. This runbook defines containment and evidence preservation only; a production provider and a separately approved recovery mechanism remain prerequisites for real-lab readiness.
