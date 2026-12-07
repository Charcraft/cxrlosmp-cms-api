"""Herramientas del CMS. Es un solo registro: lo usan el agente de la consola y el servidor MCP.

Cada herramienta reutiliza las mismas reglas que la API (los routers), así que un agente no puede
hacer nada que la consola no permita. Alcances, de menor a mayor:
  lectura  consulta datos
  edicion  crea y cambia borradores, tareas, movimientos y proyectos
  total    publica, archiva o elimina
"""
import inspect
import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from pydantic import Field, ValidationError, create_model
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import Activity, Document, DocStatus, Movement, Project, Task, Template
from app.routers import business, documents, projects
from app.schemas import DocumentCreate, DocumentUpdate, ProjectIn, PublishIn
from app.services import insights, monitor, text
from app.services.dates import today

log = logging.getLogger("cms.tools")
SCOPES = ("lectura", "edicion", "total")


class ToolError(Exception):
    """Error que el agente puede leer y corregir."""


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    scope: str
    schema: dict[str, Any]
    model: type
    run: Callable[..., Any]


@dataclass(frozen=True)
class Ctx:
    db: Session
    actor: str   # quién aparece en la bitácora
    source: str  # origen que se guarda en los movimientos: 'agente' o 'mcp'
    scope: str


REGISTRY: dict[str, Tool] = {}


def _compact(node: Any) -> Any:
    """Quita del JSON Schema lo que solo gasta contexto del modelo (títulos y 'o nulo')."""
    if isinstance(node, list):
        return [_compact(x) for x in node]
    if not isinstance(node, dict):
        return node
    if "anyOf" in node:
        options = [o for o in node["anyOf"] if o.get("type") != "null"]
        if len(options) == 1:
            node = {**{k: v for k, v in node.items() if k != "anyOf"}, **options[0]}
    out = {}
    for k, v in node.items():
        if k == "properties":
            out[k] = {name: _compact(p) for name, p in v.items()}
        elif k != "title" and not (k == "default" and v is None):
            out[k] = _compact(v)
    return out


def tool(scope: str, title: str):
    def register(fn: Callable[..., Any]) -> Callable[..., Any]:
        params = list(inspect.signature(fn).parameters.values())[1:]
        model = create_model(fn.__name__, __config__={"extra": "forbid"}, **{
            p.name: (p.annotation, ... if p.default is inspect.Parameter.empty else p.default) for p in params})
        REGISTRY[fn.__name__] = Tool(fn.__name__, title, inspect.getdoc(fn) or "", scope, _compact(model.model_json_schema()), model, fn)
        return fn

    return register


def allowed(scope: str, needed: str) -> bool:
    return SCOPES.index(scope) >= SCOPES.index(needed)


def available(scope: str) -> list[Tool]:
    return [t for t in REGISTRY.values() if allowed(scope, t.scope)]


