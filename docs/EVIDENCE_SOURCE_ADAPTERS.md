# Evidence source adapters

## Purpose

The IndependentEvidenceVerifier checks a claim/evidence envelope, but it does
not retrieve external information itself. EvidenceSourceRegistry supplies the
authentication boundary: only explicitly configured adapters can authenticate
an evidence item. The model may suggest a reference and whether it supports or
contradicts a claim; it cannot choose the trusted source identity, independence
group, or acquisition method.

## Current adapter

LocalFileEvidenceSource is a read-only UTF-8 file adapter. It is confined to
one configured root; rejects absolute paths, traversal, final-component
symlinks, non-regular files, oversized files, and non-UTF-8 content; records
a content digest and adapter-controlled provenance; and re-reads the file
during authentication to reject changed content.

It is suitable for controlled local evidence, not web research or general
semantic proof. The verifier authenticates the retrieved content envelope;
it does not prove that the content logically entails the claim.

## Independence policy

independence_group is administrator configuration, never model input.
Different file paths, adapters, or source IDs are not automatically independent.
Assign different groups only when the underlying sources have genuinely
independent provenance or administrative control. Two adapters reading the
same file or mirrored data must share one group.

## Not implemented yet

There is no HTTP/web, GitHub, package registry, database, or command-output
source adapter in this change. No network access is added. A future adapter
must define a fixed host/API policy, authenticate origin and transport, bound
response size/time, normalize retrieved content, and re-fetch it during
verification. Arbitrary URLs or model-selected network destinations are not
accepted by this layer.

The current runtime does not automatically construct this registry. Runtime
composition and a separate research adapter remain later integration work.
