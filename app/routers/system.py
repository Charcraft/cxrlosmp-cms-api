"""Sesión del administrador, panel, instantánea para el pipeline y simulador del vecino analítico."""
from collections import Counter

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.ids import iso, now_utc
from app.models import Document, DocStatus, Project
from app.routers.projects import project_out
from app.schemas import DashboardOut, LoginIn, TokenOut
from app.security import create_token, require_admin, require_build_token, verify_admin
from app.services.documents import to_summary
from app.services.neighbors import simulated_metrics

router = APIRouter()


@router.get("/health", tags=["Sistema"], summary="Estado del servicio")
def health():
    return {"status": "ok", "service": "cms-core-api", "time": iso(now_utc())}


@router.post("/api/v1/auth/login", response_model=TokenOut, tags=["Sesión"], summary="Iniciar sesión")
def login(body: LoginIn):
    if not verify_admin(body.email, body.password):
        raise HTTPException(401, "Correo o contraseña incorrectos.")
    token, expires = create_token(body.email.lower())
    return {"access_token": token, "expires_in": expires}


@router.get("/api/v1/auth/me", tags=["Sesión"], summary="Usuario de la sesión")
def me(user: str = Depends(require_admin)):
    return {"email": user, "role": "admin"}


@router.get("/api/v1/dashboard", response_model=DashboardOut, tags=["Panel"], dependencies=[Depends(require_admin)],
            summary="Resumen del panel")
def dashboard(db: Session = Depends(get_db)):
    docs = list(db.scalars(select(Document)))
    projects = list(db.scalars(select(Project)))
    recent = sorted(docs, key=lambda d: d.updated_at, reverse=True)[:6]
    return {
        "documents_by_status": dict(Counter(d.status for d in docs)),
        "documents_by_type": dict(Counter(d.content_type for d in docs)),
        "projects_by_status": dict(Counter(p.status for p in projects)),
        "featured_projects": sum(1 for p in projects if p.featured_on_landing),
        "recent": [to_summary(d) for d in recent],
    }


@router.get("/api/v1/pipeline/snapshot", tags=["Pipeline estático"], dependencies=[Depends(require_build_token)],
            summary="Instantánea para compilar el blog y la landing")
def pipeline_snapshot(db: Session = Depends(get_db)):
    """Solo la consume el pipeline de compilación (token de servicio). No es contenido público."""
    published = db.scalars(
        select(Document).where(Document.status == DocStatus.PUBLICADO).order_by(Document.published_at.desc())
    )
    featured = db.scalars(
        select(Project).where(Project.featured_on_landing.is_(True)).order_by(Project.sort_order, Project.name)
    )
    return {
        "generated_at": iso(now_utc()),
        "documents": [
            {
                "document_id": d.document_id, "title": d.title, "slug": d.slug, "content_type": d.content_type,
                "metadata_values": d.metadata_values or {}, "canvas_blocks": d.canvas_blocks,
                "frozen_template": d.frozen_template, "published_at": iso(d.published_at),
            }
            for d in published
        ],
        "projects": [project_out(p) for p in featured],
    }


@router.get("/_vecinos/analytics/documents/{document_id}", tags=["Simulador de vecinos"],
            summary="Simulador del servicio analítico (solo desarrollo)")
def analytics_stub(document_id: str):
    return simulated_metrics(document_id, None)
