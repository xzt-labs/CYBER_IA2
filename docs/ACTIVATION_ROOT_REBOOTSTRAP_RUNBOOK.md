# Activation authority root re-bootstrap runbook

## Status and purpose

Proposed out-of-band administrative procedure for replacing the three Ed25519 authority public keys pinned by the activation-keyring verifier. It is not an automated command or deployment workflow. It does not provision keys, authorize Skills, or enable Team A.

The current activation-keyring format accepts 2-of-3 signatures from three public keys already pinned by deployment. A bundle signed by those same authorities cannot safely replace the authority roots when that quorum is suspected compromised. Re-bootstrap must use an independently controlled deployment trust channel.

## Security invariants

- Keep Team A, all audit Skills, promotion, and real-lab adapters disabled throughout the ceremony.
- Do not trust a transition signed only by the old quorum when compromise of that quorum is suspected.
- Do not accept a new root set from a prompt, model output, task, plugin, Skill, repository file, ordinary CI variable, or activation-keyring endpoint.
- A root generation may only increase. Reverting to an earlier generation is prohibited even if its signatures remain valid.
- The new root set must contain exactly three distinct Ed25519 public keys with distinct authority IDs; runtime quorum remains 2-of-3.
- Root generation and keyring revision are separate counters. Advancing one must not reset the other.
- Keep a separately protected record of the last accepted root generation/fingerprint. Restoring an older deployment image must not restore an older accepted root generation.

## Roles and separation of duties

Assign independent roles before the ceremony:
1. Change proposer: prepares incident/change record and proposed root-set manifest.
2. Independent verifier: obtains public keys through separate authenticated channels, checks fingerprints, and recomputes the manifest digest.
3. Two deployment custodians: approve the exact manifest digest and perform the deployment change using separate identities.
4. Auditor: records evidence and confirms resulting deployment state. The auditor must not be the sole proposer or sole custodian.

No single person or service identity may generate all authority keys, approve the manifest, alter the pinned deployment root, and certify the result.

## Preconditions

Do not begin until all are true:
- An incident/change ticket defines why re-bootstrap is required and whether the old quorum is trusted, unavailable, or suspected compromised.
- Team A and Skills are confirmed disabled at runtime and in deployment configuration.
- A maintenance window and rollback-free recovery plan are approved.
- The independent deployment trust channel and its administrators are identified. It must not depend on the old activation authorities or the data plane being recovered.
- A protected monotonic root-generation witness exists outside the deployment artifact and outside the storage/backup domain whose rollback is in scope. Without it, generation rollback cannot reliably be prevented by this runbook alone.
- New authorities can be provisioned and their public keys verified independently. Private keys remain outside the repository, CI, application host, model context, and runtime filesystem.
- Persistent checkpoint and revocation stores have passed the gates in TRUST_STORE_PERSISTENCE_CONFORMANCE.md.

If any precondition is absent, record **NO-GO** and leave activation disabled.

## Ceremony

### 1. Freeze and preserve
1. Disable activation and stop promotion writers.
2. Preserve current deployment configuration, pinned authority fingerprints, root generation, keyring revision/fingerprint, checkpoint state, revocation tombstones, and relevant audit records.
3. Export evidence read-only and hash each artifact. Do not export private keys or credentials.
4. Obtain authenticated reads from every relevant checkpoint/quorum and record disagreements. Do not repair or reset state during the ceremony.

### 2. Establish the new authority set
1. Generate three new Ed25519 authority key pairs using an independently reviewed offline key-generation procedure. Each authority is controlled by a separate custodian/domain.
2. Keep private keys in approved external custody systems. Never place them in the repository, CI, runtime host, shared filesystem, chat, or model context.
3. Exchange public keys through separately authenticated channels. Each verifier independently checks that all three 32-byte public keys are distinct and computes SHA-256 fingerprints.
4. Create a canonical root-set manifest containing schema and fixed domain identifier; monotonically increased root_generation; exactly three stable authority IDs and raw public-key fingerprints; prior generation and prior root-set fingerprint; change/incident ID and reason; deployment ID and intended keyring namespace.
5. Have the independent verifier recompute canonical bytes and digest from independently obtained public keys. Resolve every mismatch before approval.

