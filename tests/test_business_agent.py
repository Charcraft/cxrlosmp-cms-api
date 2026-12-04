"""Datos de negocio, medición de visitas, MCP y agente. Reutiliza el cliente de test_api."""
import json
from datetime import timedelta

from app.services import agent, text, tools
from app.services.dates import buckets, today
from tests.test_api import client  # noqa: F401

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Firefox/140", "Origin": "http://testserver"}
VID = "11111111-1111-4111-8111-{:012d}"


def _relevo(client) -> dict:
    return next(p for p in client.get("/api/v1/projects").json() if p["slug"] == "relevo")


def _ingest(client, body, token="token-de-prueba"):
    return client.post("/api/v1/ingest/relevo", json=body, headers={"Authorization": f"Bearer {token}"})


def test_sin_datos_no_hay_cifras(client):
    b = client.get("/api/v1/insights/business?days=30").json()
    assert b["ingresos"] == 0 and b["primer_registro"] is None
    assert b["ingresos_periodo_anterior"] is None and b["ticket_promedio"] is None and b["dias_entrega_mediana"] is None
    v = client.get("/api/v1/insights/traffic").json()
    assert v["visitas"] == 0 and v["visitantes_dia"] is None and v["segundos_lectura_mediana"] is None
    assert all(s["disponibilidad"] is None and s["en_linea"] is None for s in client.get("/api/v1/insights/sites").json()["sitios"])


def test_integracion_reemplaza_y_no_duplica(client):
    d = today()
    body = {
        "payments": [{"id": "1", "amount": 100, "day": str(d), "concept": "Ensayo"}, {"id": "2", "amount": 50.5, "day": str(d - timedelta(days=3)), "concept": "Curso"}],
        "orders": [
            {"id": "1", "service": "ensayo", "status": "pagado", "price": 100, "paid": 100, "created_on": str(d - timedelta(days=2)), "delivered_on": str(d)},
            {"id": "2", "service": "curso", "status": "entregado", "price": 400, "paid": 50.5, "created_on": str(d - timedelta(days=4)), "delivered_on": str(d)},
            {"id": "3", "service": "otro", "status": "entregado", "price": None, "created_on": str(d)},
            {"id": "4", "service": "otro", "status": "cancelado", "price": 999, "created_on": str(d)},
        ],
        "visits": [{"id": "1", "path": "/", "source": "tiktok", "at": 1796000000}],
    }
    assert _ingest(client, body, "mal").status_code == 401
    assert _ingest(client, body).status_code == 200
    assert _ingest(client, body).status_code == 200
    b = client.get("/api/v1/insights/business?days=30").json()
    assert b["ingresos"] == 15050 and sum(s["ingresos"] for s in b["serie"]) == 15050
    assert b["pedidos"] == 3 and b["ticket_promedio"] == 25000 and b["dias_entrega_mediana"] == 3
    assert b["por_cobrar"] == 34950 and b["pedidos_por_cobrar"] == 1
    assert any("por cobrar" in i["texto"] for i in client.get("/api/v1/dashboard").json()["attention"])
    # lo que llega de una integración no se borra a mano
    m = next(m for m in client.get("/api/v1/movements").json() if m["source"] == "relevo")
    assert client.delete(f"/api/v1/movements/{m['movement_id']}").status_code == 409
    # y desaparece si desaparece en el origen
    body["payments"] = body["payments"][:1]
    _ingest(client, body)
    assert client.get("/api/v1/insights/business?days=30").json()["ingresos"] == 10000


def test_movimientos_y_tareas(client):
    pid = _relevo(client)["project_id"]
    assert client.post("/api/v1/movements", json={"project_id": pid, "kind": "GASTO", "amount": -5, "concept": "Dominio"}).status_code == 422
    m = client.post("/api/v1/movements", json={"project_id": pid, "kind": "GASTO", "amount": 199.99, "concept": "Dominio"}).json()
    b = client.get(f"/api/v1/insights/business?project_id={pid}").json()
    assert b["gastos"] == 19999 and b["hay_gastos"] is True
    assert client.delete(f"/api/v1/movements/{m['movement_id']}").status_code == 204
    t = client.post("/api/v1/tasks", json={"title": "Renovar dominio", "due": str(today() - timedelta(days=1))}).json()
    assert t["overdue"] is True
    assert any("Renovar dominio" in i["texto"] for i in client.get("/api/v1/dashboard").json()["attention"])
    assert client.patch(f"/api/v1/tasks/{t['task_id']}", json={"done": True}).json()["done_at"]
    assert client.delete(f"/api/v1/tasks/{t['task_id']}").status_code == 204


