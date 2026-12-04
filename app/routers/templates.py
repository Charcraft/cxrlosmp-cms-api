"""Endpoints 1-4: plantillas."""
from datetime import timedelta

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.idempotency import run_idempotent
from app.ids import iso
from app.models import Document, DocStatus, Template
from app.schemas import TemplateCreate, TemplateDeleteIn, TemplateDeleteOut, TemplateOut, TemplatePage, TemplateUpdate
from app.security import require_admin

router = APIRouter(prefix="/api/v1/templates", tags=["Plantillas"], dependencies=[Depends(require_admin)])


def template_out(t: Template) -> dict:
    return {
        "template_id": t.template_id,
        "name": t.name,
        "target_type": t.target_type,
        "is_default": t.is_default,
        "allow_published_edit": t.allow_published_edit,
        "metadata_contract": t.metadata_contract,
        "layout_structure": t.layout_structure,
        "created_at": iso(t.created_at),
    }


def _get(db: Session, template_id: str) -> Template:
    t = db.get(Template, template_id)
    if t is None:
        raise HTTPException(404, "La plantilla no existe.")
    return t


@router.post("", status_code=201, response_model=TemplateOut, summary="Crear plantilla")
def create_template(
    body: TemplateCreate,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    def action():
        if not body.metadata_contract:
            raise HTTPException(422, "metadata_contract no puede estar vacío.")
        if db.scalar(select(Template).where(Template.name == body.name)):
            raise HTTPException(409, "Ya existe una plantilla con ese nombre.")
        first = db.scalar(select(func.count()).select_from(Template)) == 0
        make_default = body.is_default or first
        if make_default:
            for other in db.scalars(select(Template).where(Template.is_default.is_(True))):
                other.is_default = False
        t = Template(
            name=body.name,
            target_type=body.target_type.value,
            is_default=make_default,
            allow_published_edit=body.allow_published_edit,
            metadata_contract=[c.model_dump(mode="json") for c in body.metadata_contract],
            layout_structure=body.layout_structure,
        )
        db.add(t)
        db.flush()
        return 201, template_out(t)

    return run_idempotent(db, idempotency_key, "templates.create", timedelta(hours=24), action)


@router.get("", response_model=TemplatePage, summary="Listar plantillas")
def list_templates(
    target_type: str | None = None,
    cursor: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    q = select(Template).order_by(Template.template_id)
    if target_type:
        q = q.where(Template.target_type == target_type)
    if cursor:
        q = q.where(Template.template_id > cursor)
    rows = list(db.scalars(q.limit(limit + 1)))
    next_cursor = rows[limit - 1].template_id if len(rows) > limit else None
    return {"items": [template_out(t) for t in rows[:limit]], "next_cursor": next_cursor}


@router.put("/{template_id}", response_model=TemplateOut, summary="Actualizar plantilla")
def update_template(template_id: str, body: TemplateUpdate, db: Session = Depends(get_db)):
    t = _get(db, template_id)
    extra = body.model_extra or {}
    if "target_type" in extra and extra["target_type"] != t.target_type:
        raise HTTPException(409, "target_type es inmutable.")
    if "allow_published_edit" in extra and extra["allow_published_edit"] != t.allow_published_edit:
        raise HTTPException(409, "allow_published_edit es inmutable.")
    if t.is_default and not body.is_default:
        raise HTTPException(422, "Debe existir una plantilla por defecto: marca otra como predeterminada.")
    if not body.metadata_contract:
        raise HTTPException(422, "metadata_contract no puede estar vacío.")
    clash = db.scalar(select(Template).where(Template.name == body.name, Template.template_id != template_id))
    if clash:
        raise HTTPException(409, "Ya existe una plantilla con ese nombre.")
    if body.is_default and not t.is_default:
        for other in db.scalars(select(Template).where(Template.is_default.is_(True))):
            other.is_default = False
    t.name = body.name
    t.is_default = body.is_default
    t.metadata_contract = [c.model_dump(mode="json") for c in body.metadata_contract]
    t.layout_structure = body.layout_structure
    db.commit()
    return template_out(t)


@router.delete("/{template_id}", response_model=TemplateDeleteOut, summary="Eliminar plantilla con reasignación")
def delete_template(template_id: str, body: TemplateDeleteIn | None = Body(default=None), db: Session = Depends(get_db)):
    t = _get(db, template_id)
    if db.scalar(select(func.count()).select_from(Template)) <= 1:
        raise HTTPException(409, "No se puede eliminar la última plantilla del sistema.")
    fallback_id = body.fallback_template_id if body else None
    fallback: Template | None = None
    if fallback_id:
        fallback = db.get(Template, fallback_id)
        if fallback is None or fallback.template_id == template_id:
            raise HTTPException(422, "fallback_template_id no existe.")
    if fallback is None or t.is_default:
        fallback = db.scalar(
            select(Template).where(Template.template_id != template_id).order_by(Template.created_at.desc())
        )
    if t.is_default:
        fallback.is_default = True

    drafts = list(db.scalars(select(Document).where(
        Document.template_id == template_id,
        Document.status.in_([DocStatus.BORRADOR, DocStatus.EN_REVISION]),
    )))
    for doc in drafts:
        doc.template_id = fallback.template_id
    db.delete(t)
    db.commit()
    return {
        "deleted_template_id": template_id,
        "reassigned_drafts_count": len(drafts),
        "active_fallback_template_id": fallback.template_id,
    }
