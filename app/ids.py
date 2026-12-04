"""Identificadores UUIDv7 (ordenables por tiempo) y utilidades de fecha."""
import os
import time
import uuid
from datetime import datetime, timezone


def uuid7() -> str:
    """UUIDv7 según RFC 9562: 48 bits de milisegundos + aleatorio."""
    ms = int(time.time() * 1000)
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76                      # versión 7
    value |= ((rand >> 62) & 0xFFF) << 64   # rand_a (12 bits)
    value |= 0b10 << 62                     # variante RFC
    value |= rand & ((1 << 62) - 1)         # rand_b (62 bits)
    return str(uuid.UUID(int=value))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime) -> datetime:
    """SQLite devuelve fechas sin zona: siempre se guardan en UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return aware(dt).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
