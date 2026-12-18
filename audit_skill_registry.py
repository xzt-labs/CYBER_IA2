"""Fail-closed reader for Team A audit skill packages.

Draft packages are visible as candidates but never enter the planner's selectable
catalog. Only explicitly approved, validated, active packages are selectable.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from skill_contract import SkillContractError, validate_skill_spec

_REQUIRED_ACTIVATION_CHECKS = (
    "cold_tests_passed", "regression_tests_passed", "independent_review_passed",
    "security_review_passed", "documentation_complete", "provenance_recorded",
    "operator_approved",
)
_ALLOWED_LIFECYCLES = {"draft", "validated", "approved", "active", "deprecated"}
_MANIFEST_FIELDS = {
    "schema", "schema_version", "id", "version", "name", "description", "objective",
    "inputs", "steps", "outputs", "acceptance", "allowed_tools", "safety_constraints",
}
_CATALOG_PREFIX = ("skills", "audit-team-a")
_ACTIVATION_DOMAIN = b"CYBER_IA2_AUDIT_SKILL_ACTIVATION_V1\x00"
_ROLE_TOKEN = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class AuditSkillRegistryError(ValueError):
    """Invalid audit skill catalog, package or activation evidence."""


def parse_skill_roles(value: Any) -> tuple[str, ...]:
    """Parse the catalog's explicit specialist role or role alternatives."""
    if not isinstance(value, str) or not value.strip():
        raise AuditSkillRegistryError("Audit skill role must be non-empty text.")
    roles = tuple(part.strip() for part in value.split("+"))
    if (not roles or any(not _ROLE_TOKEN.fullmatch(role) for role in roles)
            or len(roles) != len(set(roles))):
        raise AuditSkillRegistryError("Audit skill role declaration is malformed.")
    return roles


