"""Entidades persistidas (Template, Document, Project) y soporte de idempotencia."""
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.ids import now_utc, uuid7


class ContentType(StrEnum):
    DEV_BLOG = "DEV_BLOG"          # bitácora técnica (blog personal)
    LANDING_PAGE = "LANDING_PAGE"  # página de aterrizaje
    LANDING_CV = "LANDING_CV"      # perfil profesional / currículum digital


class DocStatus(StrEnum):
    BORRADOR = "BORRADOR"
    EN_REVISION = "EN_REVISION"
    PUBLICADO = "PUBLICADO"
    ARCHIVADO = "ARCHIVADO"


class BlockType(StrEnum):
    HEADING = "HEADING"
    PARAGRAPH = "PARAGRAPH"
    CODE = "CODE"
    IMAGE = "IMAGE"
    QUOTE = "QUOTE"
    LIST = "LIST"
    SECTION = "SECTION"  # sección visual (título + texto + botón)


class ExpectedType(StrEnum):
    STRING = "STRING"
    INT = "INT"
    BOOLEAN = "BOOLEAN"
    URL = "URL"


class ProjectKind(StrEnum):
    NEGOCIO = "NEGOCIO"
    PROYECTO = "PROYECTO"


class ProjectStatus(StrEnum):
    IDEA = "IDEA"
    EN_DESARROLLO = "EN_DESARROLLO"
    DESPLEGADO = "DESPLEGADO"
    PAUSADO = "PAUSADO"


class Template(Base):
    __tablename__ = "templates"

    template_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    target_type: Mapped[str] = mapped_column(String(20))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_published_edit: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_contract: Mapped[list] = mapped_column(JSON)
    layout_structure: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Document(Base):
    __tablename__ = "documents"

    document_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    title: Mapped[str] = mapped_column(String(160))
    content_type: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=DocStatus.BORRADOR)
    template_id: Mapped[str] = mapped_column(String(36))
    frozen_template: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    metadata_values: Mapped[dict] = mapped_column(JSON, default=dict)
    canvas_blocks: Mapped[list] = mapped_column(JSON)
    latest_review: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Publicación programada: el planificador la publica sola cuando llega la hora.
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scheduled_override: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class DocumentVersion(Base):
    """Copia de un documento antes de cada cambio. Permite ver el historial y restaurar."""

    __tablename__ = "document_versions"

    version_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    document_id: Mapped[str] = mapped_column(String(36), index=True)
    number: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(40))  # edición | publicación | restauración
    actor: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20))
    metadata_values: Mapped[dict] = mapped_column(JSON, default=dict)
    canvas_blocks: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Media(Base):
    """Imagen subida a la biblioteca. El archivo vive en MEDIA_DIR y nginx lo sirve en /cms/media/."""

    __tablename__ = "media"

    media_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    filename: Mapped[str] = mapped_column(String(80), unique=True)
    original_name: Mapped[str] = mapped_column(String(160))
    mime: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column(Integer)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    alt: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Project(Base):
    """Negocio o proyecto propio que se administra y se muestra en la landing."""

    __tablename__ = "projects"

    project_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(80))
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    repo_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    stack: Mapped[list] = mapped_column(JSON, default=list)
    featured_on_landing: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class IdempotencyRecord(Base):
    """Respuesta guardada por Idempotency-Key para repetir la misma salida ante reintentos."""

    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)  # f"{scope}:{header}"
    status_code: Mapped[int] = mapped_column(Integer)
    body: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


# ---------- Negocio: todo lo que se grafica sale de estas tablas, nunca de un simulador ----------
class Movement(Base):
    """Ingreso o gasto. `source` dice de dónde salió: 'manual', 'agente', 'mcp' o una integración."""

    __tablename__ = "movements"
    __table_args__ = (UniqueConstraint("source", "external_id"),)

    movement_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # INGRESO | GASTO
    amount_cents: Mapped[int] = mapped_column(Integer)
    day: Mapped[date] = mapped_column(Date, index=True)
    concept: Mapped[str] = mapped_column(String(160))
    source: Mapped[str] = mapped_column(String(40), default="manual")
    external_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Order(Base):
    """Pedido de un negocio conectado. No guarda nombre, teléfono ni mensajes del cliente."""

    __tablename__ = "orders"
    __table_args__ = (UniqueConstraint("source", "external_id"),)

    order_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    source: Mapped[str] = mapped_column(String(40))
    external_id: Mapped[str] = mapped_column(String(80))
    service: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(30))
    price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paid_cents: Mapped[int] = mapped_column(Integer, default=0)
    created_on: Mapped[date] = mapped_column(Date, index=True)
    delivered_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class SyncState(Base):
    """Última vez que una integración entregó datos."""

    __tablename__ = "sync_states"

    source: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(36))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Visit(Base):
    """Visita medida sin cookies. `visitor` es un hash que cambia cada día; no se guarda la IP."""

    __tablename__ = "visits"

    visit_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    site: Mapped[str] = mapped_column(String(120), index=True)  # 'blog' o el slug de un proyecto
    path: Mapped[str] = mapped_column(String(160))
    source: Mapped[str] = mapped_column(String(80), default="directo")
    visitor: Mapped[str | None] = mapped_column(String(32), nullable=True)
    seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, default=now_utc)


class SiteCheck(Base):
    """Comprobación real de que el sitio de un proyecto responde."""

    __tablename__ = "site_checks"

    check_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    ok: Mapped[bool] = mapped_column(Boolean)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(String(160), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, default=now_utc)


class RepoActivity(Base):
    """Commits por semana según la API pública de GitHub (52 semanas, la última es la actual)."""

    __tablename__ = "repo_activity"

    project_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    weeks: Mapped[list] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Task(Base):
    __tablename__ = "tasks"

    task_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    title: Mapped[str] = mapped_column(String(200))
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    due: Mapped[date | None] = mapped_column(Date, nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


# ---------- Agente y MCP ----------
class ApiToken(Base):
    """Llave para conectar un cliente MCP. Solo se guarda su huella SHA-256."""

    __tablename__ = "api_tokens"

    token_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(60))
    scope: Mapped[str] = mapped_column(String(10))  # lectura | edicion | total
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Activity(Base):
    """Bitácora de lo que cambió el agente o un cliente MCP."""

    __tablename__ = "activity"

    activity_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    actor: Mapped[str] = mapped_column(String(80))
    tool: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str] = mapped_column(String(300))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, default=now_utc)
