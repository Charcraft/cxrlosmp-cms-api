# CXRLOSMP CMS · API (`cms-core-api`)

API del CMS personal de Carlos Martínez (CXRLOSMP). Administra la **landing**, el **blog personal** (estilo chat SNS de Persona 5 Royal) y los **negocios y proyectos**: dinero, visitas, sitios y tareas. Se maneja desde la consola, con un agente o por **MCP**.

> El CMS **no sirve contenido al público**. Solo guarda, revisa y aprueba. Cuando algo se publica, avisa a un pipeline que compila el blog y la landing como sitios estáticos.

- Frontend (consola + blog): repositorio `cxrlosmp-cms-web`.
- Contrato completo: [`docs/openapi.json`](docs/openapi.json) (OpenAPI 3.1) y Swagger en `/docs` con el servidor corriendo.
- Arquitectura y flujo de datos: [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md).

**En línea:** [documentación interactiva](https://cxrlosmpserver.tail499242.ts.net:10000/cms/docs) · [consola](https://cxrlosmpserver.tail499242.ts.net:10000/cms/) · [blog](https://cxrlosmpserver.tail499242.ts.net:10000/cms/blog/)

## Stack

| Capa | Tecnología |
| --- | --- |
| HTTP | FastAPI 0.141 + Uvicorn |
| Datos | SQLAlchemy 2.1 · SQLite en local, PostgreSQL en producción (`DATABASE_URL`) |
| Contratos | Pydantic 2 |
| Seguridad | JWT HS256 (PyJWT) para el administrador, bcrypt, tokens de servicio para pipeline y agente |
| Agente y MCP | SDK oficial `mcp` 2.3 (Streamable HTTP) · Ollama o cualquier API compatible con OpenAI |
| Pruebas | pytest (25 pruebas) |

## Correr en local

```bash
python -m venv .venv && .venv\Scripts\activate     # Windows (en Linux/macOS: source .venv/bin/activate)
pip install -r requirements-dev.txt
cp .env.example .env                                # opcional en local
uvicorn app.main:app --reload --port 8000
```

- Swagger: http://localhost:8000/docs
- Al iniciar crea las tablas y carga el contenido inicial (plantillas, landing, 3 entradas y 8 proyectos).
- Sin `ADMIN_PASSWORD_HASH`, el acceso local es `admin@cxrlosmp.dev` / `admin-local`. En producción genera un hash con `python -m app.security hash "tu-contraseña"`.

Pruebas:

```bash
pytest -q
```

## Variables de entorno

| Variable | Uso |
| --- | --- |
| `DATABASE_URL` | `sqlite:///./cms.db` en local; `postgresql://…` en producción |
| `JWT_SECRET` | Secreto largo para firmar sesiones |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD_HASH` | Cuenta única del administrador |
| `BUILD_TOKEN` | Token del pipeline estático para leer la instantánea |
| `AGENT_TOKEN` | Token del agente experto para el callback de revisión |
| `PIPELINE_HOOK_URL` | Webhook del pipeline (Vercel/Netlify deploy hook). Vacío = no se llama |
| `DEMO_EMAIL` / `DEMO_PASSWORD_HASH` | Cuenta de **solo lectura** (rol `lector`): ve toda la consola, cualquier cambio responde 403. Vacías = desactivada |
| `MEDIA_DIR` / `MEDIA_URL` / `MEDIA_MAX_MB` | Biblioteca de imágenes: carpeta, ruta pública (nginx sirve `/cms/media/`) y tamaño máximo (5 MB) |
| `INGEST_TOKEN` | Token con el que un negocio conectado entrega sus datos. Vacío = desactivado |
| `CMS_TIMEZONE` | Zona horaria de las estadísticas (`America/Mexico_City`) |
| `MONITOR_MINUTES` | Cada cuánto se revisan los sitios y GitHub. `0` = apagado |
| `AGENT_PROVIDER` | `ollama`, `openai` (API compatible) o vacío para apagar el agente de la consola |
| `AGENT_MODEL`, `AGENT_BASE_URL`, `AGENT_API_KEY` | Modelo, dirección (con `/v1/` al final si es `openai`) y llave |
| `AGENT_UDS`, `AGENT_NUM_CTX` | Solo Ollama: socket Unix para llegar al modelo y tamaño de contexto |
| `CORS_ORIGINS` | Orígenes permitidos de la consola, separados por coma |

## Despliegue

Los dos repositorios van juntos, en carpetas llamadas `cms-api` y `cms-web`:

```bash
git clone https://github.com/Charcraft/cxrlosmp-cms-api.git cms-api
git clone https://github.com/Charcraft/cxrlosmp-cms-web.git cms-web
cd cms-api/deploy
docker compose up -d --build
```

Antes hay que crear tres archivos en `deploy/` (están fuera de git):

| Archivo | Variables |
| --- | --- |
| `db.env` | `POSTGRES_USER=cms`, `POSTGRES_DB=cms`, `POSTGRES_PASSWORD` |
| `api.env` | Las de la tabla anterior, con `DATABASE_URL=postgresql://cms:…@db:5432/cms` y `PIPELINE_HOOK_URL=http://builder:3000/hook`. El hash bcrypt va entre comillas simples. |
| `builder.env` | `CMS_API_URL=http://api:8000`, `BUILD_TOKEN`, `VITE_BASE=/cms/`, `VITE_API_URL=/cms` |

Servicios del usuario en el servidor (`deploy/systemd/`, se enlazan en `~/.config/systemd/user/`):

| Unidad | Para qué |
| --- | --- |
| `cms-ollama.socket` | Deja que el contenedor use el modelo local por un socket, sin abrir Ollama a la red |
| `cms-relevo.timer` | Sincroniza Relevo cada 10 minutos (`sync_relevo.py`; necesita `sync.env` con `INGEST_TOKEN`) |
| `cms-backup.timer` | Respaldo diario de la base en `~/cxrlosmp-cms/respaldos` (conserva 14) |

nginx escucha solo en `127.0.0.1:8790`; el HTTPS público lo pone Tailscale Funnel en la ruta `/cms`. Para actualizar: `git pull` en ambos repositorios y `docker compose up -d --build`.

## Modelo

**Template** (plantilla): reglas de un tipo de contenido.
`template_id` (UUIDv7), `name`, `target_type` (`DEV_BLOG`, `LANDING_PAGE`, `LANDING_CV`), `is_default`, `allow_published_edit`, `metadata_contract[]` (`field_key`, `expected_type` STRING/INT/BOOLEAN/URL, `is_required`), `layout_structure`.

**Document**: `document_id` (UUIDv7), `title`, `slug`, `content_type`, `status`, `template_id`, `frozen_template`, `metadata_values`, `canvas_blocks[]`, `latest_review`, `published_at`.
Bloques: `HEADING`, `PARAGRAPH`, `CODE`, `IMAGE` (alt obligatorio), `QUOTE`, `LIST`, `SECTION`.

**Project** (extensión propia): negocios y proyectos que se muestran en la landing. `kind` (`NEGOCIO`/`PROYECTO`), `status` (`IDEA`, `EN_DESARROLLO`, `DESPLEGADO`, `PAUSADO`), `url`, `repo_url`, `stack[]`, `featured_on_landing`.

**Movement**, **Order**, **Visit**, **SiteCheck**, **RepoActivity**: ingresos y gastos, pedidos, visitas, revisiones de sitios y commits. **Task**: pendientes. **ApiToken** y **Activity**: llaves MCP (solo su huella) y bitácora de cambios.

### Estadísticas: de dónde sale cada dato

No hay cifras simuladas. Si falta un dato, la API devuelve `null` o una lista vacía y la consola lo dice.

| Dato | Origen |
| --- | --- |
| Ingresos y gastos | Capturados en la consola, aprobados al agente o entregados por un negocio conectado |
| Pedidos, por cobrar, tiempo de entrega | Negocio conectado. Se guarda servicio, estado, precio y fechas; nunca datos de clientes |
| Visitas | Medición propia sin cookies. Guarda una huella que cambia cada día, no la IP; respeta DNT/GPC y descarta bots |
| Disponibilidad | Petición real a cada `url` de proyecto |
| Commits | API pública de GitHub |
| Tiempo de lectura de una entrada | Palabras entre 200 por minuto |

### Ciclo editorial

```
BORRADOR ──submit-review──▶ EN_REVISION ──publish──▶ PUBLICADO ──archive──▶ ARCHIVADO (terminal)
   ▲                            │
   └──── editar (PUT) ──────────┘
```

Reglas que la API hace cumplir:

1. Siempre existe al menos una plantilla y exactamente una predeterminada por tipo.
2. Al publicar se guarda `frozen_template`: cambiar la plantilla después no altera lo publicado.
3. Lo publicado solo se edita si su plantilla congelada tiene `allow_published_edit = true`; cada edición vuelve a avisar al pipeline.
4. Solo los borradores se eliminan; las publicaciones se archivan. Archivado es terminal.
5. No se publica si faltan metadatos obligatorios del contrato (422). Si la revisión dejó observaciones, publicar pide `override_review_warnings: true` (409).

## Endpoints

Todos bajo `/api/v1` salvo `/health`. Autenticación: `Authorization: Bearer <token>`.

| Método | Ruta | Auth | Descripción |
| --- | --- | --- | --- |
| GET | `/health` | — | Estado del servicio |
| POST | `/auth/login` | — | Inicia sesión, devuelve JWT |
| GET | `/auth/me` | admin | Usuario de la sesión |
| GET | `/dashboard` | admin | Conteos por estado/tipo y cambios recientes |
| GET | `/templates` | admin | Lista paginada por cursor |
| POST | `/templates` | admin | Crear plantilla |
| PUT | `/templates/{id}` | admin | Actualizar (tipo inmutable) |
| DELETE | `/templates/{id}` | admin | Eliminar con reasignación de documentos |
| GET | `/documents` | admin | Filtros `content_type`, `status`, `q`; cursor |
| POST | `/documents` | admin | Crear borrador · `Idempotency-Key` |
| GET | `/documents/{id}` | admin | Documento completo |
| PUT | `/documents/{id}` | admin | Editar lienzo y metadatos |
| DELETE | `/documents/{id}` | admin | Eliminar borrador (204) |
| POST | `/documents/{id}/submit-review` | admin | Revisión del agente experto · `Idempotency-Key` |
| POST | `/documents/{id}/review-report` | agente | Callback con observaciones |
| POST | `/documents/{id}/publish` | admin | Congela plantilla y avisa al pipeline · `Idempotency-Key` |
| POST | `/documents/{id}/archive` | admin | Archiva · `Idempotency-Key` |
| GET | `/documents/{id}/metrics` | admin | Visitas medidas de la entrada |
| WS | `/documents/{id}/live-preview?token=` | admin | Sincroniza la vista previa; latido cada 30 s |
| GET/POST | `/projects` | admin | Listar / registrar negocio o proyecto |
| GET/PUT/DELETE | `/projects/{id}` | admin | Leer / actualizar / eliminar |
| GET | `/insights/business` · `/insights/traffic` · `/insights/sites` | admin | Dinero, visitas, sitios y código. `days` de 7 a 730 |
| POST | `/insights/sites/check` | admin | Revisar los sitios ahora |
| GET/POST/DELETE | `/movements` | admin | Ingresos y gastos |
| GET/POST/PATCH/DELETE | `/tasks` | admin | Tareas |
| GET | `/agent` · POST `/agent/chat` | admin | Agente de la consola (respuesta NDJSON) |
| GET/POST/DELETE | `/tokens` | admin | Llaves MCP |
| GET | `/activity` · `/export` | admin | Bitácora y respaldo en JSON |
| POST | `/ingest/{slug}` | integración | Estado completo de un negocio; reemplaza al anterior |
| POST | `/public/visit` | — | Registrar una visita desde un sitio propio |
| POST | `/mcp` (sin `/api/v1`) | llave MCP | Servidor MCP |
| GET | `/pipeline/snapshot` | build | Publicaciones + proyectos destacados para compilar los sitios |

### Paginación

`GET /documents?limit=20&cursor=<id>` devuelve `{ "items": [...], "next_cursor": "<id>|null" }`.

### Idempotencia

Las mutaciones críticas aceptan `Idempotency-Key`. Si el cliente reintenta con la misma llave, la API devuelve la respuesta guardada con el encabezado `Idempotent-Replay: true` y no repite la acción (por ejemplo, no publica dos veces ni dispara dos compilaciones).

### Errores

| Código | Cuándo |
| --- | --- |
| 401 | Sin token o token vencido |
| 404 | El recurso no existe |
| 409 | Transición inválida del ciclo, slug repetido, publicar con observaciones sin confirmar, editar algo archivado |
| 422 | Validación: slug, título, contrato de metadatos, bloque sin `alt`, plantilla de otro tipo |
| 503 | El agente no tiene un modelo configurado |

Cuerpo: `{ "detail": "mensaje legible" }` (o lista de campos en 422).

### Ejemplo

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/login -H "Content-Type: application/json" \
  -d '{"email":"admin@cxrlosmp.dev","password":"admin-local"}' | jq -r .access_token)

