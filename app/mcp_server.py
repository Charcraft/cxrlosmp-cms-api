"""Servidor MCP por HTTP en /mcp. Cada conexión usa una llave creada en la consola, con su alcance."""
import asyncio
import hashlib
import json
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import select
from starlette.responses import JSONResponse

from app.db import SessionLocal
from app.ids import aware, now_utc
from app.models import ApiToken
from app.services import tools

INSTRUCTIONS = (
    "CMS de CXRLOSMP: blog, landing, negocios, dinero, visitas y tareas. Empieza con «resumen». "
    "Los datos son reales: si algo viene vacío, dilo; no lo estimes. "
    "Escribe contenido solo con hechos que haya dado el usuario y pide su confirmación antes de publicar, archivar o eliminar."
)


@dataclass(frozen=True)
class Identity:
    name: str
    scope: str


_identity: ContextVar[Identity | None] = ContextVar("mcp_identity", default=None)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(header: str) -> Identity | None:
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.startswith("cms_"):
        return None
    with SessionLocal() as db:
        row = db.scalar(select(ApiToken).where(ApiToken.digest == digest(token.strip())))
        if row is None:
            return None
        now = now_utc()
        if row.last_used_at is None or now - aware(row.last_used_at) > timedelta(minutes=1):
            row.last_used_at = now
            db.commit()
        return Identity(row.name, row.scope)


def _who(ctx) -> Identity:
    """La identidad viaja en la petición HTTP: el SDK atiende en otra tarea y el ContextVar puede no llegar."""
    request = getattr(ctx, "request", None)
    identity = request.scope.get("cms_identity") if request is not None else _identity.get()
    if identity is None:
        raise PermissionError("Conexión sin identificar.")
    return identity


async def _list_tools(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=[
        types.Tool(name=t.name, title=t.title, description=t.description, input_schema=t.schema, annotations=types.ToolAnnotations(
            title=t.title, read_only_hint=t.scope == "lectura", destructive_hint=t.scope == "total",
            open_world_hint=t.name in ("revisar_enlaces", "estado_sitios")))
        for t in tools.available(_who(ctx).scope)
    ])


async def _call_tool(ctx, params) -> types.CallToolResult:
    who = _who(ctx)
    try:
        result = await asyncio.to_thread(tools.call, params.name, params.arguments or {}, actor=f"MCP · {who.name}", source="mcp", scope=who.scope)
    except tools.ToolError as exc:
        return types.CallToolResult(content=[types.TextContent(type="text", text=str(exc))], is_error=True)
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))])


server = Server("cxrlosmp-cms", title="CXRLOSMP CMS", version="1.1.0", instructions=INSTRUCTIONS, on_list_tools=_list_tools, on_call_tool=_call_tool)


class McpEndpoint:
    """App ASGI: revisa la llave y entrega la petición al SDK. Sin sesiones en memoria."""

    manager: StreamableHTTPSessionManager | None = None

    def new_manager(self) -> StreamableHTTPSessionManager:
        # La protección contra DNS rebinding protege servidores locales sin llave; aquí toda petición lleva Bearer.
        self.manager = StreamableHTTPSessionManager(server, json_response=True, stateless=True, max_request_body_size=1024 * 1024,
                                                    security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False))
        return self.manager

    async def __call__(self, scope, receive, send) -> None:
        header = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
        identity = await asyncio.to_thread(authenticate, header)
        if identity is None:
            await JSONResponse({"detail": "Llave MCP inválida. Crea una en la consola, en Agente y MCP."}, status_code=401,
                               headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
            return
        if scope["method"] != "POST":  # sin sesiones no hay canal abierto por GET
            await JSONResponse({"detail": "Usa POST."}, status_code=405, headers={"Allow": "POST"})(scope, receive, send)
            return
        scope["cms_identity"] = identity
        reset = _identity.set(identity)
        try:
            await self.manager.handle_request(scope, receive, send)
        finally:
            _identity.reset(reset)


endpoint = McpEndpoint()
