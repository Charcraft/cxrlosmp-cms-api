"""cms-core-api — API de gestión de contenido y orquestación editorial de CXRLOSMP.

Administra la landing profesional, el blog personal y los negocios/proyectos.
No sirve contenido al público: el pipeline estático lee /pipeline/snapshot y compila los sitios.
"""
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.routing import Route

from app import mcp_server
from app.config import settings
from app.db import Base, SessionLocal, add_missing_columns, engine
from app.routers import agent, business, documents, library, projects, public, system, templates
from app.seed import seed_if_empty
from app.services import monitor, publishing


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    add_missing_columns()
    with SessionLocal() as db:
        seed_if_empty(db)
    watcher = asyncio.create_task(monitor.loop()) if settings.monitor_minutes else None
    scheduler = asyncio.create_task(publishing.loop())  # publica lo programado cuando llega su hora
    async with mcp_server.endpoint.new_manager().run():
        yield
    scheduler.cancel()
    if watcher:
        watcher.cancel()


app = FastAPI(
    title="CXRLOSMP CMS — cms-core-api",
    version="1.2.0",
    summary="Plantillas, documentos por bloques, ciclo editorial, negocios y proyectos.",
    lifespan=lifespan,
    openapi_tags=[
        {"name": "Sesión", "description": "Inicio de sesión del administrador (JWT)."},
        {"name": "Panel", "description": "Resumen para la consola."},
        {"name": "Plantillas", "description": "Estructura, contrato de metadatos y política de edición."},
        {"name": "Documentos", "description": "Blog, landing y CV: lienzo por bloques, ciclo editorial, historial de versiones y publicación programada."},
        {"name": "Medios", "description": "Biblioteca de imágenes: subir, describir (texto alternativo) y borrar las que no se usan."},
        {"name": "Negocios y proyectos", "description": "Lo que construyes y despliegas; la landing muestra los destacados."},
        {"name": "Pipeline estático", "description": "Lectura de publicaciones para compilar los sitios (token de servicio)."},
        {"name": "Estadísticas y negocio", "description": "Dinero, visitas, sitios y tareas. Solo datos registrados o medidos."},
        {"name": "Integraciones", "description": "Un negocio conectado entrega sus pagos y pedidos (token de integración)."},
        {"name": "Medición", "description": "Visitas sin cookies."},
        {"name": "Agente y MCP", "description": "Agente de la consola, llaves para clientes MCP y bitácora. El servidor MCP está en /mcp."},
        {"name": "Sistema", "description": "Salud del servicio."},
    ],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
)


@app.exception_handler(RequestValidationError)
async def validation_handler(_: Request, exc: RequestValidationError):
    """Errores 422 legibles: 'campo: motivo'."""
    messages = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"] if p not in ("body", "query", "path"))
        messages.append(f"{loc}: {err['msg']}" if loc else err["msg"])
    return JSONResponse({"detail": "; ".join(messages)}, status_code=422)


for router in (system.router, templates.router, documents.router, library.router, library.files_router, projects.router, business.router, business.ingest_router, public.router, agent.router):
    app.include_router(router)
app.router.routes.append(Route("/mcp", endpoint=mcp_server.endpoint))
