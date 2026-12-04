"""Agente de la consola: un modelo de lenguaje que usa las mismas herramientas que MCP.

Publicar, archivar, eliminar, tocar algo publicado o registrar dinero se detiene y pide aprobación.
La conversación vive en el navegador: aquí no se guarda.
"""
import json
from collections.abc import Iterator
from typing import Any

import httpx
from sqlalchemy import or_, select

from app.config import settings
from app.db import SessionLocal
from app.ids import uuid7
from app.models import Document, DocStatus
from app.services import tools
from app.services.dates import today

MAX_STEPS = 8
_DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


class AgentError(Exception):
    pass


def configured() -> bool:
    return settings.agent_provider in ("ollama", "openai") and bool(settings.agent_model)


def _system() -> str:
    d = today()
    return (
        f"Eres el agente del CMS de CXRLOSMP. Hoy es {_DAYS[d.weekday()]} {d.isoformat()}. Responde en español, breve y claro.\n"
        "Consulta las herramientas antes de afirmar cualquier dato. Nunca inventes cifras, fechas, clientes ni resultados: "
        "si la herramienta devuelve vacío o nulo, di que no hay datos. Los montos son pesos mexicanos.\n"
        "Al escribir una entrada usa solo hechos que te haya dado el usuario; si faltan, pregúntalos. Deja las entradas como borrador salvo que pida publicarlas.\n"
        "Di que hiciste algo solo si la herramienta lo confirmó con «hecho». No hace falta que pidas confirmación escrita: la consola la pide cuando toca."
    )


def needs_approval(name: str, args: dict[str, Any]) -> bool:
    t = tools.REGISTRY.get(name)
    if t is None:
        return False
    if t.scope == "total" or name == "registrar_movimiento":
        return True
    if name == "editar_documento":
        ref = str(args.get("slug") or "")
        with SessionLocal() as db:
            return db.scalar(select(Document.status).where(or_(Document.slug == ref, Document.document_id == ref))) == DocStatus.PUBLICADO
    return False


def _specs() -> list[dict[str, Any]]:
    return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}} for t in tools.REGISTRY.values()]


def _client() -> httpx.Client:
    transport = httpx.HTTPTransport(uds=settings.agent_uds) if settings.agent_uds else None
    headers = {"Authorization": f"Bearer {settings.agent_api_key}"} if settings.agent_api_key else {}
    return httpx.Client(base_url=settings.agent_base_url, transport=transport, headers=headers, timeout=httpx.Timeout(300, connect=5))


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _ollama(client: httpx.Client, messages: list[dict]) -> Iterator[dict]:
    wire = []
    for m in messages:
        if m["role"] == "tool":
            wire.append({"role": "tool", "tool_name": m["name"], "content": m["content"]})
        elif m.get("tool_calls"):
            wire.append({"role": "assistant", "content": m["content"], "tool_calls": [{"function": {"name": c["name"], "arguments": c["args"]}} for c in m["tool_calls"]]})
        else:
            wire.append({"role": m["role"], "content": m["content"]})
    body = {"model": settings.agent_model, "messages": wire, "tools": _specs(), "think": False, "stream": True, "keep_alive": "5m",
            "options": {"num_ctx": settings.agent_num_ctx, "temperature": 0.2}}
    content, calls = "", []
    with client.stream("POST", "/api/chat", json=body) as resp:
        if resp.status_code != 200:
            raise AgentError(f"El modelo respondió {resp.status_code}.")
        for line in resp.iter_lines():
            if not line:
                continue
            part = json.loads(line)
            if part.get("error"):
                raise AgentError("El modelo falló al responder.")
            msg = part.get("message") or {}
            if msg.get("content"):
                content += msg["content"]
                yield {"type": "delta", "text": msg["content"]}
            calls += [(c["function"]["name"], _parse_args(c["function"].get("arguments"))) for c in msg.get("tool_calls") or []]
    yield {"type": "_message", "content": content, "calls": calls}


