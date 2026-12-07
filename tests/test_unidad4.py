"""Mínimos de un CMS: historial de versiones, publicación programada, medios, etiquetas, resumen y rol de solo lectura."""
import os
import struct
import tempfile
from datetime import datetime, timedelta, timezone

_tmp = tempfile.mkdtemp()
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ.setdefault("ADMIN_PASSWORD_HASH", "")
os.environ.setdefault("PIPELINE_HOOK_URL", "")
os.environ.setdefault("MONITOR_MINUTES", "0")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Document  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import publishing  # noqa: E402

PNG_1x1 = (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 640, 360)
           + b"\x08\x02\x00\x00\x00" + b"\x00" * 4 + b"\x00" * 20)


@pytest.fixture(scope="module")
def client():
    old = {k: getattr(settings, k) for k in ("demo_email", "demo_password_hash", "media_dir")}
    object.__setattr__(settings, "demo_email", "profe@cxrlosmp.dev")
    object.__setattr__(settings, "demo_password_hash", hash_password("solo-mirar"))
    object.__setattr__(settings, "media_dir", tempfile.mkdtemp())
    with TestClient(app) as c:
        token = c.post("/api/v1/auth/login", json={"email": "admin@cxrlosmp.dev", "password": "admin-local"}).json()["access_token"]
        c.headers.update({"Authorization": f"Bearer {token}"})
        yield c
    for k, v in old.items():
        object.__setattr__(settings, k, v)


def _template(client, kind="DEV_BLOG") -> str:
    return next(t for t in client.get("/api/v1/templates").json()["items"] if t["target_type"] == kind and t["is_default"] or t["target_type"] == kind)["template_id"]


def _post(client, slug: str, text="Hola mundo", tag="pruebas") -> str:
    r = client.post("/api/v1/documents", json={
        "title": "Entrada de prueba", "slug": slug, "content_type": "DEV_BLOG", "template_id": _template(client),
        "metadata_values": {"excerpt": "Resumen", "canonical_tag": tag},
        "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": text}}],
    })
    assert r.status_code == 201, r.text
    return r.json()["document_id"]


def _put(client, doc_id: str, text: str, title="Entrada de prueba"):
    doc = client.get(f"/api/v1/documents/{doc_id}").json()
    r = client.put(f"/api/v1/documents/{doc_id}", json={
        "title": title, "slug": doc["slug"], "metadata_values": doc["metadata_values"],
        "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": text}}],
    })
    assert r.status_code == 200, r.text


# ---------- Versiones ----------
def test_cada_cambio_crea_una_version_y_se_puede_restaurar(client):
    doc_id = _post(client, "versiones-1", text="Primera")
    _put(client, doc_id, "Segunda")
    _put(client, doc_id, "Segunda")  # sin cambios: no crea versión
    _put(client, doc_id, "Tercera", title="Título nuevo")
    vs = client.get(f"/api/v1/documents/{doc_id}/versions").json()
    assert [v["number"] for v in vs] == [3, 2, 1]
    assert vs[-1]["reason"] == "creación" and vs[0]["reason"] == "edición"
    assert client.get(f"/api/v1/documents/{doc_id}/versions/1").json()["canvas_blocks"][0]["content_payload"]["text"] == "Primera"

    r = client.post(f"/api/v1/documents/{doc_id}/versions/1/restore")
    assert r.status_code == 200, r.text
    assert r.json()["canvas_blocks"][0]["content_payload"]["text"] == "Primera"
    assert r.json()["title"] == "Entrada de prueba"
    vs = client.get(f"/api/v1/documents/{doc_id}/versions").json()
    assert vs[0]["number"] == 4 and vs[0]["reason"] == "restauración de v1"
    assert client.get(f"/api/v1/documents/{doc_id}/versions/99").status_code == 404


# ---------- Publicación programada ----------
def test_programar_valida_la_hora_y_el_planificador_publica(client):
    doc_id = _post(client, "programada-1")
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    assert client.post(f"/api/v1/documents/{doc_id}/schedule", json={"publish_at": past}).status_code == 422
    future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    r = client.post(f"/api/v1/documents/{doc_id}/schedule", json={"publish_at": future})
    assert r.status_code == 200 and r.json()["scheduled_at"]
    assert any(d["document_id"] == doc_id for d in client.get("/api/v1/documents?scheduled=true").json()["items"])

    with SessionLocal() as db:  # adelantar el reloj: la hora programada ya pasó
        doc = db.get(Document, doc_id)
        doc.scheduled_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
        assert doc_id in publishing.publish_due(db)
    doc = client.get(f"/api/v1/documents/{doc_id}").json()
    assert doc["status"] == "PUBLICADO" and doc["scheduled_at"] is None
    assert client.get(f"/api/v1/documents/{doc_id}/versions").json()[0]["reason"] == "publicación"


