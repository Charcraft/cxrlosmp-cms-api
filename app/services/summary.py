"""Resumen en palabras para el panel: frases cortas con números reales y a dónde ir para actuar.
Misma regla que las gráficas: si no hay dato, se dice que no hay; nunca se estima."""
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import median
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ids import aware, iso, now_utc
from app.models import Document, DocStatus, Visit
from app.services import insights
from app.services.dates import TZ, day_start, today

_DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _when(dt) -> str:
    local = aware(dt).astimezone(TZ)
    return f"el {_DAYS[local.weekday()]} {local.day} de {_MONTHS[local.month - 1]} a las {local:%H:%M}"


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _period(days: int) -> str:
    return {1: "hoy", 7: "los últimos 7 días", 30: "los últimos 30 días", 90: "los últimos 90 días", 365: "el último año"}.get(days, f"los últimos {days} días")


def _minutes(sec: int | None) -> str:
    if not sec:
        return ""
    return f"{sec} s" if sec < 60 else f"{round(sec / 60, 1):g} min".replace(".", ",")


def build(db: Session, days: int) -> dict[str, Any]:
    start = day_start(today() - timedelta(days=days - 1))
    prev_start = start - timedelta(days=days)
    rows = list(db.scalars(select(Visit).where(Visit.at >= start)))
    prev = db.scalar(select(func.count()).select_from(Visit).where(Visit.at >= prev_start, Visit.at < start)) or 0
    first = db.scalar(select(func.min(Visit.at)))
    can_compare = first is not None and aware(first) <= prev_start
    frases: list[dict[str, str]] = []

    # 1) Visitas totales y comparación honesta con el periodo anterior
    total = len(rows)
    change = None
    if total == 0:
        frases.append({"tono": "neutral", "texto": f"Sin visitas medidas en {_period(days)}.", "ruta": "/estadisticas/visitas"})
    else:
        text = f"Tus sitios recibieron {_plural(total, 'visita', 'visitas')} en {_period(days)}"
        tone = "neutral"
        if can_compare and prev:
            change = round(100 * (total - prev) / prev)
            diff = total - prev
            if diff > 0:
                text += f": {diff} más que el periodo anterior (+{change} %)"
                tone = "bien"
            elif diff < 0:
                text += f": {-diff} menos que el periodo anterior ({change} %)"
                tone = "atencion"
            else:
                text += ", igual que el periodo anterior"
        elif not can_compare:
            text += " (aún no hay un periodo anterior completo para comparar)"
        frases.append({"tono": tone, "texto": text + ".", "ruta": "/estadisticas/visitas"})

    # 2) Entradas más leídas del blog, con tiempo de lectura
    titles = {d.slug: d.title for d in db.scalars(select(Document))}
    per_post: dict[str, list[Visit]] = defaultdict(list)
    for v in rows:
        if v.site == "blog" and v.path != "inicio":
            per_post[v.path].append(v)
    blog_total = sum(1 for v in rows if v.site == "blog")
    top = []
    for slug, vs in sorted(per_post.items(), key=lambda kv: -len(kv[1]))[:5]:
        secs = [v.seconds for v in vs if v.seconds]
        top.append({"slug": slug, "titulo": titles.get(slug, slug), "visitas": len(vs),
                    "segundos_mediana": round(median(secs)) if secs else None,
                    "porcentaje": round(100 * len(vs) / blog_total) if blog_total else 0})
    if top:
        t = top[0]
        text = f"La entrada más leída fue «{t['titulo']}» con {_plural(t['visitas'], 'visita', 'visitas')}"
        if t["segundos_mediana"]:
            text += f"; la gente se queda unos {_minutes(t['segundos_mediana'])} leyéndola"
        frases.append({"tono": "bien", "texto": text + ".", "ruta": "/estadisticas/visitas?sitio=blog"})

    # 3) De dónde llegan
    sources = Counter(v.source for v in rows)
    if total and sources:
        src, n = sources.most_common(1)[0]
        label = "entran directo (enlace guardado o escrito a mano)" if src == "directo" else f"llegan desde {src}"
        frases.append({"tono": "neutral", "texto": f"El {round(100 * n / total)} % de las visitas {label}.", "ruta": "/estadisticas/visitas"})

    # 4) Contenido: publicado, pendientes y lo programado
    docs = list(db.scalars(select(Document)))
    by = Counter(d.status for d in docs)
    pub, drafts, review = by.get(DocStatus.PUBLICADO, 0), by.get(DocStatus.BORRADOR, 0), by.get(DocStatus.EN_REVISION, 0)
    text = f"Tienes {_plural(pub, 'documento publicado', 'documentos publicados')}"
    pend = []
    if drafts:
        pend.append(_plural(drafts, "borrador", "borradores"))
    if review:
        pend.append(f"{review} en revisión")
    text += (", " + " y ".join(pend)) if pend else " y ningún pendiente"
    frases.append({"tono": "atencion" if review else "neutral", "texto": text + ".", "ruta": "/documentos"})
    upcoming = sorted((d for d in docs if d.scheduled_at), key=lambda d: aware(d.scheduled_at))
    if upcoming:
        d = upcoming[0]
        more = f" (y {_plural(len(upcoming) - 1, 'más', 'más')} después)" if len(upcoming) > 1 else ""
        frases.append({"tono": "bien", "texto": f"«{d.title}» se publicará sola {_when(d.scheduled_at)}{more}.",
                       "ruta": f"/documentos/{d.document_id}/editar"})
    last_pub = max((aware(d.published_at) for d in docs if d.published_at and d.content_type == "DEV_BLOG"), default=None)
    if last_pub:
        idle = (now_utc() - last_pub).days
        if idle >= 14:
            frases.append({"tono": "atencion", "texto": f"Llevas {idle} días sin publicar en el blog.", "ruta": "/documentos/nuevo"})

    # 5) Sitios en línea
    sites = insights.sites(db)
    checked = [s for s in sites if s["en_linea"] is not None]
    down = [s for s in checked if s["en_linea"] is False]
    if down:
        frases.append({"tono": "mal", "texto": f"{', '.join(s['nombre'] for s in down)} no responde{'n' if len(down) > 1 else ''} ahora mismo.",
                       "ruta": "/estadisticas/sitios"})
    elif checked:
        avail = [s["disponibilidad"] for s in checked if s["disponibilidad"] is not None]
        extra = f" (disponibilidad promedio {round(sum(avail) / len(avail), 1):g} % en 30 días)".replace(".", ",") if avail else ""
        frases.append({"tono": "bien", "texto": f"{'Tu sitio está' if len(checked) == 1 else f'Tus {len(checked)} sitios están'} en línea{extra}.",
                       "ruta": "/estadisticas/sitios"})

    # 6) Dinero del mes (solo si hay registros)
    b = insights.business(db, 30)
    if b["primer_registro"]:
        text = f"En los últimos 30 días entraron ${b['ingresos'] / 100:,.0f}"
        if b["hay_gastos"]:
            text += f" y salieron ${b['gastos'] / 100:,.0f} (neto ${b['neto'] / 100:,.0f})"
        tone = "neutral"
        prev_income = b["ingresos_periodo_anterior"]
        if prev_income:
            pct = round(100 * (b["ingresos"] - prev_income) / prev_income)
            text += f"; {'+' if pct >= 0 else ''}{pct} % contra los 30 días anteriores"
            tone = "bien" if pct >= 0 else "atencion"
        frases.append({"tono": tone, "texto": text + ".", "ruta": "/estadisticas"})

    return {
        "dias": days, "generado": iso(now_utc()),
        "visitas": {"actual": total, "anterior": prev if can_compare else None, "cambio_pct": change},
        "frases": frases, "top_entradas": top,
    }