def test_visitas_reales_sin_bots_ni_origenes_ajenos(client):
    def hit(n, headers=UA, **kw):
        body = {"id": VID.format(n), "site": "blog", "path": "fileshifter-mvvm", **kw}
        assert client.post("/api/v1/public/visit", content=json.dumps(body), headers={**headers, "Content-Type": "text/plain"}).status_code == 204

    hit(1, ref="https://www.google.com/search")
    hit(1, seconds=90)
    hit(1, seconds=30)                                                    # no baja
    hit(2, headers={**UA, "User-Agent": "Googlebot/2.1"})
    hit(3, headers={**UA, "Origin": "https://otro-sitio.com"})
    hit(4, headers={**UA, "DNT": "1"})
    hit(5, path="no-existe")
    hit(6, seconds=40)                                                    # tiempo sin visita previa
    v = client.get("/api/v1/insights/traffic?site=blog").json()
    assert v["visitas"] == 1 and v["visitantes_dia"] == 1 and v["segundos_lectura_mediana"] == 90
    assert v["origenes"] == [{"origen": "google.com", "visitas": 1}]
    doc = next(d for d in client.get("/api/v1/documents").json()["items"] if d["slug"] == "fileshifter-mvvm")
    assert client.get(f"/api/v1/documents/{doc['document_id']}/metrics").json()["views_total"] == 1


def test_periodos_cubren_todo():
    end = today()
    for days in (7, 30, 90, 365):
        unit, marks = buckets(end - timedelta(days=days - 1), end)
        assert marks[0] <= end - timedelta(days=days - 1) and marks[-1] <= end and len(marks) == len(set(marks)) <= 32
        assert unit in ("dia", "semana", "mes")


def test_markdown_ida_y_vuelta():
    md = "## Tema\n\nUn párrafo\nen dos líneas.\n\n- uno\n- dos\n\n> Una cita\n\n```python\nx = 1\n\ny = 2\n```\n\n![alt largo](https://x.dev/a.png)"
    blocks = text.to_blocks(md)
    assert [b["block_type"] for b in blocks] == ["HEADING", "PARAGRAPH", "LIST", "QUOTE", "CODE", "IMAGE"]
    assert text.to_blocks(text.to_markdown(blocks)) == blocks
    assert text.reading_minutes(text.to_blocks("palabra " * 401)) == 3


# ---------- MCP ----------
def _rpc(client, token, method, params=None):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _call(client, token, name, **args):
    r = _rpc(client, token, "tools/call", {"name": name, "arguments": args})
    return r.get("isError", False), r["content"][0]["text"]


def test_mcp_llaves_y_alcances(client):
    assert client.post("/mcp", json={}).status_code == 401                       # el JWT de la consola no sirve aquí
    made = client.post("/api/v1/tokens", json={"name": "Claude Code", "scope": "edicion"}).json()
    read = client.post("/api/v1/tokens", json={"name": "Lector", "scope": "lectura"}).json()
    assert "token" not in client.get("/api/v1/tokens").json()[0]
    init = _rpc(client, made["token"], "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    assert init["serverInfo"]["name"] == "cxrlosmp-cms"
    names = {t["name"] for t in _rpc(client, made["token"], "tools/list")["tools"]}
    assert {"resumen", "crear_entrada", "registrar_movimiento"} <= names and "publicar_documento" not in names
    assert "crear_entrada" not in {t["name"] for t in _rpc(client, read["token"], "tools/list")["tools"]}

    err, out = _call(client, made["token"], "crear_entrada", titulo="Entrada por MCP", resumen="Creada en una prueba.", etiqueta="#Pruebas", markdown="## Hola\n\nTexto de prueba.")
    assert not err and json.loads(out)["slug"] == "entrada-por-mcp"
    doc = next(d for d in client.get("/api/v1/documents").json()["items"] if d["slug"] == "entrada-por-mcp")
    assert doc["status"] == "BORRADOR"
    assert _call(client, read["token"], "crear_tarea", titulo="No debería")[0]
    assert _call(client, made["token"], "publicar_documento", slug="entrada-por-mcp")[0]
    assert _call(client, made["token"], "editar_documento", slug="landing-cxrlosmp", datos={"hero_title": "X"})[0]   # publicado
    assert _call(client, made["token"], "leer_documento", slug="no-existe")[0]
    assert client.get("/api/v1/activity").json()[0]["actor"] == "MCP · Claude Code"
    err, out = _call(client, made["token"], "guardar_proyecto", slug="relevo", estado="PAUSADO")
    assert not err and _relevo(client)["status"] == "PAUSADO" and _relevo(client)["repo_url"]
    assert client.delete(f"/api/v1/tokens/{made['token_id']}").status_code == 204
    assert client.post("/mcp", json={}, headers={"Authorization": f"Bearer {made['token']}"}).status_code == 401


# ---------- agente ----------
def _chat(client, monkeypatch, replies, messages, decisions=None):
    seen = []

    def fake(_client, msgs):
        seen.append(msgs)
        yield {"type": "_message", **replies.pop(0)}

    monkeypatch.setattr(agent, "_openai", fake)
    r = client.post("/api/v1/agent/chat", json={"messages": messages, "decisions": decisions or {}})
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines()], seen


