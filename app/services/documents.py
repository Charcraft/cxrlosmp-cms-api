"""Reglas de dominio de Document: bloques, contrato de metadatos y serialización."""
from typing import Any

from fastapi import HTTPException

from app.ids import iso, uuid7
from app.models import Document, Template
from app.schemas import CanvasBlockIn

_TEXT_FIELDS = ("text", "title", "body", "code", "caption", "items", "cta_label")


def normalize_blocks(blocks: list[CanvasBlockIn]) -> list[dict[str, Any]]:
    """Ordena por order_index, renumera 1..N y asigna block_id a los bloques nuevos."""
    ordered = sorted(blocks, key=lambda b: b.order_index)
    out = []
    for i, block in enumerate(ordered, start=1):
        _check_payload(block)
        out.append({
            "block_id": block.block_id or uuid7(),
            "block_type": block.block_type.value,
            "order_index": i,
            "content_payload": block.content_payload,
            "style_config": block.style_config or None,
        })
    return out


def _check_payload(block: CanvasBlockIn) -> None:
    p = block.content_payload
    required = {
        "HEADING": ["text"],
        "PARAGRAPH": ["text"],
        "QUOTE": ["text"],
        "CODE": ["code", "language"],
        "IMAGE": ["src", "alt"],
        "LIST": ["items"],
        "SECTION": ["title", "body"],
    }[block.block_type.value]
    missing = [k for k in required if not p.get(k)]
    if missing:
        raise HTTPException(422, f"El bloque {block.block_type.value} #{block.order_index} necesita: {', '.join(missing)}.")
    if block.block_type.value == "LIST" and not isinstance(p.get("items"), list):
        raise HTTPException(422, f"El bloque LIST #{block.order_index} necesita 'items' como lista.")


def has_text(blocks: list[dict[str, Any]]) -> bool:
    for b in blocks:
        payload = b.get("content_payload") or {}
        for field in _TEXT_FIELDS:
            value = payload.get(field)
            if isinstance(value, str) and value.strip():
                return True
            if isinstance(value, list) and any(str(v).strip() for v in value):
                return True
    return False


def contract_violations(contract: list[dict[str, Any]], values: dict[str, Any] | None) -> list[str]:
    """Devuelve los problemas del contrato: campos obligatorios vacíos o con tipo incorrecto."""
    values = values or {}
    problems = []
    for rule in contract:
        key, kind = rule["field_key"], rule["expected_type"]
        value = values.get(key)
        empty = value is None or (isinstance(value, str) and not value.strip())
        if empty:
            if rule.get("is_required"):
                problems.append(f"'{key}' es obligatorio")
            continue
        ok = {
            "STRING": isinstance(value, str),
            "INT": isinstance(value, int) and not isinstance(value, bool),
            "BOOLEAN": isinstance(value, bool),
            "URL": isinstance(value, str) and value.startswith(("http://", "https://")),
        }.get(kind, True)
        if not ok:
            problems.append(f"'{key}' debe ser {kind}")
    return problems


def freeze(template: Template) -> dict[str, Any]:
    return {
        "template_id": template.template_id,
        "name": template.name,
        "layout_structure": template.layout_structure,
        "metadata_contract": template.metadata_contract,
        "allow_published_edit": template.allow_published_edit,
    }


def to_out(doc: Document) -> dict[str, Any]:
    return {
        "document_id": doc.document_id,
        "title": doc.title,
        "slug": doc.slug,
        "content_type": doc.content_type,
        "status": doc.status,
        "template_id": doc.template_id,
        "frozen_template": doc.frozen_template,
        "metadata_values": doc.metadata_values or {},
        "canvas_blocks": doc.canvas_blocks,
        "latest_review": doc.latest_review,
        "updated_at": iso(doc.updated_at),
        "published_at": iso(doc.published_at),
        "scheduled_at": iso(doc.scheduled_at),
    }


def to_summary(doc: Document) -> dict[str, Any]:
    return {
        "document_id": doc.document_id,
        "title": doc.title,
        "slug": doc.slug,
        "content_type": doc.content_type,
        "status": doc.status,
        "updated_at": iso(doc.updated_at),
        "published_at": iso(doc.published_at),
        "scheduled_at": iso(doc.scheduled_at),
        "tag": (doc.metadata_values or {}).get("canonical_tag"),
    }
