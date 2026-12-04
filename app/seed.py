"""Datos iniciales: plantillas, la landing, entradas del blog y mis negocios/proyectos reales."""
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ids import now_utc, uuid7
from app.models import Document, DocStatus, Project, Template
from app.services.documents import freeze


def _b(kind: str, **payload) -> dict:
    return {"block_type": kind, "content_payload": payload}


def _blocks(*items: dict) -> list[dict]:
    return [{"block_id": uuid7(), "order_index": i, "style_config": None, **b} for i, b in enumerate(items, start=1)]


def seed_if_empty(db: Session) -> None:
    if db.scalar(select(func.count()).select_from(Template)):
        return
    blog_t = Template(
        name="Bitácora técnica", target_type="DEV_BLOG", is_default=True, allow_published_edit=False,
        metadata_contract=[
            {"field_key": "excerpt", "expected_type": "STRING", "is_required": True},
            {"field_key": "reading_time", "expected_type": "INT", "is_required": True},
            {"field_key": "canonical_tag", "expected_type": "STRING", "is_required": True},
        ],
        layout_structure={"regions": ["header", "main_canvas", "footer"], "skin": "sns-chat"},
    )
    landing_t = Template(
        name="Landing profesional", target_type="LANDING_PAGE", is_default=False, allow_published_edit=True,
        metadata_contract=[
            {"field_key": "hero_kicker", "expected_type": "STRING", "is_required": True},
            {"field_key": "hero_title", "expected_type": "STRING", "is_required": True},
            {"field_key": "hero_subtitle", "expected_type": "STRING", "is_required": True},
            {"field_key": "cta_url", "expected_type": "URL", "is_required": True},
            {"field_key": "seo_description", "expected_type": "STRING", "is_required": True},
        ],
        layout_structure={"regions": ["hero", "sections", "projects", "contact"], "skin": "tokyo-night"},
    )
    cv_t = Template(
        name="Currículum digital", target_type="LANDING_CV", is_default=False, allow_published_edit=True,
        metadata_contract=[
            {"field_key": "role", "expected_type": "STRING", "is_required": True},
            {"field_key": "cv_pdf_url", "expected_type": "URL", "is_required": False},
        ],
        layout_structure={"regions": ["header", "main_canvas"], "skin": "tokyo-night"},
    )
    db.add_all([blog_t, landing_t, cv_t])
    db.flush()

    now = now_utc()
    landing = Document(
        slug="landing-cxrlosmp", title="Landing CXRLOSMP", content_type="LANDING_PAGE", template_id=landing_t.template_id,
        metadata_values={
            "hero_kicker": "Hola, soy Carlos · Estudio Ingeniería en Software en Chiapas",
            "hero_title": "Construyo webs rápidas que convierten",
            "hero_subtitle": "Hago landings que cargan en segundos y apps en Python que ahorran horas de trabajo manual.",
            "cta_url": "https://cxrlosmp-landing.vercel.app/#contacto",
            "seo_description": "Portafolio de Carlos Martínez: landings rápidas, apps en Python y proyectos con IA.",
        },
        canvas_blocks=_blocks(
            _b("SECTION", title="Sobre mí", body="Estudiante de Ingeniería en Software en Chiapas. Hago landings con HTML, CSS y JavaScript, y herramientas en Python.", cta_label="Ver proyectos", cta_url="#proyectos"),
            _b("SECTION", title="Qué ofrezco", body="Sitios que cargan rápido, apps móviles offline y automatizaciones que ahorran horas.", cta_label="Contáctame", cta_url="#contacto"),
            _b("LIST", title="Stack", items=["HTML, CSS y JavaScript", "Python y FastAPI", "Kotlin y Jetpack Compose", "React con TypeScript"]),
        ),
    )
    posts = [
        ("Por qué mi CMS no sirve contenido al público", "cms-sin-publico", "arquitectura", 4, DocStatus.PUBLICADO, 6, _blocks(
            _b("HEADING", text="El CMS administra, no publica", level=2),
            _b("PARAGRAPH", text="Mi CMS solo guarda, revisa y aprueba contenido. Cuando publico, avisa a un pipeline que compila el blog y la landing como sitios estáticos."),
            _b("PARAGRAPH", text="Así el sitio público no depende de que la API esté despierta, y la base de datos nunca queda expuesta."),
            _b("CODE", language="http", code="POST /api/v1/documents/{id}/publish\n→ congela la plantilla\n→ avisa al pipeline estático"),
            _b("QUOTE", text="Si la API se cae, el blog sigue en pie."),
        )),
        ("FileShifter: de un solo archivo a MVVM limpio", "fileshifter-mvvm", "android", 5, DocStatus.PUBLICADO, 2, _blocks(
            _b("HEADING", text="Lo que pidió la revisión", level=2),
            _b("PARAGRAPH", text="Modelos y UiStates separados, cada uno en su archivo, siguiendo MVVM."),
            _b("LIST", items=["22 modelos en domain/model", "12 UiState junto a su pantalla", "Repositorios con contrato e implementación"]),
            _b("PARAGRAPH", text="El resultado: pantallas que solo dibujan, ViewModels que solo deciden y datos que no se mezclan con la vista."),
        )),
        ("Notas sobre Idempotency-Key", "notas-idempotency-key", "api", 3, DocStatus.BORRADOR, 0, _blocks(
            _b("HEADING", text="Reintentar sin duplicar", level=2),
            _b("PARAGRAPH", text="Si la red falla después de publicar, el cliente reintenta con la misma llave y recibe la misma respuesta."),
        )),
    ]
    docs = [landing]
    for title, slug, tag, minutes, status, days_ago, blocks in posts:
        docs.append(Document(
            slug=slug, title=title, content_type="DEV_BLOG", template_id=blog_t.template_id, status=status,
            metadata_values={"excerpt": blocks[1]["content_payload"].get("text", title)[:140], "reading_time": minutes, "canonical_tag": tag},
            canvas_blocks=blocks,
            updated_at=now - timedelta(days=days_ago),
            published_at=(now - timedelta(days=days_ago)) if status == DocStatus.PUBLICADO else None,
        ))
    for doc in docs:
        db.add(doc)
    db.flush()
    landing.status = DocStatus.PUBLICADO
    landing.published_at = now - timedelta(days=10)
    landing.frozen_template = freeze(landing_t)
    for doc in docs[1:]:
        if doc.status == DocStatus.PUBLICADO:
            doc.frozen_template = freeze(blog_t)

    projects = [
        ("Relevo", "relevo", "NEGOCIO", "EN_DESARROLLO", "Plataforma de operaciones con panel, analítica sin cookies y CMS en Markdown.", None, "https://github.com/Charcraft/relevo", ["Node.js", "SQLite"], False),
        ("FileShifter", "fileshifter", "PROYECTO", "DESPLEGADO", "App Android para convertir, editar y escanear documentos. 100% offline y sin anuncios.", None, "https://github.com/Charcraft/FileShifter", ["Kotlin", "Jetpack Compose", "Room"], True),
        ("CXRLOSMP Landing", "cxrlosmp-landing", "PROYECTO", "DESPLEGADO", "Mi portafolio con escena de Tokio en Three.js, sonido y animaciones estilo Persona.", "https://cxrlosmp-landing.vercel.app", "https://github.com/Charcraft/CXRLOSMP-LANDING", ["Astro", "GSAP", "Three.js"], True),
        ("V.I.T.A.L.I.S.", "vitalis", "PROYECTO", "DESPLEGADO", "Monitoreo de salud de astronautas offline, con triaje determinista. NASA Space Apps 2026.", None, "https://github.com/Charcraft/vitalis-astronaut-health", ["Python", "Three.js"], True),
        ("BotPublicador IA", "bot-publicador", "PROYECTO", "DESPLEGADO", "App en Streamlit con 6 bots sociales y publicación real en página de Facebook.", None, None, ["Python", "Streamlit", "Ollama"], True),
        ("App Distribuciones de Probabilidad", "prob-app", "PROYECTO", "DESPLEGADO", "Calcula distribuciones de probabilidad y pruebas de hipótesis sin tablas manuales.", None, "https://github.com/Charcraft/DPPHapp", ["Python"], False),
        ("decoOne", "decoone", "PROYECTO", "DESPLEGADO", "Proyecto integrador con interfaz web para un catálogo decorativo.", "https://deco-one-two.vercel.app", "https://github.com/Charcraft/decoOne", ["JavaScript", "HTML5", "CSS3"], False),
        ("CXRLOSMP CMS", "cxrlosmp-cms", "PROYECTO", "EN_DESARROLLO", "Este CMS: administra mi landing, mi blog y mis negocios y proyectos.", None, None, ["FastAPI", "React", "TypeScript"], False),
    ]
    for i, (name, slug, kind, status, summary, url, repo, stack, featured) in enumerate(projects):
        db.add(Project(name=name, slug=slug, kind=kind, status=status, summary=summary, url=url, repo_url=repo,
                       stack=stack, featured_on_landing=featured, sort_order=i))
    db.commit()
