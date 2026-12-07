"""Contratos de entrada y salida (Pydantic v2). Los nombres siguen la especificación cms-core-api."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.models import BlockType, ContentType, DocStatus, ExpectedType, ProjectKind, ProjectStatus

SLUG_RE = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"


class ErrorOut(BaseModel):
    detail: str


# ---------- Auth ----------
class LoginIn(BaseModel):
    email: str
    password: str = Field(min_length=1)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: str = "admin"


# ---------- Templates ----------
class ContractField(BaseModel):
    field_key: str = Field(min_length=1, max_length=60, pattern=r"^[a-z][a-z0-9_]*$")
    expected_type: ExpectedType
    is_required: bool


class TemplateCreate(BaseModel):
    name: str = Field(min_length=3, max_length=80)
    target_type: ContentType
    is_default: bool = False
    allow_published_edit: bool
    metadata_contract: list[ContractField]
    layout_structure: dict[str, Any]


class TemplateUpdate(BaseModel):
    model_config = ConfigDict(extra="allow")  # para detectar intentos de cambiar atributos inmutables
    name: str = Field(min_length=3, max_length=80)
    is_default: bool
    metadata_contract: list[ContractField]
    layout_structure: dict[str, Any]


class TemplateOut(BaseModel):
    template_id: str
    name: str
    target_type: ContentType
    is_default: bool
    allow_published_edit: bool
    metadata_contract: list[ContractField]
    layout_structure: dict[str, Any]
    created_at: str


class TemplatePage(BaseModel):
    items: list[TemplateOut]
    next_cursor: str | None = None


class TemplateDeleteIn(BaseModel):
    fallback_template_id: str | None = None


class TemplateDeleteOut(BaseModel):
    deleted_template_id: str
    reassigned_drafts_count: int
    active_fallback_template_id: str


# ---------- Documents ----------
class CanvasBlockIn(BaseModel):
    block_id: str | None = None  # lo genera el sistema si no viene
    block_type: BlockType
    order_index: int = Field(ge=1)
    content_payload: dict[str, Any]
    style_config: dict[str, Any] | None = None


class CanvasBlockOut(CanvasBlockIn):
    block_id: str


class DocumentCreate(BaseModel):
    title: str = Field(min_length=5, max_length=160)
    slug: str = Field(min_length=3, max_length=120, pattern=SLUG_RE)
    content_type: ContentType
    template_id: str
    metadata_values: dict[str, Any] | None = None
    canvas_blocks: list[CanvasBlockIn] = Field(min_length=1)


class DocumentUpdate(BaseModel):
    title: str = Field(min_length=5, max_length=160)
    slug: str = Field(min_length=3, max_length=120, pattern=SLUG_RE)
    template_id: str | None = None
    metadata_values: dict[str, Any] | None = None
    canvas_blocks: list[CanvasBlockIn] = Field(min_length=1)


class DocumentCreated(BaseModel):
    document_id: str
    status: DocStatus
    slug: str
    template_id: str
    updated_at: str


class ReviewFinding(BaseModel):
    block_id: str | None = None
    line: int | None = None
    severity: str = "AVISO"
    issue: str


class LatestReview(BaseModel):
    report_id: str
    findings: list[ReviewFinding]
    audited_at: str


class DocumentOut(BaseModel):
    document_id: str
    title: str
    slug: str
    content_type: ContentType
    status: DocStatus
    template_id: str
    frozen_template: dict[str, Any] | None = None
    metadata_values: dict[str, Any] | None = None
    canvas_blocks: list[CanvasBlockOut]
    latest_review: LatestReview | None = None
    updated_at: str
    published_at: str | None = None
    scheduled_at: str | None = None


class DocumentSummary(BaseModel):
    document_id: str
    title: str
    slug: str
    content_type: ContentType
    status: DocStatus
    updated_at: str
    published_at: str | None = None
    scheduled_at: str | None = None
    tag: str | None = None


class DocumentPage(BaseModel):
    items: list[DocumentSummary]
    next_cursor: str | None = None


class DocumentUpdated(BaseModel):
    document_id: str
    status: DocStatus
    updated_at: str
    recompilation_triggered: bool


class ReviewSubmitted(BaseModel):
    document_id: str
    status: DocStatus
    latest_review: LatestReview | None = None


class ReviewReportIn(BaseModel):
    report_id: str
    findings: list[ReviewFinding]
    audited_at: str


class ReviewReportOut(BaseModel):
    document_id: str
    status: DocStatus
    report_id: str
    updated_at: str


class PublishIn(BaseModel):
    override_review_warnings: bool = False


class ScheduleIn(BaseModel):
    publish_at: datetime = Field(description="Fecha y hora (con zona) en que se publicará sola.")
    override_review_warnings: bool = False


class VersionSummary(BaseModel):
    number: int
    reason: str
    actor: str
    title: str
    status: DocStatus
    blocks: int
    created_at: str


class VersionOut(VersionSummary):
    slug: str
    metadata_values: dict[str, Any]
    canvas_blocks: list[dict[str, Any]]


class MediaOut(BaseModel):
    media_id: str
    url: str
    original_name: str
    mime: str
    size: int
    width: int | None
    height: int | None
    alt: str
    created_at: str
    used_in: list[str] = []


class MediaPatch(BaseModel):
    alt: str = Field(max_length=200)


class PublishOut(BaseModel):
    document_id: str
    status: DocStatus
    frozen_template: dict[str, Any]
    published_at: str


class ArchiveOut(BaseModel):
    document_id: str
    status: DocStatus
    updated_at: str


class MetricsOut(BaseModel):
    document_id: str
    views_total: int
    unique_visitors: int
    median_dwell_time_sec: int | None
    first_view_at: str | None
    top_sources: list[dict[str, Any]]


# ---------- Projects (negocios y proyectos) ----------
class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    slug: str = Field(min_length=2, max_length=120, pattern=SLUG_RE)
    kind: ProjectKind
    status: ProjectStatus
    summary: str = Field(min_length=10, max_length=600)
    url: HttpUrl | None = None
    repo_url: HttpUrl | None = None
    stack: list[str] = Field(default_factory=list, max_length=12)
    featured_on_landing: bool = False
    sort_order: int = 0

    @field_validator("stack")
    @classmethod
    def _clean_stack(cls, value: list[str]) -> list[str]:
        return [s.strip() for s in value if s.strip()]


class ProjectOut(BaseModel):
    project_id: str
    name: str
    slug: str
    kind: ProjectKind
    status: ProjectStatus
    summary: str
    url: str | None
    repo_url: str | None
    stack: list[str]
    featured_on_landing: bool
    sort_order: int
    updated_at: str


# ---------- Panel ----------
class DashboardOut(BaseModel):
    documents_by_status: dict[str, int]
    documents_by_type: dict[str, int]
    projects_by_status: dict[str, int]
    featured_projects: int
    recent: list[DocumentSummary]
    attention: list[dict[str, str]]
