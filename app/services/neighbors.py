"""Clientes hacia los servicios vecinos: pipeline de compilación estática y servicio analítico."""
import hashlib
import logging
from datetime import datetime

import httpx
from fastapi import HTTPException

from app.config import settings
from app.ids import now_utc

log = logging.getLogger("cms.neighbors")


def trigger_pipeline(document_id: str, reason: str) -> bool:
    """Avisa al pipeline estático (deploy hook). Devuelve True si el aviso fue aceptado."""
    if not settings.pipeline_hook_url:
        log.info("Pipeline no configurado: %s (%s)", document_id, reason)
        return False
    try:
        resp = httpx.post(
            settings.pipeline_hook_url,
            json={"document_id": document_id, "reason": reason},
            timeout=settings.request_timeout_s,
        )
        return resp.status_code < 400
    except httpx.HTTPError as exc:
        log.warning("Pipeline no respondió: %s", exc)
        return False


def fetch_metrics(document_id: str, published_at: datetime | None, date_from: str | None, date_to: str | None) -> dict:
    """Pasamanos puro: consulta al servicio analítico sin guardar nada localmente."""
    if not settings.metrics_service_url:
        return simulated_metrics(document_id, published_at)
    try:
        resp = httpx.get(
            f"{settings.metrics_service_url.rstrip('/')}/documents/{document_id}",
            params={k: v for k, v in {"date_from": date_from, "date_to": date_to}.items() if v},
            timeout=settings.metrics_timeout_s,
        )
    except httpx.TimeoutException:
        raise HTTPException(504, "El servicio analítico no respondió a tiempo.")
    except httpx.HTTPError:
        raise HTTPException(502, "No se pudo contactar al servicio analítico.")
    if resp.status_code >= 400:
        raise HTTPException(502, "El servicio analítico devolvió un error.")
    return resp.json()


def simulated_metrics(document_id: str, published_at: datetime | None) -> dict:
    """Simulador determinista del vecino analítico para desarrollo y demostración.

    Los números dependen del document_id y de los días publicados; no se guardan en la BD.
    """
    seed = int(hashlib.sha256(document_id.encode()).hexdigest()[:8], 16)
    start = published_at or now_utc()
    if start.tzinfo is None:
        start = start.replace(tzinfo=now_utc().tzinfo)
    days = max(1, (now_utc() - start).days + 1)
    views = 40 * days + seed % 900
    unique = int(views * (0.62 + (seed % 20) / 100))
    stage = "LANZAMIENTO" if days < 3 else "CRECIMIENTO" if days < 30 else "MADUREZ" if days < 120 else "DECLIVE"
    return {
        "metric_reference_id": f"sim-{document_id[:8]}-{days}",
        "views_total": views,
        "unique_visitors": unique,
        "avg_dwell_time_sec": 60 + seed % 240,
        "bounce_rate_bp": 2500 + seed % 3000,
        "conversion_rate_bp": 150 + seed % 500,
        "ad_impressions": 0,
        "post_lifecycle_stage": stage,
    }