def test_programar_rechaza_lo_que_no_se_puede_publicar(client):
    r = client.post("/api/v1/documents", json={
        "title": "Sin metadatos", "slug": "sin-metadatos", "content_type": "DEV_BLOG", "template_id": _template(client),
        "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "x"}}],
    })
    doc_id = r.json()["document_id"]
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    r = client.post(f"/api/v1/documents/{doc_id}/schedule", json={"publish_at": future})
    assert r.status_code == 422 and "Metadatos incompletos" in r.json()["detail"]
    assert client.delete(f"/api/v1/documents/{doc_id}/schedule").json()["scheduled_at"] is None


# ---------- Medios ----------
def test_subir_imagen_valida_el_tipo_real_y_protege_las_usadas(client):
    r = client.post("/api/v1/media?name=portada.png&alt=Portada", content=PNG_1x1, headers={"Content-Type": "image/png"})
    assert r.status_code == 201, r.text
    m = r.json()
    assert (m["width"], m["height"]) == (640, 360) and m["url"].startswith("/cms/media/") and m["url"].endswith(".png")
    filename = m["url"].rsplit("/", 1)[-1]
    assert client.get(f"/media/{filename}").status_code == 200

    fake = client.post("/api/v1/media?name=virus.png", content=b"<svg onload=alert(1)>", headers={"Content-Type": "image/png"})
    assert fake.status_code == 415

    doc_id = _post(client, "con-imagen")
    doc = client.get(f"/api/v1/documents/{doc_id}").json()
    client.put(f"/api/v1/documents/{doc_id}", json={
        "title": doc["title"], "slug": doc["slug"], "metadata_values": doc["metadata_values"],
        "canvas_blocks": [{"block_type": "IMAGE", "order_index": 1, "content_payload": {"src": m["url"], "alt": "Portada"}}],
    })
    listed = next(x for x in client.get("/api/v1/media").json() if x["media_id"] == m["media_id"])
    assert listed["used_in"] == ["Entrada de prueba"]
    assert client.delete(f"/api/v1/media/{m['media_id']}").status_code == 409
    assert client.patch(f"/api/v1/media/{m['media_id']}", json={"alt": "Nueva"}).json()["alt"] == "Nueva"


# ---------- Etiquetas y búsqueda ----------
def test_etiquetas_y_filtros(client):
    _post(client, "tag-kotlin-1", tag="kotlin")
    _post(client, "tag-kotlin-2", tag="#Kotlin")
    tags = {t["tag"]: t for t in client.get("/api/v1/tags").json()}
    assert tags["kotlin"]["total"] == 2
    items = client.get("/api/v1/documents?tag=kotlin").json()["items"]
    assert {d["slug"] for d in items} == {"tag-kotlin-1", "tag-kotlin-2"}
    assert all(d["tag"] for d in items)
    assert [d["slug"] for d in client.get("/api/v1/documents?q=kotlin-2").json()["items"]] == ["tag-kotlin-2"]


# ---------- Resumen en palabras ----------
def test_resumen_en_palabras(client):
    r = client.get("/api/v1/insights/summary?days=7")
    assert r.status_code == 200
    body = r.json()
    assert body["frases"] and all(f["texto"].endswith(".") for f in body["frases"])
    assert any("publicado" in f["texto"] for f in body["frases"])


# ---------- Rol de solo lectura ----------
def test_cuenta_de_solo_lectura(client):
    r = client.post("/api/v1/auth/login", json={"email": "profe@cxrlosmp.dev", "password": "solo-mirar"})
    assert r.status_code == 200 and r.json()["role"] == "lector"
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    with TestClient(app) as c:
        assert c.get("/api/v1/auth/me", headers=h).json()["role"] == "lector"
        assert c.get("/api/v1/documents", headers=h).status_code == 200
        assert c.get("/api/v1/insights/summary", headers=h).status_code == 200
        r = c.post("/api/v1/media?name=a.png", content=PNG_1x1, headers={**h, "Content-Type": "image/png"})
        assert r.status_code == 403 and "solo lectura" in r.json()["detail"]
        doc = c.get("/api/v1/documents", headers=h).json()["items"][0]
        assert c.delete(f"/api/v1/documents/{doc['document_id']}", headers=h).status_code == 403
    assert client.post("/api/v1/auth/login", json={"email": "profe@cxrlosmp.dev", "password": "mal"}).status_code == 401
