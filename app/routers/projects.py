"""Negocios y proyectos propios. La landing muestra los marcados como destacados."""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.ids import iso, now_utc
from app.models import Project
from app.schemas import ProjectIn, ProjectOut
from app.security import require_admin

router = APIRouter(prefix="/api/v1/projects", tags=["Negocios y proyectos"], dependencies=[Depends(require_admin)])


def project_out(p: Project) -> dict:
    return {
        "project_id": p.project_id, "name": p.name, "slug": p.slug, "kind": p.kind, "status": p.status,
        "summary": p.summary, "url": p.url, "repo_url": p.repo_url, "stack": p.stack or [],
        "featured_on_landing": p.featured_on_landing, "sort_order": p.sort_order, "updated_at": iso(p.updated_at),
    }


def _apply(p: Project, body: ProjectIn) -> None:
    p.name = body.name.strip()
    p.slug = body.slug
    p.kind = body.kind.value
    p.status = body.status.value
    p.summary = body.summary.strip()
    p.url = str(body.url) if body.url else None
    p.repo_url = str(body.repo_url) if body.repo_url else None
    p.stack = body.stack
    p.featured_on_landing = body.featured_on_landing
    p.sort_order = body.sort_order
    p.updated_at = now_utc()


def _slug_taken(db: Session, slug: str, except_id: str | None = None) -> bool:
    q = select(Project.project_id).where(Project.slug == slug)
    if except_id:
        q = q.where(Project.project_id != except_id)
    return db.scalar(q) is not None


@router.get("", response_model=list[ProjectOut], summary="Listar negocios y proyectos")
def list_projects(kind: str | None = None, db: Session = Depends(get_db)):
    q = select(Project).order_by(Project.sort_order, Project.name)
    if kind:
        q = q.where(Project.kind == kind)
    return [project_out(p) for p in db.scalars(q)]


@router.post("", status_code=201, response_model=ProjectOut, summary="Registrar negocio o proyecto")
def create_project(body: ProjectIn, db: Session = Depends(get_db)):
    if _slug_taken(db, body.slug):
        raise HTTPException(409, "Ese slug ya está registrado.")
    p = Project()
    _apply(p, body)
    db.add(p)
    db.commit()
    return project_out(p)


@router.get("/{project_id}", response_model=ProjectOut, summary="Obtener negocio o proyecto")
def get_project(project_id: str, db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "No existe.")
    return project_out(p)


@router.put("/{project_id}", response_model=ProjectOut, summary="Actualizar negocio o proyecto")
def update_project(project_id: str, body: ProjectIn, db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "No existe.")
    if _slug_taken(db, body.slug, project_id):
        raise HTTPException(409, "Ese slug ya está registrado.")
    _apply(p, body)
    db.commit()
    return project_out(p)


@router.delete("/{project_id}", status_code=204, summary="Eliminar negocio o proyecto")
def delete_project(project_id: str, db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "No existe.")
    db.delete(p)
    db.commit()
    return Response(status_code=204)
