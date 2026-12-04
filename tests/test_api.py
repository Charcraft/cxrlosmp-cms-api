"""Pruebas de contrato: reglas e invariantes de la especificación cms-core-api."""
import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["ADMIN_PASSWORD_HASH"] = ""
os.environ["PIPELINE_HOOK_URL"] = ""
os.environ["MONITOR_MINUTES"] = "0"
os.environ["INGEST_TOKEN"] = "token-de-prueba"
os.environ["AGENT_PROVIDER"] = "openai"
os.environ["AGENT_MODEL"] = "modelo-de-prueba"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        token = c.post("/api/v1/auth/login", json={"email": "admin@cxrlosmp.dev", "password": "admin-local"}).json()["access_token"]
        c.headers.update({"Authorization": f"Bearer {token}"})
        yield c


def _blog_template(client) -> dict:
    return next(t for t in client.get("/api/v1/templates").json()["items"] if t["target_type"] == "DEV_BLOG")


def _new_post(client, slug: str, **meta) -> str:
    t = _blog_template(client)
    body = {
        "title": "Entrada de prueba", "slug": slug, "content_type": "DEV_BLOG", "template_id": t["template_id"],
        "metadata_values": meta,
        "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "Hola mundo"}}],
    }
    r = client.post("/api/v1/documents", json=body)
    assert r.status_code == 201, r.text
    return r.json()["document_id"]


def test_requiere_sesion():
    with TestClient(app) as c:
        assert c.get("/api/v1/documents").status_code == 401
        assert c.post("/api/v1/auth/login", json={"email": "admin@cxrlosmp.dev", "password": "mal"}).status_code == 401


def test_seed_y_una_sola_plantilla_por_defecto(client):
    items = client.get("/api/v1/templates").json()["items"]
    assert len(items) == 3
    assert sum(t["is_default"] for t in items) == 1


def test_slug_duplicado_409(client):
    _new_post(client, "slug-unico")
    t = _blog_template(client)
    r = client.post("/api/v1/documents", json={
        "title": "Otra entrada", "slug": "slug-unico", "content_type": "DEV_BLOG", "template_id": t["template_id"],
        "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "x"}}],
    })
    assert r.status_code == 409


def test_plantilla_de_otro_tipo_422(client):
    landing = next(t for t in client.get("/api/v1/templates").json()["items"] if t["target_type"] == "LANDING_PAGE")
    r = client.post("/api/v1/documents", json={
        "title": "Entrada mal", "slug": "entrada-mal", "content_type": "DEV_BLOG", "template_id": landing["template_id"],
        "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "x"}}],
    })
    assert r.status_code == 422


def test_idempotency_key_repite_respuesta(client):
    t = _blog_template(client)
    body = {
        "title": "Entrada idempotente", "slug": "idem-1", "content_type": "DEV_BLOG", "template_id": t["template_id"],
        "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "x"}}],
    }
    h = {"Idempotency-Key": "llave-prueba-0001"}
    a = client.post("/api/v1/documents", json=body, headers=h)
    b = client.post("/api/v1/documents", json=body, headers=h)
    assert a.status_code == b.status_code == 201
    assert a.json()["document_id"] == b.json()["document_id"]
    assert b.headers.get("Idempotent-Replay") == "true"


