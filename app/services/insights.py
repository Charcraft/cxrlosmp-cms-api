"""Cálculos para las gráficas. Regla: si no hay dato se devuelve None o una lista vacía, nunca un estimado."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ids import iso, now_utc
from app.models import Document, DocStatus, Movement, Order, Project, RepoActivity, SiteCheck, SyncState, Task, Visit
from app.services.dates import bucket_of, buckets, day_start, local_day, today

# Un pedido entregado o en proceso que no se ha pagado completo es dinero por cobrar.
_OWED = {"entregado", "en_proceso"}


def _sum(rows: list[Movement], kind: str) -> int:
    return sum(m.amount_cents for m in rows if m.kind == kind)


def business(db: Session, days: int, project_id: str | None = None) -> dict[str, Any]:
    end, start = today(), today() - timedelta(days=days - 1)
    mq, oq = select(Movement), select(Order)
    if project_id:
        mq, oq = mq.where(Movement.project_id == project_id), oq.where(Order.project_id == project_id)
    all_movements, all_orders = list(db.scalars(mq)), list(db.scalars(oq))
    rows = [m for m in all_movements if start <= m.day <= end]
    orders = [o for o in all_orders if start <= o.created_on <= end and o.status != "cancelado"]
    income, expense = _sum(rows, "INGRESO"), _sum(rows, "GASTO")

    # Solo se compara con el periodo anterior si ya había registros antes de que empezara.
    first = min((m.day for m in all_movements), default=None)
    prev_start = start - timedelta(days=days)
    previous = None
    if first and first <= prev_start:
        previous = _sum([m for m in all_movements if prev_start <= m.day < start], "INGRESO")

    unit, marks = buckets(max(start, first) if first and first <= end else start, end)
    series: dict[date, list[int]] = {d: [0, 0] for d in marks}
    for m in rows:
        slot = series.get(bucket_of(m.day, unit))
        if slot is not None:
            slot[0 if m.kind == "INGRESO" else 1] += m.amount_cents

    names = {p.project_id: p.name for p in db.scalars(select(Project))}
    by_project: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for m in rows:
        by_project[m.project_id][0 if m.kind == "INGRESO" else 1] += m.amount_cents
    services: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for o in orders:
        services[o.service][0] += 1
        services[o.service][1] += o.price_cents or 0
    priced = [o.price_cents for o in orders if o.price_cents]
    delivery = [(o.delivered_on - o.created_on).days for o in orders if o.delivered_on]
    owed = [o for o in all_orders if o.status in _OWED and (o.price_cents or 0) > o.paid_cents]
    return {
        "desde": start.isoformat(), "hasta": end.isoformat(), "primer_registro": first.isoformat() if first else None,
        "ingresos": income, "gastos": expense, "neto": income - expense, "ingresos_periodo_anterior": previous,
        "hay_gastos": any(m.kind == "GASTO" for m in all_movements),
        "pedidos": len(orders), "ticket_promedio": round(sum(priced) / len(priced)) if priced else None,
        "dias_entrega_mediana": median(delivery) if delivery else None,
        "por_cobrar": sum((o.price_cents or 0) - o.paid_cents for o in owed), "pedidos_por_cobrar": len(owed),
        "unidad": unit,
        "serie": [{"inicio": d.isoformat(), "ingresos": v[0], "gastos": v[1]} for d, v in series.items()],
        "por_negocio": sorted(
            ({"project_id": k, "nombre": names.get(k, "Eliminado"), "ingresos": v[0], "gastos": v[1]} for k, v in by_project.items()),
            key=lambda x: -x["ingresos"]),
        "por_servicio": sorted(({"servicio": k, "pedidos": v[0], "vendido": v[1]} for k, v in services.items()), key=lambda x: -x["vendido"]),
        "integraciones": [{"fuente": s.source, "negocio": names.get(s.project_id), "actualizado": iso(s.synced_at)} for s in db.scalars(select(SyncState))],
    }


def traffic(db: Session, days: int, site: str | None = None) -> dict[str, Any]:
    end, start = today(), today() - timedelta(days=days - 1)
    q = select(Visit).where(Visit.at >= day_start(start))
    fq = select(func.min(Visit.at))
    if site:
        q, fq = q.where(Visit.site == site), fq.where(Visit.site == site)
    rows, first_at = list(db.scalars(q)), db.scalar(fq)
    first = local_day(first_at) if first_at else None
    unit, marks = buckets(max(start, first) if first else start, end)
    series = {d: 0 for d in marks}
    for v in rows:
        key = bucket_of(local_day(v.at), unit)
        if key in series:
            series[key] += 1
    known = {v.visitor for v in rows if v.visitor}
    read = [v.seconds for v in rows if v.seconds]
    return {
        "desde": start.isoformat(), "hasta": end.isoformat(), "primera_visita": first.isoformat() if first else None,
        "visitas": len(rows),
        # Las visitas importadas de otra medición no traen visitante: no se cuentan como personas.
        "visitantes_dia": len(known) if rows and all(v.visitor for v in rows) else None,
        "segundos_lectura_mediana": round(median(read)) if read else None,
        "unidad": unit, "serie": [{"inicio": d.isoformat(), "visitas": n} for d, n in series.items()],
        "paginas": [{"sitio": s, "pagina": p, "visitas": n} for (s, p), n in Counter((v.site, v.path) for v in rows).most_common(8)],
        "origenes": [{"origen": s, "visitas": n} for s, n in Counter(v.source for v in rows).most_common(8)],
        "sitios": sorted(db.scalars(select(Visit.site).distinct())),
    }


def document_metrics(db: Session, doc: Document) -> dict[str, Any]:
    rows = list(db.scalars(select(Visit).where(Visit.site == "blog", Visit.path == doc.slug)))
    read = [v.seconds for v in rows if v.seconds]
    return {
        "document_id": doc.document_id, "views_total": len(rows),
        "unique_visitors": len({v.visitor for v in rows if v.visitor}),
        "median_dwell_time_sec": round(median(read)) if read else None,
        "first_view_at": iso(min((v.at for v in rows), default=None)),
        "top_sources": [{"source": s, "views": n} for s, n in Counter(v.source for v in rows).most_common(5)],
    }


def sites(db: Session) -> list[dict[str, Any]]:
    since = now_utc() - timedelta(days=30)
    out = []
    for p in db.scalars(select(Project).where(Project.url.is_not(None)).order_by(Project.sort_order, Project.name)):
        checks = list(db.scalars(select(SiteCheck).where(SiteCheck.project_id == p.project_id, SiteCheck.at >= since).order_by(SiteCheck.at)))
        last = checks[-1] if checks else None
        times = [c.ms for c in checks if c.ok and c.ms is not None]
        per_day: dict[date, list[float]] = defaultdict(list)
        for c in checks:
            if c.ok and c.ms is not None:
                per_day[local_day(c.at)].append(c.ms)
        out.append({
            "project_id": p.project_id, "nombre": p.name, "url": p.url,
            "en_linea": last.ok if last else None, "codigo": last.status_code if last else None, "error": last.error if last else None,
            "revisado": iso(last.at) if last else None, "revisiones": len(checks),
            "disponibilidad": round(100 * sum(c.ok for c in checks) / len(checks), 2) if checks else None,
            "ms_mediana": round(median(times)) if times else None,
            "serie_ms": [{"inicio": d.isoformat(), "ms": round(median(v))} for d, v in per_day.items()],
        })
    return out


def repos(db: Session, weeks: int = 12) -> list[dict[str, Any]]:
    names = {p.project_id: p for p in db.scalars(select(Project).where(Project.repo_url.is_not(None)))}
    out = []
    for r in db.scalars(select(RepoActivity)):
        p = names.get(r.project_id)
        if p and r.weeks:
            out.append({"project_id": p.project_id, "nombre": p.name, "repo_url": p.repo_url, "commits": sum(r.weeks[-weeks:]),
                        "semanas": r.weeks[-weeks:], "actualizado": iso(r.fetched_at)})
    return sorted(out, key=lambda x: -x["commits"])


def attention(db: Session) -> list[dict[str, str]]:
    """Lo que necesita una decisión hoy, con enlace a donde se resuelve."""
    items: list[dict[str, str]] = []
    for s in sites(db):
        if s["en_linea"] is False:
            items.append({"nivel": "error", "texto": f"{s['nombre']} no responde ({s['error'] or s['codigo']}).", "ruta": "/estadisticas/sitios"})
    now = today()
    for t in db.scalars(select(Task).where(Task.done_at.is_(None), Task.due.is_not(None), Task.due <= now).order_by(Task.due)):
        items.append({"nivel": "aviso", "texto": f"{'Vence hoy' if t.due == now else 'Vencida'}: {t.title}", "ruta": "/tareas"})
    b = business(db, 30)
    if b["pedidos_por_cobrar"]:
        n = b["pedidos_por_cobrar"]
        items.append({"nivel": "aviso", "texto": f"{n} pedido{'s' if n > 1 else ''} por cobrar: ${b['por_cobrar'] / 100:,.0f}", "ruta": "/estadisticas"})
    drafts = db.scalar(select(func.count()).select_from(Document).where(Document.status == DocStatus.EN_REVISION))
    if drafts:
        items.append({"nivel": "info", "texto": f"{drafts} documento{'s' if drafts > 1 else ''} en revisión.", "ruta": "/documentos"})
    return items
