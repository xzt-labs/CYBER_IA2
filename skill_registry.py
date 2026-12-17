"""Read-only adapter over CYBER_IA2's existing playbook catalog.

Catalog entries are templates, not proof of capability, authorization, or activation.
This module intentionally does not create a second source of skill truth.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from experience_history import load_playbooks


class SkillRegistryError(ValueError):
    """Invalid skill catalog lookup or entry."""


class SkillRegistry:
    def __init__(self, catalog_path: str | Path | None = None):
        self._catalog_path = Path(catalog_path) if catalog_path is not None else None
        try:
            data = load_playbooks(self._catalog_path) if self._catalog_path else load_playbooks()
        except (OSError, ValueError, TypeError) as error:
            raise SkillRegistryError("Unable to load the existing playbook catalog.") from error
        entries = data.get("playbooks")
        if not isinstance(entries, list):
            raise SkillRegistryError("Catalog playbooks must be a list.")
        self._entries: dict[str, dict[str, Any]] = {}
        for entry in entries:
            identifier = entry.get("id") if isinstance(entry, dict) else None
            if not isinstance(identifier, str) or not identifier.strip() or identifier in self._entries:
                raise SkillRegistryError("Catalog contains an invalid or duplicate skill identifier.")
            self._entries[identifier] = copy.deepcopy(entry)

    def list_templates(self) -> list[dict[str, Any]]:
        """Return catalog templates; status is explicit and never implies validation."""
        return [
            {"id": identifier, "name": item["name"], "task_type": item["task_type"],
             "lifecycle": "template", "grants_permissions": False}
            for identifier, item in sorted(self._entries.items())
        ]

    def get_template(self, skill_id: str) -> dict[str, Any]:
        if not isinstance(skill_id, str) or skill_id not in self._entries:
            raise SkillRegistryError(f"Unknown skill template: {skill_id!r}.")
        return copy.deepcopy(self._entries[skill_id])

    def as_catalog(self) -> dict[str, dict[str, Any]]:
        """Return a defensive copy compatible with the existing planner validator."""
        return copy.deepcopy(self._entries)


__all__ = ["SkillRegistry", "SkillRegistryError"]
