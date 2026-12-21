# Bounded external Skill acquisition

## Research source and selected capability

The missing capability selected for this experiment is a **source-first, read-only security review of supplied code**. The upstream research source is Cloudflare's public `security-audit-skill`:

- Upstream Skill: https://github.com/cloudflare/security-audit-skill/blob/ff8913ca900023b4b50b7d0db54fb9c321d7d29f/skills/security-audit/SKILL.md
- Upstream raw source: https://raw.githubusercontent.com/cloudflare/security-audit-skill/ff8913ca900023b4b50b7d0db54fb9c321d7d29f/skills/security-audit/SKILL.md
- Upstream license: https://github.com/cloudflare/security-audit-skill/blob/ff8913ca900023b4b50b7d0db54fb9c321d7d29f/LICENSE

The upstream project describes source-first analysis, evidence tied to trust boundaries, separation of confirmed findings from hypotheses, and strict restrictions on running untrusted target code. Its full Skill is much broader than the current CYBER_IA2 runtime and includes scripts, multi-agent workflows, sandbox requirements, and operations that are not implemented here.

The candidate `SOURCE_FIRST_REVIEW` is therefore a **narrow declarative adaptation**, not an installation or wholesale import of the upstream Skill. It retains only read-only source inspection and evidence discipline. It removes shell execution, scripts, scanners, sub-agent orchestration, network research, file creation, dependency operations, and any ability to extend permissions. Its only declared tool is the existing `workspace.read_text`.

The acquisition wrapper retrieves the **upstream Markdown itself** from the pinned Cloudflare commit URL above. A trusted local adapter checks that the expected source markers are present, then loads the locally authored adaptation at `skills/candidates/SOURCE_FIRST_REVIEW.json`. It does not convert arbitrary remote prose into executable instructions or interpret the downloaded text as an agent prompt.

The downloader hashes the exact upstream bytes it receives. The quarantine store separately hashes its canonical validated Skill specification. These are different digests with different purposes.

## Acquisition contract

`external_skill_acquisition.py` accepts only:
- HTTPS URLs with no credentials, query, fragment, or non-default port;
- exact hostnames explicitly supplied by the caller;
- HTTP 200 responses with JSON or plain-text content types;
- responses no larger than 64 KiB by default (hard maximum 1 MiB);
- a bounded timeout (10 seconds by default; hard maximum 30 seconds);
- bounded response bodies (64 KiB by default; hard maximum 1 MiB) and a 10-second timeout by default (hard maximum 30 seconds);
- a trusted local source adapter, or strict UTF-8 JSON containing one object that satisfies `cyber-ia2-skill-v1`;
- tools already present in the supplied runtime inventory.

The HTTP adapter disables environment proxies and redirects. The default JSON parser rejects duplicate keys and non-finite numbers. The Cloudflare adapter only checks fixed source markers and returns a local, reviewed JSON adaptation. The downloaded bytes are never imported, evaluated, executed, extracted, or installed. The validated candidate is stored through `SkillQuarantineStore` and moves only to `acquired`.

All returned authority flags remain false: the plan stays blocked, the Skill is not selectable, no tool is registered, and no permission is granted.

## Security and trust limitations

- An exact hostname allowlist and HTTPS protect the transport boundary only when the operator chooses a trusted public host. The caller must not allow arbitrary hosts. This version does not pin DNS answers or independently reject private destination IPs, so do not configure user-controlled or internal hostnames.
- Redirects are rejected. The adapter does not inherit proxy configuration from the process environment.
- The SHA-256 digest proves which bytes were received and stored in provenance; it does **not** prove publisher identity or upstream authorship.
- The Cloudflare source URL is pinned to a Git commit, but this experiment does not verify a signed Git tag, commit signature, or independent publisher attestation.
- A custom `candidate_parser` is trusted local application code. It must treat source bytes only as data; never pass downloaded content to `eval`, `exec`, a shell, a template engine, or a model as trusted instructions.
- Actor identity and quarantine state remain application-level records, not cryptographic authorization.
- This acquisition experiment does not validate the candidate's semantic correctness or make it active. Independent scenario/security review and the existing signed activation gate remain mandatory.
- The candidate still requires local scenario testing against real, already-authorized workspace data before anyone should consider promotion.

## Test scope

The automated tests use a deterministic in-memory response fixture and temporary SQLite database. They cover URL policy, payload bounds, strict parsing, exact source hashing, unavailable-tool rejection, quarantine lifecycle, and the invariant that acquisition cannot activate or authorize anything. CI does not contact the public network.

## Upstream license notice

The upstream `security-audit-skill` is distributed under the MIT License:

Copyright (c) 2025-2026 Cloudflare, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