def test_ciclo_completo_y_invariantes(client):
    doc = _new_post(client, "ciclo-completo")
    # 422: metadatos obligatorios incompletos
    assert client.post(f"/api/v1/documents/{doc}/publish").status_code == 422
    # revisión -> editar regresa a BORRADOR
    r = client.post(f"/api/v1/documents/{doc}/submit-review")
    assert r.json()["status"] == "EN_REVISION"
    full = {"title": "Entrada de prueba", "slug": "ciclo-completo",
            "metadata_values": {"excerpt": "Resumen", "reading_time": 3, "canonical_tag": "pruebas"},
            "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "Texto  con doble espacio"}}]}
    r = client.put(f"/api/v1/documents/{doc}", json=full)
    assert r.json()["status"] == "BORRADOR"
    # revisión con hallazgos: publicar exige confirmación
    review = client.post(f"/api/v1/documents/{doc}/submit-review").json()
    assert review["latest_review"]["findings"]
    assert client.post(f"/api/v1/documents/{doc}/publish").status_code == 409
    pub = client.post(f"/api/v1/documents/{doc}/publish", json={"override_review_warnings": True})
    assert pub.status_code == 200
    assert pub.json()["frozen_template"]["allow_published_edit"] is False
    # publicado: no se edita (bitácora), no vuelve a revisión, no se borra
    assert client.put(f"/api/v1/documents/{doc}", json=full).status_code == 409
    assert client.post(f"/api/v1/documents/{doc}/submit-review").status_code == 409
    assert client.delete(f"/api/v1/documents/{doc}").status_code == 409
    # sin visitas medidas no hay cifras
    m = client.get(f"/api/v1/documents/{doc}/metrics").json()
    assert m["views_total"] == 0 and m["median_dwell_time_sec"] is None and m["first_view_at"] is None
    # archivado: terminal
    assert client.post(f"/api/v1/documents/{doc}/archive").json()["status"] == "ARCHIVADO"
    assert client.put(f"/api/v1/documents/{doc}", json=full).status_code == 409
    assert client.post(f"/api/v1/documents/{doc}/archive").status_code == 409


def test_landing_publicada_si_se_edita(client):
    landing = next(d for d in client.get("/api/v1/documents?content_type=LANDING_PAGE").json()["items"])
    full = client.get(f"/api/v1/documents/{landing['document_id']}").json()
    full["metadata_values"]["hero_title"] = "Nuevo título"
    body = {k: full[k] for k in ("title", "slug", "metadata_values", "canvas_blocks")}
    r = client.put(f"/api/v1/documents/{landing['document_id']}", json=body)
    assert r.status_code == 200 and r.json()["status"] == "PUBLICADO"
    body["metadata_values"]["hero_title"] = ""
    assert client.put(f"/api/v1/documents/{landing['document_id']}", json=body).status_code == 422


def test_borrador_se_elimina(client):
    doc = _new_post(client, "para-borrar")
    assert client.delete(f"/api/v1/documents/{doc}").status_code == 204
    assert client.get(f"/api/v1/documents/{doc}").status_code == 404
    assert client.get(f"/api/v1/documents/{doc}/metrics").status_code == 404


def test_metricas_de_borrador_409(client):
    doc = _new_post(client, "sin-metricas")
    assert client.get(f"/api/v1/documents/{doc}/metrics").status_code == 409


def test_eliminar_plantilla_reasigna_borradores(client):
    t = client.post("/api/v1/templates", json={
        "name": "Bitácora corta", "target_type": "DEV_BLOG", "allow_published_edit": False,
        "metadata_contract": [{"field_key": "excerpt", "expected_type": "STRING", "is_required": True}],
        "layout_structure": {"regions": ["main_canvas"]},
    }).json()
    doc = client.post("/api/v1/documents", json={
        "title": "Borrador huérfano", "slug": "huerfano", "content_type": "DEV_BLOG", "template_id": t["template_id"],
        "canvas_blocks": [{"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "x"}}],
    }).json()["document_id"]
    r = client.request("DELETE", f"/api/v1/templates/{t['template_id']}")
    assert r.status_code == 200 and r.json()["reassigned_drafts_count"] == 1
    assert client.get(f"/api/v1/documents/{doc}").json()["template_id"] == r.json()["active_fallback_template_id"]


def test_plantilla_inmutables_y_default(client):
    t = _blog_template(client)
    body = {"name": t["name"], "is_default": True, "metadata_contract": t["metadata_contract"],
            "layout_structure": t["layout_structure"], "target_type": "LANDING_PAGE"}
    assert client.put(f"/api/v1/templates/{t['template_id']}", json=body).status_code == 409
    body.pop("target_type")
    body["is_default"] = False
    assert client.put(f"/api/v1/templates/{t['template_id']}", json=body).status_code == 422


def test_proyectos_crud_y_snapshot(client):
    r = client.post("/api/v1/projects", json={
        "name": "Nuevo negocio", "slug": "nuevo-negocio", "kind": "NEGOCIO", "status": "IDEA",
        "summary": "Un negocio de prueba para el CMS.", "stack": ["FastAPI", " "], "featured_on_landing": True,
    })
    assert r.status_code == 201 and r.json()["stack"] == ["FastAPI"]
    pid = r.json()["project_id"]
    assert client.post("/api/v1/projects", json={**r.json(), "url": None, "repo_url": None}).status_code == 409
    # el pipeline usa su propio token, no el de administrador
    assert client.get("/api/v1/pipeline/snapshot").status_code == 401
    snap = client.get("/api/v1/pipeline/snapshot", headers={"Authorization": "Bearer dev-build-token"}).json()
    assert any(p["project_id"] == pid for p in snap["projects"])
    assert all(d["frozen_template"] for d in snap["documents"])
    assert client.delete(f"/api/v1/projects/{pid}").status_code == 204


def test_live_preview_websocket(client):
    token = client.headers["Authorization"].split()[1]
    draft = next(d for d in client.get("/api/v1/documents?status=BORRADOR").json()["items"])
    with client.websocket_connect(f"/api/v1/documents/{draft['document_id']}/live-preview?token={token}") as ws:
        hello = ws.receive_json()
        assert hello["session_id"]
        ws.send_json({"session_id": hello["session_id"], "delta_canvas_blocks": [
            {"block_type": "HEADING", "order_index": 2, "content_payload": {"text": "B"}},
            {"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "A"}},
        ]})
        out = ws.receive_json()
        blocks = out["rendered_preview_payload"]["canvas_blocks"]
        assert [b["content_payload"]["text"] for b in blocks] == ["A", "B"]
