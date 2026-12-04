"""cms-core-api — API de gestión de contenido y orquestación editorial de CXRLOSMP.

Administra la landing profesional, el blog personal y los negocios/proyectos.
No sirve contenido al público: el pipeline estático lee /pipeline/snapshot y compila los sitios.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.db import Base, SessionLocal, engine
from app.routers import documents, projects, system, templates
from app.seed import seed_if_empty


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_if_empty(db)
    yield


app = FastAPI(
    title="CXRLOSMP CMS — cms-core-api",
    version="1.0.0",
    summary="Plantillas, documentos por bloques, ciclo editorial, negocios y proyectos.",
    lifespan=lifespan,
    openapi_tags=[
        {"name": "Sesión", "description": "Inicio de sesión del administrador (JWT)."},
        {"name": "Panel", "description": "Resumen para la consola."},
        {"name": "Plantillas", "description": "Estructura, contrato de metadatos y política de edición."},
        {"name": "Documentos", "description": "Blog, landing y CV: lienzo por bloques y ciclo editorial."},
        {"name": "Negocios y proyectos", "description": "Lo que construyes y despliegas; la landing muestra los destacados."},
        {"name": "Pipeline estático", "description": "Lectura de publicaciones para compilar los sitios (token de servicio)."},
        {"name": "Simulador de vecinos", "description": "Servicio analítico simulado para desarrollo."},
        {"name": "Sistema", "description": "Salud del servicio."},
    ],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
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


for module in (system, templates, documents, projects):
    app.include_router(module.router)
