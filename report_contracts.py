"""Task-specific output contracts for agent-generated diagnostic reports."""
from __future__ import annotations

import re
import unicodedata


def _fold(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in normalized if not unicodedata.combining(char))


def validate_wifi_diagnostic_report(content, task, step, evidence):
    """Require an evidence-oriented Wi-Fi report, not a tool inventory.

    The validator checks report structure and topic coverage. It does not verify
    the truth of model claims; those must remain grounded in supplied evidence.
    """
    if not isinstance(content, str) or not content.strip():
        return False, "empty_response"

    normalized = _fold(content)
    if len(content.strip()) < 350:
        return False, "report_too_short"

    required_sections = ("hechos", "hallazgos", "incertidumbres", "recomendaciones")
    for section in required_sections:
        pattern = rf"(?m)^\s*#{{1,6}}\s+[^\n]*\b{section}\b[^\n]*$"
        if not re.search(pattern, normalized):
            return False, f"missing_section:{section}"

    topic_terms = {
        "connectivity": ("conectividad", "internet", "gateway", "puerta de enlace"),
        "link": ("enlace", "asociacion", "link"),
        "signal": ("senal", "rssi", "dbm"),
        "ip_addressing": (" direccionamiento", " direccion ip", " ip ", "ip local"),
        "routes": ("ruta", "enrutamiento"),
        "dns": ("dns", "resolucion de nombres"),
    }
    padded = f" {normalized} "
    for topic, terms in topic_terms.items():
        if not any(term in padded for term in terms):
            return False, f"missing_topic:{topic}"

    sentence_count = len(re.findall(r"[.!?](?:\s|$)", content))
    if sentence_count < 4:
        return False, "insufficient_analysis_sentences"

    prose_lines = [
        line.strip() for line in content.splitlines()
        if line.strip()
        and not line.lstrip().startswith("#")
        and not line.lstrip().startswith(("-", "*", "•"))
    ]
    if len([line for line in prose_lines if len(line) >= 35]) < 3:
        return False, "insufficient_explanatory_prose"

    return True, "wifi_diagnostic_report_accepted"


__all__ = ["validate_wifi_diagnostic_report"]