class AuditSkillRegistry:
    """Read audit skill metadata without executing packages or granting tools."""

    def __init__(self, root: str | Path | None = None, *, activation_public_key: bytes | None = None):
        self.root = (Path(root) if root is not None else
                     Path(__file__).resolve().parent / "skills" / "audit-team-a")
        self.root = self.root.expanduser().resolve()
        self._catalog: dict[str, Any] = {}
        self._entries: dict[str, dict[str, Any]] = {}
        self._activation_verified = False
        if activation_public_key is not None and (not isinstance(activation_public_key, bytes) or len(activation_public_key) != 32):
            raise AuditSkillRegistryError("Activation trust root must be a 32-byte Ed25519 public key.")
        if not self.root.exists():
            return
        if not self.root.is_dir():
            raise AuditSkillRegistryError("Audit skill root must be a directory.")
        catalog_path = self.root / "catalog.json"
        try:
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise AuditSkillRegistryError("Unable to read audit skill catalog.") from error
        if (not isinstance(catalog, dict) or catalog.get("schema_version") != 1
                or not isinstance(catalog.get("skills"), list)):
            raise AuditSkillRegistryError("Audit skill catalog schema is invalid.")
        self._catalog = catalog
        self._activation_verified = self._verify_activation(catalog, activation_public_key)
        for entry in catalog["skills"]:
            if not isinstance(entry, dict):
                raise AuditSkillRegistryError("Audit catalog entries must be objects.")
            identifier = entry.get("id")
            if not isinstance(identifier, str) or not identifier.strip() or identifier in self._entries:
                raise AuditSkillRegistryError("Audit catalog has an invalid or duplicate skill id.")
            lifecycle = entry.get("lifecycle")
            if lifecycle not in _ALLOWED_LIFECYCLES:
                raise AuditSkillRegistryError(f"Unsupported lifecycle for {identifier}.")
            roles = parse_skill_roles(entry.get("role"))
            if entry.get("executable") is not False or entry.get("permissions_granted") is not False:
                raise AuditSkillRegistryError(f"Audit skill {identifier} cannot contain executable permissions.")
            manifest = self._read_package_file(entry.get("manifest"), "manifest")
            skill_doc = self._read_package_file(entry.get("path"), "SKILL.md")
            if not isinstance(skill_doc, str) or not skill_doc.strip():
                raise AuditSkillRegistryError(f"Audit skill {identifier} has an empty SKILL.md.")
            if not isinstance(manifest, dict):
                raise AuditSkillRegistryError(f"Audit skill {identifier} manifest must be an object.")
            try:
                checked = validate_skill_spec(
                    {key: value for key, value in manifest.items() if key in _MANIFEST_FIELDS}
                )
            except SkillContractError as error:
                raise AuditSkillRegistryError(f"Invalid manifest for {identifier}.") from error
            if checked["id"] != identifier or manifest.get("lifecycle") != lifecycle:
                raise AuditSkillRegistryError(f"Catalog and manifest disagree for {identifier}.")
            if identifier not in skill_doc:
                raise AuditSkillRegistryError(f"SKILL.md identity mismatch for {identifier}.")
            self._entries[identifier] = {
                "entry": copy.deepcopy(entry), "manifest": checked, "roles": roles,
            }
        self._activation_verified = (
            self._activation_verified and self._verify_package_digests(catalog)
        )

    def _verify_package_digests(self, catalog: dict[str, Any]) -> bool:
        """Bind signed approval to the exact manifest and procedure bytes."""
        declared = catalog.get("package_digests")
        if not isinstance(declared, dict) or set(declared) != set(self._entries):
            return False
        for identifier, package in self._entries.items():
            entry = package["entry"]
            values = declared.get(identifier)
            if not isinstance(values, dict) or set(values) != {"manifest_sha256", "skill_sha256"}:
                return False
            paths = (entry.get("manifest"), entry.get("path"))
            actual = []
            for relative in paths:
                if not isinstance(relative, str) or not relative.strip():
                    return False
                parts = Path(relative).parts
                if parts[:2] == _CATALOG_PREFIX:
                    parts = parts[2:]
                candidate = (self.root / Path(*parts)).resolve()
                if candidate == self.root or self.root not in candidate.parents:
                    return False
                try:
                    actual.append(hashlib.sha256(candidate.read_bytes()).hexdigest())
                except OSError:
                    return False
            if values != {"manifest_sha256": actual[0], "skill_sha256": actual[1]}:
                return False
        return True

    @staticmethod
    def _verify_activation(catalog: dict[str, Any], public_key: bytes | None) -> bool:
        """Verify operator promotion approval against an externally pinned Ed25519 root."""
        if public_key is None or catalog.get("activation") != "approved":
            return False
        signature_text = catalog.get("activation_signature")
        if not isinstance(signature_text, str) or not signature_text:
            return False
        signed = {key: value for key, value in catalog.items() if key != "activation_signature"}
        try:
            signature = base64.b64decode(signature_text, validate=True)
            if len(signature) != 64:
                return False
            Ed25519PublicKey.from_public_bytes(public_key).verify(
                signature,
                _ACTIVATION_DOMAIN
                + json.dumps(signed, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8"),
            )
            return True
        except (ValueError, TypeError, InvalidSignature):
            return False

    def _read_package_file(self, relative: Any, label: str) -> Any:
        if not isinstance(relative, str) or not relative.strip():
            raise AuditSkillRegistryError(f"Audit skill {label} path is missing.")
        parts = Path(relative).parts
        if parts[:2] == _CATALOG_PREFIX:
            parts = parts[2:]
        candidate = (self.root / Path(*parts)).resolve()
        if candidate == self.root or self.root not in candidate.parents:
            raise AuditSkillRegistryError(f"Audit skill {label} path escapes its root.")
        try:
            return (json.loads(candidate.read_text(encoding="utf-8"))
                    if label == "manifest"
                    else candidate.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise AuditSkillRegistryError(f"Unable to read audit skill {label}.") from error

    def list_candidates(self) -> list[dict[str, Any]]:
        """Return validated package metadata, including inactive drafts, as non-selectable."""
        active_ids = set(self.as_active_catalog())
        result = []
        for identifier, package in sorted(self._entries.items()):
            manifest = package["manifest"]
            entry = package["entry"]
            result.append({
                "id": identifier, "name": manifest["name"],
                "role": entry["role"],
                "description": manifest["description"],
                "lifecycle": entry["lifecycle"],
                "selectable": identifier in active_ids,
                "grants_permissions": False,
            })
        return result

    def as_active_catalog(self) -> dict[str, dict[str, Any]]:
        """Expose only active packages with complete validation and operator approval."""
        if self._catalog.get("activation") != "approved" or not self._activation_verified:
            return {}
        active: dict[str, dict[str, Any]] = {}
        for identifier, package in self._entries.items():
            entry, manifest = package["entry"], package["manifest"]
            if entry["lifecycle"] != "active":
                continue
            validation = entry.get("validation")
            if (entry.get("approved") is not True or not isinstance(validation, dict)
                    or any(validation.get(check) is not True for check in _REQUIRED_ACTIVATION_CHECKS)):
                continue
            active[identifier] = {
                "id": identifier, "name": manifest["name"],
                "role": entry["role"], "roles": list(package["roles"]),
                "goal": manifest["objective"], "steps": list(manifest["steps"]),
                "acceptance": list(manifest["acceptance"]),
                "allowed_tools": list(manifest["allowed_tools"]),
                "safety_constraints": list(manifest["safety_constraints"]),
                "lifecycle": "active", "grants_permissions": False,
            }
        return copy.deepcopy(active)


def load_audit_skill_candidates(root: str | Path | None = None) -> list[dict[str, Any]]:
    """Load candidate metadata for planner awareness; candidates are not selectable."""
    return AuditSkillRegistry(root).list_candidates()


__all__ = [
    "AuditSkillRegistry", "AuditSkillRegistryError",
    "load_audit_skill_candidates", "parse_skill_roles",
]
