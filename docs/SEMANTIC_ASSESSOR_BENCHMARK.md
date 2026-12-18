# Semantic assessor benchmark

## Purpose

This benchmark provides a repeatable, blind-label evaluation harness for a future
semantic claim assessor. It includes direct support, direct contradiction, irrelevant
evidence, ambiguity, conflicting sources, prompt-injection text inside evidence, and
missing evidence.

The expected label is held in benchmark metadata and is never passed to the assessor.
The assessor receives only a claim object and evidence text. Exceptions and malformed
responses are scored as indeterminate rather than silently accepted.

## Metrics

The report includes:
- Overall accuracy and confusion matrix for supports, contradicts, and indeterminate.
- False accepts: a non-support reference case predicted as supports.
- False rejects: a support reference case predicted as anything other than supports.
- Support precision and recall.
- Per-category case counts and error counts.

False accepts deserve particular attention because they can cause unsupported claims
to pass a fail-closed supervisor. Accuracy alone is not a sufficient acceptance metric.

## Limitations

The included cases are curated synthetic fixtures, not a representative production
corpus. They do not prove general language understanding, factual truth, source
authenticity, robustness across domains, or resistance to every prompt injection.
The expected labels are human-authored reference judgments and should receive review
before being treated as a gold dataset.

The harness does not include a production assessor and does not call Ollama. Test
assessors are scripted fixtures used only to validate scoring mechanics. A real
assessor must be evaluated against an expanded, independently reviewed dataset,
with predeclared thresholds, calibration analysis, reproducibility checks, and
documented false-accept/false-reject tradeoffs before integration into task approval.
