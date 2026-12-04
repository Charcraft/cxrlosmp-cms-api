"""Cliente hacia el pipeline de compilación estática."""
import logging

import httpx

from app.config import settings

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
