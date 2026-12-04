# Arquitectura

## Vista general

```mermaid
flowchart LR
  A[Consola del CMS<br/>React + Vite] -- JWT · REST --> API[cms-core-api<br/>FastAPI]
  A -- WebSocket vista previa --> API
  API --> DB[(PostgreSQL / SQLite)]
  API -- publicar: webhook --> P[Pipeline estático]
  P -- BUILD_TOKEN · /pipeline/snapshot --> API
  P --> B[Blog SNS estático]
  P --> L[Landing estática]
  API -- revisar --> R[Agente experto]
  R -- AGENT_TOKEN · /review-report --> API
  R[Negocio conectado: Relevo] -- cifras cada 10 min --> API
  B2[Lectores del blog] -- visita sin cookies --> API
  AG[Agente de la consola] --> H[Registro de herramientas]
  MCP[Clientes MCP] -- llave con permiso --> H
  H --> API
  V((Visitantes)) --> B
  V --> L
```

Los visitantes nunca tocan la API: leen archivos estáticos. Si la API se cae, el blog y la landing siguen en pie.

## Publicar una entrada

```mermaid
sequenceDiagram
  participant C as Consola
  participant API
  participant RA as Agente de revisión
  participant P as Pipeline
  C->>API: PUT /documents/{id} (borrador)
  C->>API: POST /submit-review (Idempotency-Key)
  API->>RA: documento
  RA-->>API: observaciones
  API-->>C: EN_REVISION + findings
  C->>API: POST /publish (override si hay observaciones)
  API->>API: valida contrato, congela plantilla
  API->>P: webhook
  P->>API: GET /pipeline/snapshot (BUILD_TOKEN)
  P-->>P: compila blog y landing
```

## Decisiones

| Decisión | Motivo |
| --- | --- |
| UUIDv7 | Ordenables por tiempo: el cursor de paginación es el propio id |
| `frozen_template` | Lo publicado no cambia si alguien edita la plantilla después |
| Idempotency-Key | Un reintento de red no publica dos veces ni dispara dos compilaciones |
| Sitios estáticos | Rápidos, baratos y sin exponer la base de datos |
| Projects como recurso propio | La landing muestra negocios y proyectos sin escribirlos como bloques |
| Revisor local | Sustituye al agente de revisión externo mientras no exista; la interfaz es la misma |
| Un solo registro de herramientas | El agente y MCP comparten herramientas, validación y bitácora |
| Aprobación en la consola | Publicar, eliminar o registrar dinero espera el visto bueno; el modelo no decide solo |
| Estadísticas sin relleno | Sin dato se devuelve `null`. La integración entrega el estado completo, así no quedan copias viejas |
