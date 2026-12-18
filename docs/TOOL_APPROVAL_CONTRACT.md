# Tool approval contract

A tool marked `approval_required` cannot be authorized with a boolean or a
truthy value. `ToolRuntime.invoke()` requires a `ToolApprovalGrant` bound to:

- the exact agent ID;
- the exact tool name;
- the SHA-256 hash of the canonical JSON arguments;
- an expiry timestamp;
- an issuer ID, grant ID and opaque signature.

The runtime checks the binding and expiry. A configured trusted
`approval_verifier` must validate the signature, issuer trust, revocation and
one-time use before the handler is invoked. The verifier must atomically consume
the grant ID/nonce so the same grant cannot authorize a second execution.

Without a verifier, all approval-required tools remain blocked. The repository
does not yet contain an operator UI or production approval issuer/key service;
therefore this contract closes the boolean bypass but does not claim that a
complete human approval workflow is deployed.

Tool specifications are snapshotted when registered. Mutating the original
schema/agent collection or a value returned by `ToolRegistry.get()` cannot
change the registry's live policy. Registration also rejects non-boolean policy
flags and malformed agent allowlists.