def test_agente_pide_aprobacion_antes_de_publicar(client, monkeypatch):
    user = {"role": "user", "content": "Publica la entrada por MCP"}
    events, _ = _chat(client, monkeypatch, [{"content": "", "calls": [("leer_documento", {"slug": "entrada-por-mcp"}), ("publicar_documento", {"slug": "entrada-por-mcp"})]}], [user])
    assert [e["type"] for e in events] == ["tool", "approval", "done"]
    history, call = [user, *events[-1]["messages"]], events[1]["calls"][0]["id"]
    state = lambda: next(d for d in client.get("/api/v1/documents").json()["items"] if d["slug"] == "entrada-por-mcp")["status"]  # noqa: E731
    assert state() == "BORRADOR"
    # rechazar no publica y el modelo se entera
    events, seen = _chat(client, monkeypatch, [{"content": "Entendido.", "calls": []}], history, {call: False})
    assert state() == "BORRADOR" and "NO aprobó" in seen[0][-1]["content"]
    # aprobar sí
    events, _ = _chat(client, monkeypatch, [{"content": "Listo.", "calls": []}], history, {call: True})
    assert events[0]["ok"] and state() == "PUBLICADO"
    assert client.get("/api/v1/activity").json()[0]["actor"] == "Agente"


def test_agente_pide_aprobacion_para_dinero_y_lo_publicado(client):
    assert agent.needs_approval("registrar_movimiento", {}) and agent.needs_approval("eliminar", {})
    assert agent.needs_approval("editar_documento", {"slug": "landing-cxrlosmp"})
    assert not agent.needs_approval("editar_documento", {"slug": "notas-idempotency-key"}) and not agent.needs_approval("resumen", {})


def test_agente_se_detiene(client, monkeypatch):
    events, _ = _chat(client, monkeypatch, [{"content": "", "calls": [("resumen", {})]} for _ in range(20)], [{"role": "user", "content": "hola"}])
    assert events[-2]["type"] == "error" and sum(e["type"] == "tool" for e in events) == agent.MAX_STEPS


def test_respaldo(client):
    data = client.get("/api/v1/export").json()
    assert data["documentos"] and data["proyectos"] and data["plantillas"]


def test_todas_las_lecturas_y_ediciones_responden(client, monkeypatch):
    monkeypatch.setattr(tools.monitor, "probe", lambda url: {"ok": False, "status_code": 404, "ms": None, "error": "Respondió 404"})
    run = lambda name, **a: tools.call(name, a, actor="t", source="agente", scope="total")  # noqa: E731
    for name in ("resumen", "listar_documentos", "listar_proyectos", "estadisticas_negocio", "visitas", "estado_sitios", "listar_movimientos", "listar_tareas"):
        json.dumps(run(name))
    slug = run("crear_entrada", titulo="Con enlaces", resumen="Prueba de enlaces.", etiqueta="prueba", markdown="Mira https://x.dev/roto. Y hay  dobles espacios.")["slug"]
    assert run("revisar_enlaces", slug=slug)["rotos"][0]["url"] == "https://x.dev/roto"
    run("editar_documento", slug=slug, titulo="Con enlaces nuevos", markdown="Texto nuevo suficiente.")
    assert "Texto nuevo" in run("leer_documento", slug=slug)["markdown"]
    run("revisar_documento", slug=slug)
    run("eliminar", que="borrador", id=slug)
    m = run("registrar_movimiento", negocio="Relevo", tipo="INGRESO", monto=10, concepto="Prueba")
    run("eliminar", que="movimiento", id=m["id"])
    t = run("crear_tarea", titulo="Prueba", vence="2026-12-31", negocio="relevo")
    run("completar_tarea", id=t["id"])
    run("eliminar", que="tarea", id=t["id"])
    p = run("guardar_proyecto", nombre="Negocio Nuevo", clase="NEGOCIO", descripcion="Descripción de prueba.")
    run("eliminar", que="proyecto", id=p["slug"])
    run("archivar_documento", slug="entrada-por-mcp")
