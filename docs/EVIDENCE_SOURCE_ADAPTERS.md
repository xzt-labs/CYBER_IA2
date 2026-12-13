# Evidence source adapters

## Scope

The `IndependentEvidenceVerifier` validates evidence envelopes and requires a
separate source authenticator. This module supplies an explicit registry and a
read-only local-file adapter. It does not browse the web, run commands, or
automatically configure itself in the agent runtime.

## Local file adapter

`LocalFileEvidenceSource` is restricted to a configured root directory and
bounded UTF-8 regular files. It pins the root directory with a file descriptor,
walks each path component relative to that descriptor, rejects dot/traversal
components and symlinks with `O_NOFOLLOW`, and checks file metadata before and
after reading to detect concurrent changes. Authentication re-reads the file
and compares its canonical content with the submitted evidence.

The adapter is read-only. It does not prove that the content is accurate,
current in the real world, or logically entails the claim.

## Provenance and independence

Source identity, acquisition method, and `independence_group` come from
administrator-controlled adapter configuration, not model-supplied fields.
Different paths or source IDs do not establish independence. Sources on the
same host or under the same administrative control should normally share one
group. Assign different groups only when their underlying provenance and
administrative control are genuinely independent.

## Semantic limitation

The `supports` / `contradicts` relation is metadata attached to an evidence
item; authenticating a file does not independently establish that the file
semantically supports or contradicts a claim. The current verifier does not
perform domain-specific entailment. A result marked `verified` therefore
means the configured evidence envelope passed its authentication and
independence policy, not that arbitrary scientific, mathematical, or
real-world claims have been proven. Domain-specific evaluators are still
required for semantic verification.

## Not implemented

There is no HTTP/web, GitHub, package registry, database, or command-output
adapter in this change. No network access is added. Runtime composition does
not automatically instantiate this registry. Future adapters must have fixed
source policies, authenticate origin and transport, bound response size and
time, normalize retrieved content, and re-fetch it during verification.
Arbitrary model-selected network destinations are not accepted.