def _openai(client: httpx.Client, messages: list[dict]) -> Iterator[dict]:
    wire = []
    for m in messages:
        if m["role"] == "tool":
            wire.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        elif m.get("tool_calls"):
            wire.append({"role": "assistant", "content": m["content"] or None, "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}} for c in m["tool_calls"]]})
        else:
            wire.append({"role": m["role"], "content": m["content"]})
    resp = client.post("chat/completions", json={"model": settings.agent_model, "messages": wire, "tools": _specs()})
    if resp.status_code != 200:
        raise AgentError("El proveedor rechazó la llave del agente." if resp.status_code in (401, 403) else f"El modelo respondió {resp.status_code}.")
    msg = resp.json()["choices"][0]["message"]
    if msg.get("content"):
        yield {"type": "delta", "text": msg["content"]}
    yield {"type": "_message", "content": msg.get("content") or "",
           "calls": [(c["function"]["name"], _parse_args(c["function"].get("arguments"))) for c in msg.get("tool_calls") or []]}


def warm_up() -> None:
    """Carga el modelo local con las instrucciones y herramientas ya leídas: la primera respuesta sale mucho antes."""
    if settings.agent_provider != "ollama":
        return
    body = {"model": settings.agent_model, "messages": [{"role": "system", "content": _system()}, {"role": "user", "content": "Hola"}], "tools": _specs(),
            "think": False, "stream": False, "keep_alive": "5m", "options": {"num_ctx": settings.agent_num_ctx, "temperature": 0.2, "num_predict": 1}}
    try:
        with _client() as client:
            client.post("/api/chat", json=body)
    except httpx.HTTPError:
        pass  # si falla, la conversación mostrará el error


def _execute(call: dict, approved: bool) -> tuple[dict, dict]:
    """Ejecuta una llamada y devuelve (mensaje para el modelo, evento para la consola)."""
    t = tools.REGISTRY.get(call["name"])
    try:
        result = tools.call(call["name"], call["args"], actor="Agente", source="agente", scope="total" if approved else "edicion")
        content, ok = json.dumps(result, ensure_ascii=False), True
    except tools.ToolError as exc:
        content, ok = str(exc), False
    if len(content) > 5000:
        content = content[:5000] + "… (recortado)"
    message = {"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": content if ok else f"Error: {content}"}
    return message, {"type": "tool", "id": call["id"], "name": call["name"], "title": t.title if t else call["name"], "args": call["args"], "ok": ok, "result": content}


def _trim(history: list[dict]) -> list[dict]:
    """Conserva los últimos turnos completos: nunca deja un resultado sin su llamada."""
    starts = [i for i, m in enumerate(history) if m["role"] == "user"]
    return history[starts[-8]:] if len(starts) > 8 else history


def run(history: list[dict], decisions: dict[str, bool]) -> Iterator[dict]:
    """Genera eventos: delta, tool, approval, error y done (con los mensajes nuevos que el navegador guarda)."""
    new: list[dict] = []
    try:
        answered = {m.get("tool_call_id") for m in history if m["role"] == "tool"}
        last = next((m for m in reversed(history) if m["role"] == "assistant"), None)
        for call in (last or {}).get("tool_calls") or []:
            if call["id"] in answered:
                continue
            if decisions.get(call["id"]):
                message, event = _execute(call, approved=True)
                yield event
            else:
                message = {"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": "El usuario NO aprobó esta acción. No se hizo."}
            new.append(message)
        if not new and (not history or history[-1]["role"] != "user"):
            raise AgentError("Falta el mensaje.")
        # Los resultados deben ir junto a su llamada, antes de cualquier mensaje posterior del usuario.
        base = list(history)
        if new and base[-1]["role"] == "user":
            raise AgentError("Primero aprueba o rechaza la acción pendiente.")

        speak = _ollama if settings.agent_provider == "ollama" else _openai
        with _client() as client:
            for _ in range(MAX_STEPS):
                reply: dict = {}
                for event in speak(client, [{"role": "system", "content": _system()}, *_trim(base + new)]):
                    if event["type"] == "_message":
                        reply = event
                    else:
                        yield event
                calls = [{"id": uuid7(), "name": n, "args": a} for n, a in reply.get("calls", [])]
                new.append({"role": "assistant", "content": reply.get("content", ""), **({"tool_calls": calls} if calls else {})})
                if not calls:
                    if not reply.get("content", "").strip():
                        yield {"type": "error", "text": "El modelo no respondió nada. Intenta con otra frase."}
                    break
                pending = []
                for call in calls:
                    if needs_approval(call["name"], call["args"]):
                        pending.append({**call, "title": tools.REGISTRY[call["name"]].title})
                        continue
                    message, event = _execute(call, approved=False)
                    new.append(message)
                    yield event
                if pending:
                    yield {"type": "approval", "calls": pending}
                    break
            else:
                yield {"type": "error", "text": f"Me detuve después de {MAX_STEPS} pasos. Pídelo en partes más pequeñas."}
    except AgentError as exc:
        yield {"type": "error", "text": str(exc)}
    except httpx.TimeoutException:
        yield {"type": "error", "text": "El modelo tardó demasiado en responder."}
    except (httpx.HTTPError, KeyError, ValueError):
        yield {"type": "error", "text": "No pude comunicarme con el modelo."}
    yield {"type": "done", "messages": new}
