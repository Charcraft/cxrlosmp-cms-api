"""Estadísticas con datos reales, movimientos de dinero, tareas e integraciones."""
import hmac
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.ids import iso, now_utc
from app.models import Movement, Order, Project, SyncState, Task, Visit
from app.security import require_admin
from app.services import insights, monitor
from app.services.dates import today

router = APIRouter(prefix="/api/v1", tags=["Estadísticas y negocio"], dependencies=[Depends(require_admin)])
ingest_router = APIRouter(prefix="/api/v1/ingest", tags=["Integraciones"])
Days = Query(30, ge=7, le=730)


class MovementIn(BaseModel):
    project_id: str
    kind: str = Field(pattern="^(INGRESO|GASTO)$")
    amount: float = Field(gt=0, le=10_000_000, description="Pesos, con centavos")
    day: date | None = None
    concept: str = Field(min_length=3, max_length=160)


class TaskIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    project_id: str | None = None
    due: date | None = None


class TaskPatch(BaseModel):
    done: bool


def movement_out(m: Movement, names: dict[str, str]) -> dict:
    return {"movement_id": m.movement_id, "project_id": m.project_id, "project": names.get(m.project_id), "kind": m.kind,
            "amount": m.amount_cents / 100, "day": m.day.isoformat(), "concept": m.concept, "source": m.source}


def task_out(t: Task, names: dict[str, str]) -> dict:
    return {"task_id": t.task_id, "title": t.title, "project_id": t.project_id, "project": names.get(t.project_id or ""),
            "due": t.due.isoformat() if t.due else None, "done_at": iso(t.done_at), "created_at": iso(t.created_at),
            "overdue": bool(t.due and not t.done_at and t.due < today())}


def project_names(db: Session) -> dict[str, str]:
    return {p.project_id: p.name for p in db.scalars(select(Project))}


def _project(db: Session, project_id: str) -> Project:
    p = db.get(Project, project_id)
    if p is None:
        raise HTTPException(422, "Ese negocio o proyecto no existe.")
    return p


@router.get("/insights/business", summary="Ingresos, gastos y pedidos del periodo")
def business(days: int = Days, project_id: str | None = None, db: Session = Depends(get_db)):
    return insights.business(db, days, project_id)


@router.get("/insights/traffic", summary="Visitas medidas sin cookies")
def traffic(days: int = Days, site: str | None = None, db: Session = Depends(get_db)):
    return insights.traffic(db, days, site)


@router.get("/insights/sites", summary="Disponibilidad de los sitios y actividad de los repositorios")
def sites(db: Session = Depends(get_db)):
    return {"sitios": insights.sites(db), "repositorios": insights.repos(db)}


@router.post("/insights/sites/check", summary="Revisar los sitios ahora")
def check_now():
    return {"revisados": monitor.check_sites()}


@router.get("/movements", summary="Listar movimientos")
def list_movements(project_id: str | None = None, limit: int = Query(200, ge=1, le=500), db: Session = Depends(get_db)):
    q = select(Movement).order_by(Movement.day.desc(), Movement.movement_id.desc()).limit(limit)
    if project_id:
        q = q.where(Movement.project_id == project_id)
    names = project_names(db)
    return [movement_out(m, names) for m in db.scalars(q)]


def add_movement(db: Session, body: MovementIn, source: str) -> dict:
    _project(db, body.project_id)
    m = Movement(project_id=body.project_id, kind=body.kind, amount_cents=round(body.amount * 100), day=body.day or today(),
                 concept=body.concept.strip(), source=source)
    db.add(m)
    db.commit()
    return movement_out(m, project_names(db))


@router.post("/movements", status_code=201, summary="Registrar ingreso o gasto")
def create_movement(body: MovementIn, db: Session = Depends(get_db)):
    return add_movement(db, body, "manual")


@router.delete("/movements/{movement_id}", status_code=204, summary="Eliminar movimiento capturado a mano")
def delete_movement(movement_id: str, db: Session = Depends(get_db)):
    m = db.get(Movement, movement_id)
    if m is None:
        raise HTTPException(404, "El movimiento no existe.")
    if m.external_id:
        raise HTTPException(409, f"Este movimiento viene de {m.source}: corrígelo allá y se actualizará aquí.")
    db.delete(m)
    db.commit()
    return Response(status_code=204)


