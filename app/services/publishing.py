"""Publicar (ahora o programado) e historial de versiones de un documento."""
import asyncio
import logging

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.ids import aware, now_utc
from app.models import Activity, Document, DocStatus, DocumentVersion, Template
from app.services import neighbors
from app.services.documents import contract_violations, freeze

log = logging.getLogger("cms.publishing")
MAX_VERSIONS = 50


# ---------- Versiones ----------
def save_version(db: Session, doc: Document, reason: str, actor: str) -> DocumentVersion:
    """Guarda el estado actual del documento como una versión numerada (conserva las últimas 50)."""
    last = db.scalar(select(func.max(DocumentVersion.number)).where(DocumentVersion.document_id == doc.document_id)) or 0
    v = DocumentVersion(
        document_id=doc.document_id, number=last + 1, reason=reason, actor=actor[:120],
        title=doc.title, slug=doc.slug, status=doc.status,
        metadata_values=dict(doc.metadata_values or {}), canvas_blocks=list(doc.canvas_blocks or []),
    )
    db.add(v)
    if last + 1 > MAX_VERSIONS:
        db.execute(delete(DocumentVersion).where(
            DocumentVersion.document_id == doc.document_id, DocumentVersion.number <= last + 1 - MAX_VERSIONS))
    return v


def ensure_baseline(db: Session, doc: Document, actor: str) -> None:
    """Documentos creados antes del historial: su estado actual se guarda como versión 1 antes del primer cambio."""
    has_any = db.scalar(select(DocumentVersion.version_id).where(DocumentVersion.document_id == doc.document_id).limit(1))
    if not has_any:
        save_version(db, doc, "original", actor)


def same_content(doc: Document, title: str, slug: str, metadata: dict, blocks: list) -> bool:
    strip = lambda bs: [{k: b.get(k) for k in ("block_type", "content_payload", "style_config")} for b in bs or []]  # noqa: E731
    return doc.title == title and doc.slug == slug and (doc.metadata_values or {}) == (metadata or {}) and strip(doc.canvas_blocks) == strip(blocks)


# ---------- Publicar ----------
def check_publishable(db: Session, doc: Document, override: bool) -> Template:
    if doc.status not in (DocStatus.BORRADOR, DocStatus.EN_REVISION):
        raise HTTPException(409, "Solo se publica un borrador o un documento en revisión.")
    template = db.get(Template, doc.template_id)
    if template is None:
        raise HTTPException(422, "La plantilla del documento ya no existe.")
    problems = contract_violations(template.metadata_contract, doc.metadata_values)
    if problems:
        raise HTTPException(422, "Metadatos incompletos: " + "; ".join(problems))
    findings = (doc.latest_review or {}).get("findings") or []
    if findings and not override:
        raise HTTPException(409, f"La revisión tiene {len(findings)} observaciones. Confirma para publicar de todos modos.")
    return template


def publish_doc(db: Session, doc: Document, override: bool, actor: str) -> bool:
    """Congela la plantilla, publica y avisa al pipeline. Devuelve si el pipeline aceptó el aviso."""
    template = check_publishable(db, doc, override)
    ensure_baseline(db, doc, actor)
    doc.frozen_template = freeze(template)
    doc.status = DocStatus.PUBLICADO
    doc.published_at = doc.updated_at = now_utc()
    doc.scheduled_at = None
    doc.scheduled_override = None
    save_version(db, doc, "publicación", actor)
    return neighbors.trigger_pipeline(doc.document_id, "publish")


# ---------- Planificador ----------
def publish_due(db: Session) -> list[str]:
    """Publica lo que ya llegó a su hora. Si algo falla, se cancela su programación y queda anotado en la bitácora."""
    done = []
    due = db.scalars(select(Document).where(Document.scheduled_at.is_not(None), Document.scheduled_at <= now_utc()))
    for doc in list(due):
        try:
            publish_doc(db, doc, bool(doc.scheduled_override), "planificador")
            db.add(Activity(actor="planificador", tool="publicar_programado", detail=f"Publicó «{doc.title}» a su hora."[:300]))
            done.append(doc.document_id)
        except HTTPException as exc:
            doc.scheduled_at = None
            doc.scheduled_override = None
            db.add(Activity(actor="planificador", tool="publicar_programado",
                            detail=f"No publicó «{doc.title}»: {exc.detail}"[:300]))
        db.commit()
    return done


async def loop(every_s: int = 30) -> None:
    while True:
        try:
            await asyncio.to_thread(_tick)
        except Exception:  # noqa: BLE001 — el planificador nunca debe tumbar la API
            log.exception("Planificador: error al publicar programados")
        await asyncio.sleep(every_s)


def _tick() -> None:
    with SessionLocal() as db:
        publish_due(db)


def scheduled_in_future(when) -> bool:
    return aware(when) > now_utc()
