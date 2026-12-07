"""Endpoints 5-14: documentos, ciclo de vida, vista previa en tiempo real y métricas."""
import asyncio
import json
from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

import jwt

from app.config import settings
from app.db import SessionLocal, get_db
from app.idempotency import run_idempotent
from app.ids import iso, now_utc, uuid7
from app.models import ContentType, Document, DocStatus, DocumentVersion, Template
from app.schemas import (
    ArchiveOut, CanvasBlockIn, DocumentCreate, DocumentCreated, DocumentOut, DocumentPage, DocumentUpdate,
    DocumentUpdated, MetricsOut, PublishIn, PublishOut, ReviewReportIn, ReviewReportOut, ReviewSubmitted,
    ScheduleIn, VersionOut, VersionSummary,
)
from app.security import require_admin, require_agent_token
from app.services import insights, neighbors, publishing, review_agent
from app.services.dates import TZ
from app.services.text import reading_minutes
from app.services.documents import contract_violations, freeze, has_text, normalize_blocks, to_out, to_summary

router = APIRouter(prefix="/api/v1/documents", tags=["Documentos"])
admin = [Depends(require_admin)]


def _get(db: Session, document_id: str) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise HTTPException(404, "El documento no existe.")
    return doc


def _check_template(db: Session, template_id: str, content_type: str) -> Template:
    t = db.get(Template, template_id)
    if t is None:
        raise HTTPException(422, "template_id no existe.")
    if t.target_type != content_type:
        raise HTTPException(422, f"La plantilla es para {t.target_type} y el documento es {content_type}.")
    return t


def _slug_taken(db: Session, slug: str, except_id: str | None = None) -> bool:
    q = select(Document.document_id).where(Document.slug == slug)
    if except_id:
        q = q.where(Document.document_id != except_id)
    return db.scalar(q) is not None


def _with_reading_time(content_type: str, values: dict | None, blocks: list[dict]) -> dict:
    """El tiempo de lectura del blog se cuenta de las palabras; no se captura a mano."""
    values = dict(values or {})
    if content_type == ContentType.DEV_BLOG:
        values["reading_time"] = reading_minutes(blocks)
    return values


def _editable_or_409(doc: Document) -> None:
    if doc.status == DocStatus.ARCHIVADO:
        raise HTTPException(409, "El documento está archivado y ya no se puede editar.")
    if doc.status == DocStatus.PUBLICADO and not (doc.frozen_template or {}).get("allow_published_edit"):
        raise HTTPException(409, "Esta publicación no admite cambios (su plantilla no permite editar lo publicado).")


@router.get("", response_model=DocumentPage, dependencies=admin, summary="Listar documentos")
def list_documents(
    content_type: str | None = None,
    status: str | None = None,
    q: str | None = Query(None, description="Busca en título y slug."),
    tag: str | None = Query(None, description="Etiqueta principal (canonical_tag) del blog."),
    scheduled: bool = Query(False, description="Solo los que tienen publicación programada."),
    cursor: str | None = None,
    limit: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db),
):
    query = select(Document).order_by(Document.document_id.desc())
    if content_type:
        query = query.where(Document.content_type == content_type)
    if status:
        query = query.where(Document.status == status)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Document.title.ilike(like), Document.slug.ilike(like)))
    if scheduled:
        query = query.where(Document.scheduled_at.is_not(None))
    if cursor:
        query = query.where(Document.document_id < cursor)
    if tag:
        # La etiqueta vive en metadatos (JSON): se filtra aquí para funcionar igual en SQLite y PostgreSQL.
        wanted = tag.strip().lower().lstrip("#")
        rows = [d for d in db.scalars(query) if str((d.metadata_values or {}).get("canonical_tag", "")).strip().lower().lstrip("#") == wanted][: limit + 1]
    else:
        rows = list(db.scalars(query.limit(limit + 1)))
    next_cursor = rows[limit - 1].document_id if len(rows) > limit else None
    return {"items": [to_summary(d) for d in rows[:limit]], "next_cursor": next_cursor}