curl -X POST localhost:8000/api/v1/documents/$ID/publish \
  -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: $(uuidgen)" \
  -H "Content-Type: application/json" -d '{"override_review_warnings": false}'
```

## Agente y MCP

Los dos usan el mismo registro de 20 herramientas (`app/services/tools.py`), que a su vez llama a las mismas funciones que la API. Un agente no puede saltarse una regla de la consola.

| Permiso | Alcance |
| --- | --- |
| `lectura` | Consultar contenido, dinero, visitas, sitios y tareas |
| `edicion` | Además, crear y editar borradores, tareas, movimientos y proyectos |
| `total` | Además, publicar, archivar, eliminar y cambiar lo publicado |

- **Consola:** el agente se detiene y pide aprobación antes de publicar, archivar, eliminar, tocar algo publicado o registrar dinero.
- **MCP:** crea una llave en *Agente y MCP → Conectar por MCP* y conéctala. Se puede revocar en cualquier momento.

```bash
claude mcp add --scope user --transport http cms-cxrlosmp https://TU-SERVIDOR/cms/mcp --header "Authorization: Bearer cms_…"
```

## Servicios vecinos

| Vecino | Cómo se integra | En local |
| --- | --- | --- |
| Pipeline estático | `POST PIPELINE_HOOK_URL` al publicar/editar/archivar; luego lee `/pipeline/snapshot` con `BUILD_TOKEN` | El script `npm run sync` del frontend hace de pipeline |
| Agente experto de revisión | Recibe el documento y responde en `/review-report` con `AGENT_TOKEN` | Revisor determinista local (`app/services/review_agent.py`): erratas, espacios dobles, palabras repetidas, párrafos largos, imágenes sin alt, saltos de encabezado |
| Negocio conectado | `POST /ingest/{slug}` con `INGEST_TOKEN` | Opcional |

## Estructura

```
app/
  main.py            arranque, CORS, manejo de errores
  config.py          variables de entorno
  db.py, models.py   SQLAlchemy
  schemas.py         contratos Pydantic
  security.py        JWT, bcrypt, tokens de servicio
  idempotency.py     respuestas repetibles
  seed.py            datos de ejemplo
  routers/           templates, documents, projects, system
  services/          documentos, agente de revisión, vecinos
tests/test_api.py    13 pruebas del contrato
docs/                openapi.json, ARQUITECTURA.md, documentacion-api.pdf (entrega escolar de la versión 1.0)
```
