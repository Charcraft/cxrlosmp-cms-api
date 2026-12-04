"""Entrega al CMS los pagos, pedidos y visitas de Relevo. Corre en el servidor cada 10 minutos (systemd).

Abre la base de Relevo en solo lectura y manda únicamente cifras, fechas, servicio y estado:
nunca nombres, teléfonos, mensajes, notas ni contraseñas de clientes.
"""
import json
import os
import sqlite3
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.getenv("CMS_TIMEZONE", "America/Mexico_City"))
DB = Path(os.getenv("RELEVO_DB", "~/relevo-agent/data/relevo.db")).expanduser()
URL = os.getenv("CMS_INGEST_URL", "http://127.0.0.1:8790/cms/api/v1/ingest/relevo")


def day(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, TZ).date().isoformat() if ms else None


def main() -> None:
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=10)
    rows = lambda sql: db.execute(sql).fetchall()  # noqa: E731
    name = lambda s: (s or "sin servicio").strip()  # noqa: E731
    body = {
        "payments": [
            {"id": str(i), "amount": amount, "day": day(at), "concept": f"Pago de {name(service)}"}
            for i, amount, at, service in rows("SELECT p.id, p.amount, p.at, o.servicio FROM payments p LEFT JOIN orders o ON o.id = p.order_id WHERE p.amount > 0 AND p.at IS NOT NULL")
        ],
        "orders": [
            {"id": str(i), "service": name(service), "status": status, "price": price, "paid": paid, "created_on": day(created), "delivered_on": day(delivered)}
            for i, service, status, price, created, delivered, paid in rows(
                "SELECT id, servicio, estado, precio, created, delivered_at, (SELECT COALESCE(SUM(amount), 0) FROM payments WHERE order_id = orders.id) FROM orders WHERE created IS NOT NULL")
        ],
        "visits": [
            {"id": str(i), "path": path or "/", "source": src or "directo", "at": at / 1000}
            for i, path, src, at in rows("SELECT id, path, src, at FROM events WHERE type = 'page' AND at IS NOT NULL")
        ],
    }
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": f"Bearer {os.environ['INGEST_TOKEN']}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        print(resp.read().decode())


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error) as exc:
        sys.exit(f"No se pudo sincronizar Relevo: {exc}")