@router.post("", status_code=201, response_model=DocumentCreated, dependencies=admin, summary="Crear documento en borrador")
def create_document(
    body: DocumentCreate,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: str = Depends(require_admin),
):
    def action():
        if _slug_taken(db, body.slug):
            raise HTTPException(409, "Ese slug ya está registrado.")
        _check_template(db, body.template_id, body.content_type.value)
        blocks = normalize_blocks(body.canvas_blocks)
        doc = Document(
            title=body.title.strip(),
            slug=body.slug,
            content_type=body.content_type.value,
            status=DocStatus.BORRADOR,
            template_id=body.template_id,
            metadata_values=_with_reading_time(body.content_type.value, body.metadata_values, blocks),
            canvas_blocks=blocks,
            updated_at=now_utc(),
        )
        db.add(doc)
        db.flush()
        publishing.save_version(db, doc, "creación", actor)
        db.flush()
        return 201, {
            "document_id": doc.document_id, "status": doc.status, "slug": doc.slug,
            "template_id": doc.template_id, "updated_at": iso(doc.updated_at),
        }

    return run_idempotent(db, idempotency_key, "documents.create", timedelta(hours=24), action)


@router.get("/{document_id}", response_model=DocumentOut, dependencies=admin, summary="Obtener documento")
def get_document(document_id: str, db: Session = Depends(get_db)):
    return to_out(_get(db, document_id))


@router.put("/{document_id}", response_model=DocumentUpdated, dependencies=admin,
            responses={202: {"model": DocumentUpdated}}, summary="Editar lienzo y metadatos")
def update_document(document_id: str, body: DocumentUpdate, db: Session = Depends(get_db),
                    actor: str = Depends(require_admin)):
    doc = _get(db, document_id)
    _editable_or_409(doc)
    if body.slug != doc.slug and _slug_taken(db, body.slug, doc.document_id):
        raise HTTPException(409, "Ese slug ya está registrado.")
    published = doc.status == DocStatus.PUBLICADO
    if published:
        problems = contract_violations(doc.frozen_template["metadata_contract"], body.metadata_values)
        if problems:
            raise HTTPException(422, "Metadatos incompletos: " + "; ".join(problems))
    elif body.template_id and body.template_id != doc.template_id:
        _check_template(db, body.template_id, doc.content_type)
        doc.template_id = body.template_id

    new_blocks = normalize_blocks(body.canvas_blocks)
    new_meta = _with_reading_time(doc.content_type, body.metadata_values, new_blocks)
    changed = not publishing.same_content(doc, body.title.strip(), body.slug, new_meta, new_blocks)
    if changed:
        publishing.ensure_baseline(db, doc, actor)
    doc.title = body.title.strip()
    doc.slug = body.slug
    doc.canvas_blocks = new_blocks
    doc.metadata_values = new_meta
    doc.updated_at = now_utc()
    if changed:
        publishing.save_version(db, doc, "edición", actor)
    if doc.status == DocStatus.EN_REVISION:
        doc.status = DocStatus.BORRADOR  # corregir hallazgos regresa el documento a borrador
    triggered = neighbors.trigger_pipeline(doc.document_id, "published-edit") if published else False
    db.commit()
    body_out = {"document_id": doc.document_id, "status": doc.status,
                "updated_at": iso(doc.updated_at), "recompilation_triggered": triggered}
    return JSONResponse(body_out, status_code=202 if published and not triggered and settings.pipeline_hook_url else 200)


@router.post("/{document_id}/submit-review", response_model=ReviewSubmitted, dependencies=admin,
             summary="Enviar a revisión del agente experto")
