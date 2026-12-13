# Semantic claim assessment contract

## Why this exists

Evidence-source authentication establishes that a configured source returned particular
content and that the content has not changed. It does **not** establish that the content
entails, supports, or contradicts a claim. Counting source groups alone must never produce
a semantic pass.

## Two independent gates

1. **Provenance gate:** validate the evidence envelope, digest, configured source identity,
   current content, and administrator-defined independence group.
2. **Semantic gate:** an operator-configured `claim_assessor` evaluates the claim against
   only the authenticated evidence. It returns `supports`, `contradicts`, or
   `indeterminate`, plus an assessor identity and rationale.

The assessor interface is a trust boundary. The current change defines and enforces that
contract; it does not ship a production semantic model, entailment engine, or universal
truth detector. A model-based assessor must be separately evaluated for calibration,
contradiction handling, prompt-injection resistance, reproducibility, and failure modes.

## Fail-closed verdict rules

- No assessor configured, assessor exception, malformed response, or assessor uncertainty:
  `indeterminate`.
- `verified` requires a semantic `supports` assessment, at least the configured number
  of authenticated independent support groups, and no authenticated contradiction group.
- `rejected` requires a semantic `contradicts` assessment and at least the configured
  number of authenticated independent contradiction groups, with no support direction.
- Mixed support and contradiction directions remain `indeterminate`; the system does not
  average them or let a model silently choose which source to ignore.
- Insufficient independent evidence remains `indeterminate`, even if the assessor says
  supports/contradicts.
- Assessor rationale and identity are recorded in the report; they are not treated as
  independent evidence.

## Security and scope

The assessor receives claim text and authenticated evidence only. It does not receive
source-registration or tool-permission capabilities. Evidence content remains untrusted
data, not instructions. The verifier catches assessor exceptions and malformed outputs.

The deterministic assessor in tests is a test double, not a production semantic evaluator.
This PR does not enable Ollama, download models, add network evidence adapters, or change
tool permissions. A production assessor requires a separate design, threat model, benchmark
set, and measured false-accept/false-reject rates before deployment.
