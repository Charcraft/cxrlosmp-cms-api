"""Agente de la consola, llaves MCP, bitácora de cambios y respaldo del contenido."""
import json
import secrets
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.ids import iso, now_utc
from app.mcp_server import digest
from app.models import Activity, ApiToken, Document, Movement, Project, Task, Template
from app.routers.business import movement_out, project_names, task_out
from app.routers.projects import project_out
from app.security import require_admin
from app.services import agent, tools
from app.services.dates import today
from app.services.documents import to_out

router = APIRouter(prefix="/api/v1", tags=["Agente y MCP"], dependencies=[Depends(require_admin)])


class ToolCall(BaseModel):
    id: str = Field(max_length=60)
    name: str = Field(max_length=60)
    args: dict[str, Any]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "tool"]
    content: str = Field(max_length=60_000)
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class ChatIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=400)
    decisions: dict[str, bool] = Field(default_factory=dict, description="id de la llamada pendiente → aprobada")


class TokenIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    scope: Literal["lectura", "edicion", "total"] = "edicion"


def token_out(t: ApiToken) -> dict:
    return {"token_id": t.token_id, "name": t.name, "scope": t.scope, "created_at": iso(t.created_at), "last_used_at": iso(t.last_used_at)}


@router.get("/agent", summary="Estado del agente y sus herramientas")
def agent_status():
    return {
        "configured": agent.configured(), "provider": settings.agent_provider or None, "model": settings.agent_model or None,
        "tools": [{"name": t.name, "title": t.title, "description": t.description, "scope": t.scope} for t in tools.REGISTRY.values()],
    }


@router.post("/agent/chat", summary="Conversar con el agente (NDJSON, un evento por línea)")
def chat(body: ChatIn):
    if not agent.configured():
        raise HTTPException(503, "El agente no tiene un modelo configurado. Define AGENT_PROVIDER y AGENT_MODEL en el servidor.")
    history = [m.model_dump(exclude_none=True) for m in body.messages]
    stream = (json.dumps(e, ensure_ascii=False) + "\n" for e in agent.run(history, body.decisions))
    return StreamingResponse(stream, media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


@router.post("/agent/warm", status_code=202, summary="Preparar el modelo local")
def warm(jobs: BackgroundTasks):
    if agent.configured():
        jobs.add_task(agent.warm_up)
    return {"status": "preparando"}


@router.get("/tokens", summary="Listar llaves MCP")
def list_tokens(db: Session = Depends(get_db)):
    return [token_out(t) for t in db.scalars(select(ApiToken).order_by(ApiToken.created_at.desc()))]


@router.post("/tokens", status_code=201, summary="Crear llave MCP (solo se muestra una vez)")
def create_token(body: TokenIn, db: Session = Depends(get_db)):
    secret = "cms_" + secrets.token_urlsafe(32)
    row = ApiToken(name=body.name.strip(), scope=body.scope, digest=digest(secret))
    db.add(row)
    db.commit()
    return {**token_out(row), "token": secret}


@router.delete("/tokens/{token_id}", status_code=204, summary="Revocar llave MCP")
def revoke_token(token_id: str, db: Session = Depends(get_db)):
    row = db.get(ApiToken, token_id)
    if row is None:
        raise HTTPException(404, "La llave no existe.")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.get("/activity", summary="Cambios hechos por el agente y por MCP")
def activity(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    rows = db.scalars(select(Activity).order_by(Activity.at.desc(), Activity.activity_id.desc()).limit(limit))
    return [{"activity_id": a.activity_id, "actor": a.actor, "tool": a.tool, "title": tools.REGISTRY[a.tool].title if a.tool in tools.REGISTRY else a.tool,
             "detail": a.detail, "at": iso(a.at)} for a in rows]


@router.get("/export", summary="Descargar todo el contenido en JSON")
def export(db: Session = Depends(get_db)):
    names = project_names(db)
    data = {
        "generado": iso(now_utc()),
        "plantillas": [{c.name: getattr(t, c.name) if c.name != "created_at" else iso(t.created_at) for c in Template.__table__.columns} for t in db.scalars(select(Template))],
        "documentos": [to_out(d) for d in db.scalars(select(Document))],
        "proyectos": [project_out(p) for p in db.scalars(select(Project))],
        "movimientos": [movement_out(m, names) for m in db.scalars(select(Movement).order_by(Movement.day))],
        "tareas": [task_out(t, names) for t in db.scalars(select(Task))],
    }
    return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="cms-cxrlosmp-{today().isoformat()}.json"'})
