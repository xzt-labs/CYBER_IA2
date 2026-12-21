# Skill quarantine store

## Purpose

\`SkillQuarantineStore\` is a persistent SQLite quarantine for declarative Skill candidates. It is separate from \`SkillRegistry\` (read-only playbook templates) and \`AuditSkillRegistry\` (the existing gate that exposes signed active audit packages).

## Stored record

Each candidate is keyed by the exact pair \`(skill_id, version)\` and stores:
- the validated declarative specification as canonical JSON;
- SHA-256 of those exact specification bytes;
- source type, source reference, acquisition method and source artifact SHA-256;
- current lifecycle state and timestamps;
- append-only transition events with actor, evidence and timestamp.

The caller must provide the live available-tool inventory. Candidates naming unavailable tools are rejected. Provenance is mandatory; source URLs containing embedded credentials are rejected. The source digest is supplied by the caller and its format is checked, but the store does not download or independently hash the source artifact. Never put secrets or private tokens in source references or evidence.

## Lifecycle

Allowed transitions:

\`proposed -> acquired -> validated -> approved -> disabled\`

A candidate may be rejected from \`proposed\`, \`acquired\` or \`validated\`. Rejected and disabled records are terminal. Validation requires explicit true values for contract tests, scenario tests, independent review, security review and provenance recording. Approval requires explicit \`operator_approved: true\` evidence and an actor identity.

**Approved does not mean active.** This store has no active state, planner-catalog adapter or tool-registration path. A separate governed promotion process must still satisfy \`AuditSkillRegistry\` signed activation requirements. The store never executes Skills, grants permissions, downloads source material or changes runtime allowlists.

## Integrity and limits

Specification and provenance content are immutable through the API. SQLite transactions make insertion and lifecycle updates atomic. Event rows are protected from update/delete by triggers. Reads recompute the specification digest and fail closed on mismatch. File-backed stores use foreign keys, a busy timeout and WAL mode.

This is application-level integrity, not protection against an attacker who can replace the database, drop triggers, alter the host or run arbitrary SQL as its owner. Actor names and approval evidence are caller-supplied audit metadata, not authenticated identities or cryptographic operator signatures. The `approved` state therefore does not constitute trusted authorization; the existing signed `AuditSkillRegistry` promotion gate remains separate and mandatory. Protect the database, parent directory and WAL sidecars with deployment-level permissions. Do not expose the SQLite connection to model-generated code.

## Tests

Run:

\`python -m unittest discover -s tests -p 'test_skill_quarantine.py' -v\`

Tests cover persistence, identity collisions, provenance, required tool inventory, digest retention, guarded transitions, append-only events and the boundary between approval and activation.
