"""Entidades persistidas (Template, Document, Project) y soporte de idempotencia."""
from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text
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