def call(name: str, args: dict[str, Any], *, actor: str, source: str, scope: str) -> Any:
    """Valida, ejecuta en su propia sesión y anota los cambios en la bitácora."""
    t = REGISTRY.get(name)
    if t is None:
        raise ToolError(f"No existe la herramienta «{name}».")
    if not allowed(scope, t.scope):
        raise ToolError(f"«{t.title}» necesita permiso «{t.scope}» y esta conexión tiene «{scope}».")
    try:
        values = t.model.model_validate(args)
    except ValidationError as exc:
        raise ToolError("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())) from exc
    with SessionLocal() as db:
        try:
            result = t.run(Ctx(db, actor, source, scope), **{k: getattr(values, k) for k in t.model.model_fields})
        except HTTPException as exc:
            raise ToolError(str(exc.detail)) from exc
        except ValidationError as exc:
            raise ToolError("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())) from exc
        except ToolError:
            raise
        except Exception as exc:
            log.exception("Falló la herramienta %s", name)
            raise ToolError("Ocurrió un error interno. No se puede confirmar la acción.") from exc
        if t.scope != "lectura":
            detail = result.get("hecho") if isinstance(result, dict) else None
            db.add(Activity(actor=actor[:80], tool=name, detail=(detail or json.dumps(args, ensure_ascii=False))[:300]))
            db.commit()
    return result


# ---------- utilidades ----------
def slugify(value: str) -> str:
    plain = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:100].strip("-")


def _doc(db: Session, ref: str) -> Document:
    doc = db.scalar(select(Document).where(or_(Document.slug == ref, Document.document_id == ref)))
    if doc is None:
        raise ToolError(f"No hay un documento «{ref}». Usa listar_documentos para ver los slugs.")
    return doc


def _project(db: Session, ref: str) -> Project:
    p = db.scalar(select(Project).where(or_(Project.slug == ref, Project.project_id == ref, func.lower(Project.name) == ref.lower())))
    if p is None:
        names = ", ".join(db.scalars(select(Project.slug).order_by(Project.sort_order)))
        raise ToolError(f"No hay un negocio o proyecto «{ref}». Existen: {names}.")
    return p


def _one(db: Session, model: type, column: Any, ref: str, what: str) -> Any:
    rows = list(db.scalars(select(model).where(column.startswith(ref, autoescape=True)).limit(2))) if len(ref) >= 8 else []
    if len(rows) != 1:
        raise ToolError(f"No encontré {what} con id «{ref}».")
    return rows[0]


def _pesos(cents: int | None) -> float | None:
    return None if cents is None else cents / 100


Slug = Annotated[str, Field(description="slug del documento")]
Negocio = Annotated[str | None, Field(description="slug del negocio o proyecto")]
Dias = Annotated[int, Field(ge=7, le=730, description="días hacia atrás")]


# ---------- lectura ----------
@tool("lectura", "Resumen general")
def resumen(ctx: Ctx) -> dict:
    """Estado general: pendientes, documentos, dinero y visitas de los últimos 30 días."""
    b, v = insights.business(ctx.db, 30), insights.traffic(ctx.db, 30)
    by_status = {s: n for s, n in ctx.db.execute(select(Document.status, func.count()).group_by(Document.status))}
    return {
        "hoy": today().isoformat(), "pendientes": [i["texto"] for i in insights.attention(ctx.db)], "documentos": by_status,
        "tareas_abiertas": ctx.db.scalar(select(func.count()).select_from(Task).where(Task.done_at.is_(None))),
        "ultimos_30_dias": {"ingresos": _pesos(b["ingresos"]), "gastos": _pesos(b["gastos"]), "pedidos": b["pedidos"], "visitas": v["visitas"]},
        "por_cobrar": _pesos(b["por_cobrar"]), "moneda": "MXN",
    }


@tool("lectura", "Listar documentos")
def listar_documentos(
    ctx: Ctx,
    estado: Literal["BORRADOR", "EN_REVISION", "PUBLICADO", "ARCHIVADO"] | None = None,
    buscar: Annotated[str | None, Field(description="texto del título")] = None,
) -> list[dict]:
    """Entradas del blog, landing y CV con su slug y estado."""
    q = select(Document).order_by(Document.updated_at.desc()).limit(50)
    if estado:
        q = q.where(Document.status == estado)
    if buscar:
        q = q.where(Document.title.icontains(buscar, autoescape=True))
    return [{"slug": d.slug, "titulo": d.title, "tipo": d.content_type, "estado": d.status, "actualizado": d.updated_at.date().isoformat()}
            for d in ctx.db.scalars(q)]


@tool("lectura", "Leer documento")
def leer_documento(ctx: Ctx, slug: Slug) -> dict:
    """Contenido completo en Markdown, metadatos y observaciones de la revisión."""
    d = _doc(ctx.db, slug)
    return {"slug": d.slug, "titulo": d.title, "tipo": d.content_type, "estado": d.status, "datos": d.metadata_values or {},
            "markdown": text.to_markdown(d.canvas_blocks), "observaciones": [f["issue"] for f in (d.latest_review or {}).get("findings", [])]}


@tool("lectura", "Listar negocios y proyectos")
def listar_proyectos(ctx: Ctx) -> list[dict]:
    """Negocios y proyectos registrados con su slug, estado y enlaces."""
    return [{"slug": p.slug, "nombre": p.name, "clase": p.kind, "estado": p.status, "resumen": p.summary, "url": p.url, "repositorio": p.repo_url,
             "destacado": p.featured_on_landing} for p in ctx.db.scalars(select(Project).order_by(Project.sort_order, Project.name))]


@tool("lectura", "Estadísticas de negocio")
def estadisticas_negocio(ctx: Ctx, dias: Dias = 30, negocio: Negocio = None) -> dict:
    """Ingresos, gastos, pedidos, servicios y dinero por cobrar. Cantidades en pesos mexicanos."""
    b = insights.business(ctx.db, dias, _project(ctx.db, negocio).project_id if negocio else None)
    money = ("ingresos", "gastos", "neto", "ingresos_periodo_anterior", "ticket_promedio", "por_cobrar")
    out = {k: (_pesos(v) if k in money else v) for k, v in b.items()}
    out["serie"] = [{**s, "ingresos": _pesos(s["ingresos"]), "gastos": _pesos(s["gastos"])} for s in b["serie"]]
    out["por_negocio"] = [{**s, "ingresos": _pesos(s["ingresos"]), "gastos": _pesos(s["gastos"])} for s in b["por_negocio"]]
    out["por_servicio"] = [{**s, "vendido": _pesos(s["vendido"])} for s in b["por_servicio"]]
    return out


@tool("lectura", "Visitas")
def visitas(ctx: Ctx, dias: Dias = 30, sitio: Annotated[str | None, Field(description="'blog' o slug del proyecto")] = None) -> dict:
    """Visitas reales por página y origen. Si primera_visita es nula, todavía no hay mediciones."""
    return insights.traffic(ctx.db, dias, sitio)


@tool("lectura", "Estado de los sitios")
def estado_sitios(ctx: Ctx, revisar_ahora: bool = False) -> dict:
    """Si los sitios responden, su disponibilidad en 30 días y los commits de 12 semanas por repositorio."""
    if revisar_ahora:
        monitor.check_sites()
    return {"sitios": [{k: v for k, v in s.items() if k != "serie_ms"} for s in insights.sites(ctx.db)],
            "repositorios": [{"nombre": r["nombre"], "commits_12_semanas": r["commits"]} for r in insights.repos(ctx.db)]}


@tool("lectura", "Revisar enlaces")
def revisar_enlaces(ctx: Ctx, slug: Slug) -> dict:
    """Abre los enlaces de un documento y dice cuáles no funcionan."""
    urls = text.links(_doc(ctx.db, slug).canvas_blocks)[:25]
    checked = [{"url": u, **monitor.probe(u)} for u in urls]
    return {"revisados": len(checked), "rotos": [{"url": c["url"], "motivo": c["error"]} for c in checked if not c["ok"]]}


@tool("lectura", "Listar movimientos")
def listar_movimientos(ctx: Ctx, negocio: Negocio = None, limite: Annotated[int, Field(ge=1, le=100)] = 20) -> list[dict]:
    """Ingresos y gastos más recientes."""
    return business.list_movements(_project(ctx.db, negocio).project_id if negocio else None, limite, ctx.db)


@tool("lectura", "Listar tareas")
def listar_tareas(ctx: Ctx, terminadas: bool = False) -> list[dict]:
    """Tareas abiertas (o terminadas) con su id y fecha límite."""
    return business.list_tasks(terminadas, ctx.db)


# ---------- edición ----------
@tool("edicion", "Crear entrada del blog")
def crear_entrada(
    ctx: Ctx,
    titulo: Annotated[str, Field(min_length=5, max_length=160)],
    resumen: Annotated[str, Field(min_length=10, max_length=300, description="una o dos frases para la lista")],
    etiqueta: Annotated[str, Field(min_length=2, max_length=40, description="tema, sin #")],
    markdown: Annotated[str, Field(min_length=20, description="contenido en Markdown")],
) -> dict:
    """Crea un BORRADOR del blog. No se publica. Usa solo hechos que haya dado el usuario."""
    t = ctx.db.scalar(select(Template).where(Template.target_type == "DEV_BLOG").order_by(Template.is_default.desc(), Template.created_at))
    if t is None:
        raise ToolError("No hay una plantilla para el blog.")
    base = slug = slugify(titulo) or "entrada"
    n = 2
    while ctx.db.scalar(select(Document.document_id).where(Document.slug == slug)):
        slug, n = f"{base}-{n}", n + 1
    documents.create_document(DocumentCreate(
        title=titulo, slug=slug, content_type="DEV_BLOG", template_id=t.template_id,
        metadata_values={"excerpt": resumen.strip(), "canonical_tag": etiqueta.strip().lstrip("#").lower()},
        canvas_blocks=text.to_blocks(markdown)), ctx.db, None, actor=f"agente: {ctx.actor}")
    return {"hecho": f"Borrador creado: {titulo}", "slug": slug, "estado": "BORRADOR"}


@tool("edicion", "Editar documento")
def editar_documento(
    ctx: Ctx, slug: Slug,
    titulo: str | None = None,
    datos: Annotated[dict[str, str | int | bool] | None, Field(description="metadatos a cambiar, p. ej. excerpt, canonical_tag, hero_title")] = None,
    markdown: Annotated[str | None, Field(description="contenido nuevo COMPLETO; reemplaza al anterior")] = None,
) -> dict:
    """Cambia un borrador. Lee antes el documento. Cambiar algo ya publicado exige permiso total."""
    d = _doc(ctx.db, slug)
    if d.status == DocStatus.PUBLICADO and ctx.scope != "total":
        raise ToolError("Ese documento está publicado: cambiarlo se vería en el sitio y esta conexión no tiene permiso «total».")
    if markdown is not None and any(b["block_type"] == "SECTION" for b in d.canvas_blocks):
        raise ToolError("Este documento usa secciones de landing: edita su contenido en la consola. Aquí puedes cambiar título y datos.")
    blocks = text.to_blocks(markdown) if markdown is not None else d.canvas_blocks
    documents.update_document(d.document_id, DocumentUpdate(
        title=titulo or d.title, slug=d.slug, metadata_values={**(d.metadata_values or {}), **(datos or {})}, canvas_blocks=blocks), ctx.db,
        actor=f"agente: {ctx.actor}")
    return {"hecho": f"Documento editado: {titulo or d.title}", "slug": d.slug, "estado": d.status}


@tool("edicion", "Enviar a revisión")
def revisar_documento(ctx: Ctx, slug: Slug) -> dict:
    """Pasa un borrador a revisión y devuelve las observaciones de forma (erratas, imágenes sin texto, etc.)."""
    d = _doc(ctx.db, slug)
    documents.submit_review(d.document_id, ctx.db, None)
    return {"hecho": f"En revisión: {d.title}", "observaciones": [f"Bloque {f['line']}: {f['issue']}" for f in d.latest_review["findings"]]}


@tool("edicion", "Guardar negocio o proyecto")
def guardar_proyecto(
    ctx: Ctx,
    nombre: Annotated[str | None, Field(description="obligatorio al crear")] = None,
    slug: Annotated[str | None, Field(description="slug existente para editar; vacío para crear")] = None,
    clase: Literal["NEGOCIO", "PROYECTO"] | None = None,
    estado: Literal["IDEA", "EN_DESARROLLO", "DESPLEGADO", "PAUSADO"] | None = None,
    descripcion: str | None = None,
    url: str | None = None,
    repositorio: str | None = None,
    tecnologias: list[str] | None = None,
    destacado: bool | None = None,
) -> dict:
    """Crea un negocio o proyecto, o cambia solo los campos indicados de uno existente."""
    p = _project(ctx.db, slug) if slug else None
    current = projects.project_out(p) if p else {"kind": "PROYECTO", "status": "IDEA", "slug": slugify(nombre or "")}
    changes = {"name": nombre, "kind": clase, "status": estado, "summary": descripcion, "url": url, "repo_url": repositorio,
               "stack": tecnologias, "featured_on_landing": destacado}
    if p is None and not (nombre and descripcion):
        raise ToolError("Para crear hacen falta nombre y descripcion.")
    merged = {k: v for k, v in current.items() if k in ProjectIn.model_fields} | {k: v for k, v in changes.items() if v is not None}
    body = ProjectIn.model_validate(merged)
    out = projects.update_project(p.project_id, body, ctx.db) if p else projects.create_project(body, ctx.db)
    return {"hecho": f"{'Actualizado' if p else 'Creado'}: {out['name']}", "slug": out["slug"]}


@tool("edicion", "Registrar ingreso o gasto")
def registrar_movimiento(
    ctx: Ctx, negocio: Annotated[str, Field(description="slug del negocio o proyecto")],
    tipo: Literal["INGRESO", "GASTO"], monto: Annotated[float, Field(gt=0, description="pesos mexicanos")],
    concepto: Annotated[str, Field(min_length=3, max_length=160)],
    fecha: Annotated[date | None, Field(description="AAAA-MM-DD; hoy si se omite")] = None,
) -> dict:
    """Anota dinero que de verdad entró o salió. El monto lo da el usuario, nunca lo estimes."""
    p = _project(ctx.db, negocio)
    m = business.add_movement(ctx.db, business.MovementIn(project_id=p.project_id, kind=tipo, amount=monto, day=fecha, concept=concepto), ctx.source)
    return {"hecho": f"{tipo.capitalize()} de ${monto:,.2f} en {p.name}: {concepto}", "id": m["movement_id"], "fecha": m["day"]}


@tool("edicion", "Crear tarea")
def crear_tarea(ctx: Ctx, titulo: Annotated[str, Field(min_length=3, max_length=200)],
                vence: Annotated[date | None, Field(description="AAAA-MM-DD")] = None, negocio: Negocio = None) -> dict:
    """Agrega un pendiente a la lista de tareas."""
    t = business.create_task(business.TaskIn(title=titulo, due=vence, project_id=_project(ctx.db, negocio).project_id if negocio else None), ctx.db)
    return {"hecho": f"Tarea creada: {titulo}", "id": t["task_id"], "vence": t["due"]}


@tool("edicion", "Completar tarea")
def completar_tarea(ctx: Ctx, id: Annotated[str, Field(description="id de listar_tareas")]) -> dict:
    """Marca una tarea como terminada."""
    t = _one(ctx.db, Task, Task.task_id, id, "una tarea")
    business.patch_task(t.task_id, business.TaskPatch(done=True), ctx.db)
    return {"hecho": f"Tarea terminada: {t.title}"}


# ---------- total ----------
@tool("total", "Publicar documento")
def publicar_documento(ctx: Ctx, slug: Slug, ignorar_observaciones: bool = False) -> dict:
    """Publica en el sitio. Hazlo solo si el usuario lo pidió."""
    d = _doc(ctx.db, slug)
    documents.publish(d.document_id, PublishIn(override_review_warnings=ignorar_observaciones), ctx.db, None, actor=f"agente: {ctx.actor}")
    return {"hecho": f"Publicado: {d.title}", "slug": d.slug}


@tool("total", "Archivar publicación")
def archivar_documento(ctx: Ctx, slug: Slug) -> dict:
    """Quita una publicación del sitio. No se puede volver a publicar."""
    d = _doc(ctx.db, slug)
    documents.archive(d.document_id, ctx.db, None)
    return {"hecho": f"Archivado: {d.title}"}


@tool("total", "Eliminar")
def eliminar(ctx: Ctx, que: Literal["borrador", "movimiento", "tarea", "proyecto"],
             id: Annotated[str, Field(description="slug del borrador o proyecto; id del movimiento o tarea")]) -> dict:
    """Elimina para siempre un borrador, movimiento, tarea o proyecto."""
    if que == "borrador":
        d = _doc(ctx.db, id)
        label = d.title
        documents.delete_document(d.document_id, ctx.db)
    elif que == "proyecto":
        p = _project(ctx.db, id)
        label = p.name
        projects.delete_project(p.project_id, ctx.db)
    elif que == "movimiento":
        m = _one(ctx.db, Movement, Movement.movement_id, id, "un movimiento")
        label = m.concept
        business.delete_movement(m.movement_id, ctx.db)
    else:
        t = _one(ctx.db, Task, Task.task_id, id, "una tarea")
        label = t.title
        business.delete_task(t.task_id, ctx.db)
    return {"hecho": f"Eliminado ({que}): {label}"}