### 3. Approve and pin out of band
1. Two deployment custodians independently approve the exact manifest digest, not a mutable filename or branch.
2. Through the independent deployment trust channel, update the pinned three-key public authority set and its generation/fingerprint as one reviewed deployment change.
3. Advance the independent monotonic root-generation witness using authenticated CAS from the exact prior generation to the new generation. Require read-after-write confirmation.
4. If the witness update is ambiguous, stop and reconcile using authenticated read-only evidence. Do not retry with a new generation or restore the previous generation.
5. Require deployment generation and fingerprint to equal the independent witness exactly. Reject both lower and higher generations, and reject any fingerprint mismatch. A configuration ahead of the witness is an uncommitted transition, not an acceptable newer state.

This step is outside the current Python keyring bundle protocol. The repository does not implement the root-generation witness or atomic deployment pinning.

### 4. Establish fresh activation state
1. Preserve existing activation-keyring revision and cumulative revocation tombstones. Do not reset either store to genesis.
2. Publish a new activation-keyring revision signed by at least two newly pinned authorities.
3. Include the complete cumulative revocation set. Never remove a tombstone to make a key usable again; issue a new promotion key ID instead.
4. Verify new signatures, root generation, trusted-time validity, bundle checkpoint, and revocation checkpoint independently.
5. Read all checkpoint/quorum state again and require exact agreement with expected revision/fingerprint and cumulative revocations.

If old checkpoint state is missing, divergent, or ambiguous, do not create replacement genesis. Keep activation disabled and follow AUTHORIZATION_ANCHOR_RECOVERY_RUNBOOK.md.

### 5. Independent verification and closure
1. A verifier who did not perform the deployment change independently reads the deployed root set and monotonic generation witness.
2. Recompute root-set fingerprint from deployed public keys and compare with approved manifest.
3. Verify deployment uses intended namespace, exact generation, and no old authority key remains pinned.
4. Verify new keyring bundle has valid 2-of-3 signatures and revocation tombstones are cumulative.
5. Verify Team A and Skills remain disabled. Re-bootstrap is not activation approval.
6. Store signed change record, approvals, public-key fingerprints, deployment digest, witness read-after-write evidence, checkpoint observations, and audit references in the independent audit system.

The result is **root trust re-established for review**, not permission to activate Skills or perform lab operations. Activation requires a separate security review and explicit operator approval.

## Emergency compromise of the old quorum

If two old authority private keys may be compromised:
- Treat all signatures from the old quorum as untrusted for recovery decisions.
- Freeze promotion immediately and preserve signed bundles as evidence.
- Use only the independent deployment trust channel and pre-established root-generation witness.
- Do not accept a proposed replacement root set authenticated solely by old keys.
- If the independent channel or monotonic witness is unavailable, there is no safe automated recovery path: remain disabled until independently governed recovery is available.

## Prohibited actions

- No root rotation by a bundle signed only by the old quorum.
- No generation rollback, checkpoint reset, tombstone deletion, or silent genesis.
- No private-key creation or storage in CI or runtime application.
- No one-person approval or self-verification.
- No enabling Team A, Skills, network access, or real-lab execution as part of this procedure.
- No automatic resume after successful root replacement.

## Implementation gaps

The repository has no root-generation witness, no atomic deployment root-pinning mechanism, no signer, no independent administrative approval workflow, and no persistent provider implementation. The three authority public keys are not provisioned. This runbook defines governance and evidence; it is not an operationally executable recovery utility.

**Current decision: NO-GO for operational activation.** Re-bootstrap design is documented, but its independent control plane and rollback-resistant generation witness remain unimplemented and untested.
