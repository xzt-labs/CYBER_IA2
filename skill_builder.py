"""Build reviewable skill candidates without activating or executing them."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from skill_contract import SkillContractError, validate_skill_spec

_REQUIRED_PROMOTION_CHECKS = (
    "cold_tests_passed",
    "regression_tests_passed",
    "independent_review_passed",
    "security_review_passed",
    "documentation_complete",
    "provenance_recorded",
    "operator_approved",
)


class SkillBuilderError(ValueError):
    """Candidate generation or promotion-evidence validation failed."""


def render_skill_markdown(spec: dict[str, Any]) -> str:
    checked = validate_skill_spec(spec)
    lines = [
        f"# {checked['name']}", "",
        f"**ID:** `{checked['id']}`  ",
        f"**Version:** `{checked['version']}`  ",
        "**Lifecycle:** draft candidate (not active)", "",
        checked["description"], "",
        "## Objective", "", checked["objective"], "",
        "## Inputs", "",
    ]
    lines.extend(f"- {item}" for item in checked["inputs"])
    lines.extend(["", "## Procedure", ""])
    lines.extend(f"{index}. {item}" for index, item in enumerate(checked["steps"], 1))
    lines.extend(["", "## Expected outputs", ""])
    lines.extend(f"- {item}" for item in checked["outputs"])
    lines.extend(["", "## Acceptance criteria", ""])
    lines.extend(f"- [ ] {item}" for item in checked["acceptance"])
    lines.extend(["", "## Declared tools", ""])
    lines.extend(f"- `{item}`" for item in checked["allowed_tools"])
    lines.extend(["", "## Safety constraints", ""])
    lines.extend(f"- {item}" for item in checked["safety_constraints"])
    lines.extend(["", "## Activation policy", "",
                  "This candidate does not grant permissions and is not executable code. "
                  "It must pass the promotion checks and receive explicit operator approval "
                  "before a separate activation workflow can register it.", ""])
    return "\n".join(lines)


def build_candidate(spec: dict[str, Any], draft_root: str | Path, *,
                    available_tools=None) -> dict[str, str]:
    """Write a new immutable draft package beneath an operator-selected root."""
    try:
        checked = validate_skill_spec(spec, available_tools=available_tools)
    except SkillContractError as error:
        raise SkillBuilderError(str(error)) from error

    root = Path(draft_root).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise SkillBuilderError("draft_root must be a directory.")

    package = root / checked["id"].lower() / checked["version"]
    parent = package.parent
    parent.mkdir(parents=True, exist_ok=True)
    resolved_parent = parent.resolve(strict=True)
    if resolved_parent != root and root not in resolved_parent.parents:
        raise SkillBuilderError("Candidate path escapes draft_root.")
    if package.exists() or package.is_symlink():
        raise SkillBuilderError("Candidate already exists; drafts are immutable.")
    package.mkdir()
    manifest = {**checked, "lifecycle": "draft", "executable": False,
                "permissions_granted": False}
    try:
        (package / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        (package / "SKILL.md").write_text(render_skill_markdown(checked), encoding="utf-8")
        (package / "VALIDATION.json").write_text(
            json.dumps({"schema_version": 1, "status": "candidate_only",
                        "promotion_eligible": False, "checks": {}},
                       sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as error:
        raise SkillBuilderError("Unable to write the candidate package.") from error
    return {
        "skill_id": checked["id"],
        "version": checked["version"],
        "lifecycle": "draft",
        "executable": "false",
        "package_path": str(package),
        "manifest_path": str(package / "manifest.json"),
        "skill_path": str(package / "SKILL.md"),
    }


def evaluate_promotion_evidence(evidence: Any) -> dict[str, Any]:
    """Evaluate required gates; this never activates a skill or edits the catalog."""
    if not isinstance(evidence, dict):
        raise SkillBuilderError("Promotion evidence must be an object.")
    invalid = [key for key in _REQUIRED_PROMOTION_CHECKS
               if key not in evidence or not isinstance(evidence[key], bool)]
    if invalid:
        raise SkillBuilderError(f"Promotion checks must be explicit booleans: {invalid}.")
    failed = [key for key in _REQUIRED_PROMOTION_CHECKS if evidence[key] is not True]
    return {
        "status": "eligible_for_operator_review" if not failed else "not_eligible",
        "eligible": not failed,
        "failed_checks": failed,
        "activation_performed": False,
    }


__all__ = [
    "SkillBuilderError", "build_candidate", "evaluate_promotion_evidence",
    "render_skill_markdown",
]
