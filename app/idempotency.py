"""Idempotency-Key: si el cliente reintenta la misma mutación, recibe la respuesta original."""
from collections.abc import Callable
from datetime import timedelta

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.ids import now_utc
from app.models import IdempotencyRecord


def run_idempotent(
    db: Session,
    key: str | None,
    scope: str,
    ttl: timedelta,
    action: Callable[[], tuple[int, object]],
) -> JSONResponse:
    """Ejecuta `action` una sola vez por (scope, key) dentro de la ventana `ttl`."""
    if key is not None and not (8 <= len(key) <= 120):
        raise HTTPException(422, "Idempotency-Key debe tener entre 8 y 120 caracteres.")
    record_key = f"{scope}:{key}" if key else None
    if record_key:
        previous = db.get(IdempotencyRecord, record_key)
        if previous is not None:
            created = previous.created_at if previous.created_at.tzinfo else previous.created_at.replace(tzinfo=now_utc().tzinfo)
            if now_utc() - created <= ttl:
                return JSONResponse(previous.body, status_code=previous.status_code, headers={"Idempotent-Replay": "true"})
            db.delete(previous)
            db.flush()

    code, body = action()
    payload = jsonable_encoder(body)
    if record_key:
        db.add(IdempotencyRecord(key=record_key, status_code=code, body=payload))
    db.commit()
    return JSONResponse(payload, status_code=code)