@router.get("/tasks", summary="Listar tareas")
def list_tasks(done: bool = False, db: Session = Depends(get_db)):
    q = select(Task).where(Task.done_at.is_not(None) if done else Task.done_at.is_(None))
    rows = list(db.scalars(q))
    rows.sort(key=lambda t: t.done_at, reverse=True) if done else rows.sort(key=lambda t: (t.due or date.max, t.task_id))
    names = project_names(db)
    return [task_out(t, names) for t in rows[:200]]


@router.post("/tasks", status_code=201, summary="Crear tarea")
def create_task(body: TaskIn, db: Session = Depends(get_db)):
    if body.project_id:
        _project(db, body.project_id)
    t = Task(title=body.title.strip(), project_id=body.project_id, due=body.due)
    db.add(t)
    db.commit()
    return task_out(t, project_names(db))


@router.patch("/tasks/{task_id}", summary="Completar o reabrir tarea")
def patch_task(task_id: str, body: TaskPatch, db: Session = Depends(get_db)):
    t = db.get(Task, task_id)
    if t is None:
        raise HTTPException(404, "La tarea no existe.")
    t.done_at = now_utc() if body.done else None
    db.commit()
    return task_out(t, project_names(db))


@router.delete("/tasks/{task_id}", status_code=204, summary="Eliminar tarea")
def delete_task(task_id: str, db: Session = Depends(get_db)):
    t = db.get(Task, task_id)
    if t is None:
        raise HTTPException(404, "La tarea no existe.")
    db.delete(t)
    db.commit()
    return Response(status_code=204)


# ---------- integraciones ----------
class IngestPayment(BaseModel):
    id: str = Field(max_length=80)
    amount: float = Field(gt=0)
    day: date
    concept: str = Field(max_length=160)


class IngestOrder(BaseModel):
    id: str = Field(max_length=80)
    service: str = Field(max_length=60)
    status: str = Field(max_length=30)
    price: float | None = None
    paid: float = 0
    created_on: date
    delivered_on: date | None = None


class IngestVisit(BaseModel):
    id: str = Field(max_length=40)
    path: str = Field(max_length=160)
    source: str = Field(max_length=80)
    at: float = Field(description="Segundos desde 1970")


class IngestIn(BaseModel):
    """Estado completo del negocio conectado. Lo que ya no venga se elimina, así nunca quedan copias viejas."""

    payments: list[IngestPayment] = Field(max_length=20_000)
    orders: list[IngestOrder] = Field(max_length=20_000)
    visits: list[IngestVisit] = Field(default_factory=list, max_length=100_000)


def require_ingest(authorization: str | None = Header(default=None)) -> None:
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not settings.ingest_token or not hmac.compare_digest(token.encode(), settings.ingest_token.encode()):
        raise HTTPException(401, "Token de integración inválido.")


@ingest_router.post("/{slug}", dependencies=[Depends(require_ingest)], summary="Sincronizar pagos, pedidos y visitas de un negocio")
def ingest(slug: str, body: IngestIn, db: Session = Depends(get_db)):
    p = db.scalar(select(Project).where(Project.slug == slug))
    if p is None:
        raise HTTPException(404, "No hay un negocio con ese slug.")
    db.execute(delete(Movement).where(Movement.source == slug))
    db.execute(delete(Order).where(Order.source == slug))
    db.add_all(Movement(project_id=p.project_id, kind="INGRESO", amount_cents=round(x.amount * 100), day=x.day, concept=x.concept,
                        source=slug, external_id=x.id) for x in body.payments)
    db.add_all(Order(project_id=p.project_id, source=slug, external_id=x.id, service=x.service, status=x.status,
                     price_cents=None if x.price is None else round(x.price * 100), paid_cents=round(x.paid * 100),
                     created_on=x.created_on, delivered_on=x.delivered_on) for x in body.orders)
    prefix = f"{slug}:"
    db.execute(delete(Visit).where(Visit.visit_id.startswith(prefix, autoescape=True)))
    db.add_all(Visit(visit_id=prefix + v.id, site=slug, path=v.path, source=v.source, at=datetime.fromtimestamp(v.at, timezone.utc)) for v in body.visits)
    state = db.get(SyncState, slug) or SyncState(source=slug, project_id=p.project_id)
    state.project_id, state.synced_at = p.project_id, now_utc()
    db.add(state)
    db.commit()
    return {"pagos": len(body.payments), "pedidos": len(body.orders), "visitas": len(body.visits)}