def submit_review(
    document_id: str,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    def action():
        doc = _get(db, document_id)
        if doc.status != DocStatus.BORRADOR:
            raise HTTPException(409, "Solo un borrador puede enviarse a revisión.")
        if not has_text(doc.canvas_blocks):
            raise HTTPException(422, "El lienzo no tiene contenido de texto para revisar.")
        doc.status = DocStatus.EN_REVISION
        doc.latest_review = review_agent.audit(doc.canvas_blocks)  # el agente local responde al instante
        doc.updated_at = now_utc()
        db.flush()
        return 200, {"document_id": doc.document_id, "status": doc.status, "latest_review": doc.latest_review}

    return run_idempotent(db, idempotency_key, f"review.submit:{document_id}", timedelta(hours=1), action)


@router.post("/{document_id}/review-report", response_model=ReviewReportOut,
             dependencies=[Depends(require_agent_token)], summary="Callback del agente experto")
def review_report(
    document_id: str,
    body: ReviewReportIn,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    def action():
        doc = _get(db, document_id)
        if doc.status != DocStatus.EN_REVISION:
            raise HTTPException(409, "El documento no está en revisión.")
        doc.latest_review = body.model_dump(mode="json")
        doc.updated_at = now_utc()
        db.flush()
        return 200, {"document_id": doc.document_id, "status": doc.status,
                     "report_id": body.report_id, "updated_at": iso(doc.updated_at)}

    return run_idempotent(db, idempotency_key, f"review.report:{document_id}", timedelta(hours=24), action)


@router.post("/{document_id}/publish", response_model=PublishOut, dependencies=admin,
             summary="Publicar y avisar al pipeline estático")
def publish(
    document_id: str,
    body: PublishIn | None = None,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: str = Depends(require_admin),
):
    override = bool(body and body.override_review_warnings)

    def action():
        doc = _get(db, document_id)
        triggered = publishing.publish_doc(db, doc, override, actor)
        db.flush()
        code = 202 if settings.pipeline_hook_url and not triggered else 200
        return code, {"document_id": doc.document_id, "status": doc.status,
                      "frozen_template": doc.frozen_template, "published_at": iso(doc.published_at)}

    return run_idempotent(db, idempotency_key, f"publish:{document_id}", timedelta(hours=24), action)


@router.post("/{document_id}/archive", response_model=ArchiveOut, dependencies=admin, summary="Archivar publicación")
def archive(
    document_id: str,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    def action():
        doc = _get(db, document_id)
        if doc.status != DocStatus.PUBLICADO:
            raise HTTPException(409, "Solo se archiva una publicación. Los borradores se eliminan.")
        doc.status = DocStatus.ARCHIVADO
        doc.updated_at = now_utc()
        neighbors.trigger_pipeline(doc.document_id, "archive")
        db.flush()
        return 200, {"document_id": doc.document_id, "status": doc.status, "updated_at": iso(doc.updated_at)}

    return run_idempotent(db, idempotency_key, f"archive:{document_id}", timedelta(hours=24), action)


@router.post("/{document_id}/schedule", response_model=DocumentOut, dependencies=admin, summary="Programar la publicación")
def schedule(document_id: str, body: ScheduleIn, db: Session = Depends(get_db)):
    """Valida ahora (contrato de metadatos y revisión) y deja que el planificador publique a la hora indicada."""
    doc = _get(db, document_id)
    publishing.check_publishable(db, doc, body.override_review_warnings)
    when = body.publish_at if body.publish_at.tzinfo else body.publish_at.replace(tzinfo=TZ)
    when = when.astimezone(timezone.utc)
    if when <= now_utc() + timedelta(minutes=1):
        raise HTTPException(422, "Elige una hora al menos un minuto en el futuro (o publica ahora).")
    if when > now_utc() + timedelta(days=366):
        raise HTTPException(422, "Solo se puede programar hasta un año adelante.")
    doc.scheduled_at = when
    doc.scheduled_override = body.override_review_warnings
    db.commit()
    return to_out(doc)


@router.delete("/{document_id}/schedule", response_model=DocumentOut, dependencies=admin, summary="Cancelar la publicación programada")
def unschedule(document_id: str, db: Session = Depends(get_db)):
    doc = _get(db, document_id)
    doc.scheduled_at = None
    doc.scheduled_override = None
    db.commit()
    return to_out(doc)


def _version_summary(v: DocumentVersion) -> dict:
    return {"number": v.number, "reason": v.reason, "actor": v.actor, "title": v.title, "status": v.status,
            "blocks": len(v.canvas_blocks or []), "created_at": iso(v.created_at)}


@router.get("/{document_id}/versions", response_model=list[VersionSummary], dependencies=admin, summary="Historial de versiones")
def versions(document_id: str, db: Session = Depends(get_db)):
    _get(db, document_id)
    rows = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == document_id).order_by(DocumentVersion.number.desc()))
    return [_version_summary(v) for v in rows]


def _version(db: Session, document_id: str, number: int) -> DocumentVersion:
    v = db.scalar(select(DocumentVersion).where(DocumentVersion.document_id == document_id, DocumentVersion.number == number))
    if v is None:
        raise HTTPException(404, "Esa versión no existe.")
    return v


@router.get("/{document_id}/versions/{number}", response_model=VersionOut, dependencies=admin, summary="Ver una versión")
def version(document_id: str, number: int, db: Session = Depends(get_db)):
    v = _version(db, document_id, number)
    return {**_version_summary(v), "slug": v.slug, "metadata_values": v.metadata_values or {}, "canvas_blocks": v.canvas_blocks}


@router.post("/{document_id}/versions/{number}/restore", response_model=DocumentOut, dependencies=admin,
             summary="Restaurar una versión")
def restore(document_id: str, number: int, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    """Copia el contenido de esa versión al documento y lo guarda como una versión nueva (no borra nada)."""
    doc = _get(db, document_id)
    _editable_or_409(doc)
    v = _version(db, document_id, number)
    if v.slug != doc.slug and _slug_taken(db, v.slug, doc.document_id):
        raise HTTPException(409, f"No se puede restaurar: el slug «{v.slug}» ya lo usa otro documento.")
    published = doc.status == DocStatus.PUBLICADO
    if published:
        problems = contract_violations(doc.frozen_template["metadata_contract"], v.metadata_values)
        if problems:
            raise HTTPException(422, "Esa versión no cumple el contrato de la plantilla: " + "; ".join(problems))
    publishing.ensure_baseline(db, doc, actor)
    doc.title, doc.slug = v.title, v.slug
    doc.metadata_values = dict(v.metadata_values or {})
    doc.canvas_blocks = list(v.canvas_blocks or [])
    doc.updated_at = now_utc()
    if doc.status == DocStatus.EN_REVISION:
        doc.status = DocStatus.BORRADOR
    publishing.save_version(db, doc, f"restauración de v{number}", actor)
    if published:
        neighbors.trigger_pipeline(doc.document_id, "restore")
    db.commit()
    return to_out(doc)


@router.delete("/{document_id}", status_code=204, dependencies=admin, summary="Eliminar borrador")
def delete_document(document_id: str, db: Session = Depends(get_db)):
    doc = _get(db, document_id)
    if doc.status in (DocStatus.PUBLICADO, DocStatus.ARCHIVADO):
        raise HTTPException(409, "Las publicaciones no se eliminan: archívalas.")
    db.delete(doc)
    db.execute(DocumentVersion.__table__.delete().where(DocumentVersion.document_id == doc.document_id))
    db.commit()
    return Response(status_code=204)


@router.get("/{document_id}/metrics", response_model=MetricsOut, dependencies=admin, summary="Visitas medidas de una entrada")
def metrics(document_id: str, db: Session = Depends(get_db)):
    doc = _get(db, document_id)
    if doc.status in (DocStatus.BORRADOR, DocStatus.EN_REVISION):
        raise HTTPException(409, "Solo los documentos publicados tienen métricas.")
    return insights.document_metrics(db, doc)


@router.websocket("/{document_id}/live-preview")
async def live_preview(websocket: WebSocket, document_id: str, token: str | None = None):
    """Canal de vista dividida. El navegador no puede mandar encabezados en un WebSocket,
    así que el JWT llega en ?token=. Cada evento con deltas devuelve el lienzo normalizado."""
    try:
        jwt.decode(token or "", settings.jwt_secret, algorithms=["HS256"])
    except jwt.InvalidTokenError:
        await websocket.close(code=4401)
        return
    with SessionLocal() as db:
        doc = db.get(Document, document_id)
        if doc is None:
            await websocket.close(code=4404)
            return
        try:
            _editable_or_409(doc)
        except HTTPException as exc:
            await websocket.accept()
            await websocket.send_json({"error": exc.detail})
            await websocket.close(code=4409)
            return
    await websocket.accept()
    session_id = uuid7()
    await websocket.send_json({"session_id": session_id, "status": "conectado", "sync_timestamp": iso(now_utc())})
    try:
        while True:
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=30)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "heartbeat", "sync_timestamp": iso(now_utc())})
                continue
            try:
                event = json.loads(raw)
                if event.get("type") == "ping":
                    await websocket.send_json({"type": "pong", "sync_timestamp": iso(now_utc())})
                    continue
                blocks = [CanvasBlockIn.model_validate(b) for b in event.get("delta_canvas_blocks", [])]
                payload = {
                    "canvas_blocks": normalize_blocks(blocks) if blocks else [],
                    "metadata_values": event.get("delta_metadata_values") or {},
                }
                await websocket.send_json({
                    "session_id": session_id,
                    "rendered_preview_payload": payload,
                    "sync_timestamp": iso(now_utc()),
                })
            except (ValueError, ValidationError, HTTPException) as exc:
                detail = exc.detail if isinstance(exc, HTTPException) else "Evento inválido."
                await websocket.send_json({"session_id": session_id, "error": detail, "sync_timestamp": iso(now_utc())})
    except WebSocketDisconnect:
        return
