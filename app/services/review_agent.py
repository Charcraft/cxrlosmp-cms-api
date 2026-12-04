"""Agente experto de revisión (vecino). Esta versión local es determinista: no usa IA.

Revisa erratas comunes, espacios dobles, palabras repetidas, imágenes sin texto alternativo,
párrafos demasiado largos y la jerarquía de encabezados. Un agente externo puede reemplazarlo
enviando su dictamen al callback POST /documents/{id}/review-report.
"""
import re
from typing import Any

from app.ids import iso, now_utc, uuid7

_TYPOS = {
    "haber si": "a ver si",
    "aveces": "a veces",
    "atravez": "a través",
    "osea": "o sea",
    "talvez": "tal vez",
    "enserio": "en serio",
    "porfavor": "por favor",
    "nose ": "no sé ",
    "hechar": "echar",
    "desición": "decisión",
}
_REPEATED = re.compile(r"\b(\w{3,})\s+\1\b", re.IGNORECASE)


def _texts(payload: dict[str, Any]) -> list[str]:
    out = []
    for key in ("text", "title", "body", "caption"):
        if isinstance(payload.get(key), str):
            out.append(payload[key])
    if isinstance(payload.get("items"), list):
        out.extend(str(i) for i in payload["items"])
    return out


def audit(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    previous_level = 0
    for block in sorted(blocks, key=lambda b: b["order_index"]):
        bid, line, kind = block["block_id"], block["order_index"], block["block_type"]
        payload = block.get("content_payload") or {}

        def add(issue: str, severity: str = "AVISO") -> None:
            findings.append({"block_id": bid, "line": line, "severity": severity, "issue": issue})

        for text in _texts(payload):
            lower = text.lower()
            for wrong, right in _TYPOS.items():
                if wrong in lower:
                    add(f"Errata: «{wrong.strip()}» → «{right.strip()}».")
            if "  " in text:
                add("Hay espacios dobles.")
            match = _REPEATED.search(text)
            if match:
                add(f"Palabra repetida: «{match.group(1)}».")
        if kind == "PARAGRAPH" and len(payload.get("text", "")) > 700:
            add("Párrafo muy largo: divídelo para que se lea mejor.")
        if kind == "IMAGE" and len(str(payload.get("alt", "")).strip()) < 5:
            add("La imagen necesita un texto alternativo descriptivo.", "ERROR")
        if kind == "HEADING":
            level = int(payload.get("level", 2))
            if previous_level and level > previous_level + 1:
                add(f"Salto de encabezado H{previous_level} → H{level}.")
            previous_level = level
    return {"report_id": uuid7(), "findings": findings, "audited_at": iso(now_utc())}
