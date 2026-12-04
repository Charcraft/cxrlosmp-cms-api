"""Medición de visitas sin cookies ni IP guardada. Es el único endpoint que escribe sin sesión."""
import hashlib
import json
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import Document, DocStatus, Project, Visit
from app.services.dates import today

router = APIRouter(prefix="/api/v1/public", tags=["Medición"])
_BOT = re.compile(r"bot|crawl|spider|slurp|headless|lighthouse|preview|monitor|curl|wget|python|node|facebookexternalhit|whatsapp", re.I)


class VisitIn(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    site: str = Field(max_length=120)
    path: str = Field(default="inicio", max_length=160)
    ref: str = Field(default="", max_length=500)
    seconds: int | None = Field(default=None, ge=1, le=86_400)


def _allowed(db: Session, v: VisitIn, request: Request) -> bool:
    """El origen debe ser el propio blog o el sitio registrado en el proyecto: nadie más puede sumar visitas."""
    origin = urlsplit(request.headers.get("origin") or "").hostname
    if v.site == "blog":
        if origin != urlsplit("//" + request.headers.get("host", "")).hostname:
            return False
        return v.path == "inicio" or db.scalar(
            select(Document.document_id).where(Document.slug == v.path, Document.status == DocStatus.PUBLICADO)) is not None
    url = db.scalar(select(Project.url).where(Project.slug == v.site))
    return bool(url and origin and urlsplit(url).hostname == origin)


def _source(ref: str, request: Request) -> str:
    host = (urlsplit(ref).hostname or "").removeprefix("www.")
    own = urlsplit(request.headers.get("origin") or "").hostname
    return host[:80] if host and host != own else "directo"


@router.post("/visit", status_code=204, summary="Registrar visita o su tiempo de lectura")
async def visit(request: Request, db: Session = Depends(get_db)):
    done = Response(status_code=204)
    raw = await request.body()
    agent = request.headers.get("user-agent", "")
    if len(raw) > 2000 or not agent or _BOT.search(agent) or request.headers.get("sec-gpc") == "1" or request.headers.get("dnt") == "1":
        return done
    try:
        v = VisitIn.model_validate(json.loads(raw))
    except (ValueError, ValidationError):
        return done
    if not _allowed(db, v, request):
        return done
    current = db.get(Visit, v.id)
    if current:
        if v.seconds and current.site == v.site and v.seconds > (current.seconds or 0):
            current.seconds = min(v.seconds, 3600)
            db.commit()
        return done
    if v.seconds:
        return done
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "")).split(",")[0].strip()
    visitor = hashlib.sha256(f"{settings.jwt_secret}|{today()}|{ip}|{agent}".encode()).hexdigest()[:24]
    db.add(Visit(visit_id=v.id, site=v.site, path=v.path.strip() or "inicio", source=_source(v.ref, request), visitor=visitor))
    db.commit()
    return done
