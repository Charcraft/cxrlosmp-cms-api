"""Configuración leída de variables de entorno (ver .env.example)."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv() -> None:
    """Carga un .env local sin dependencias extra. Las variables reales del sistema ganan."""
    env = Path(__file__).resolve().parent.parent / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./cms.db")
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-solo-local-cambiar-por-un-secreto-largo-de-32+")
    jwt_minutes: int = int(os.getenv("JWT_MINUTES", "480"))
    admin_email: str = os.getenv("ADMIN_EMAIL", "admin@cxrlosmp.dev")
    admin_password_hash: str = os.getenv("ADMIN_PASSWORD_HASH", "")
    build_token: str = os.getenv("BUILD_TOKEN", "dev-build-token")
    agent_token: str = os.getenv("AGENT_TOKEN", "dev-agent-token")
    pipeline_hook_url: str = os.getenv("PIPELINE_HOOK_URL", "")
    # Cuenta de solo lectura para mostrar la consola (p. ej. al profesor). Vacía = desactivada.
    demo_email: str = os.getenv("DEMO_EMAIL", "")
    demo_password_hash: str = os.getenv("DEMO_PASSWORD_HASH", "")
    # Biblioteca de medios: carpeta de archivos y ruta pública con la que se sirven.
    media_dir: str = os.getenv("MEDIA_DIR", "./media")
    media_url: str = os.getenv("MEDIA_URL", "/cms/media/")
    media_max_mb: int = int(os.getenv("MEDIA_MAX_MB", "5"))
    # Integraciones que entregan pagos y pedidos (POST /api/v1/ingest/{slug}). Vacío = desactivado.
    ingest_token: str = os.getenv("INGEST_TOKEN", "")
    timezone: str = os.getenv("CMS_TIMEZONE", "America/Mexico_City")
    # Revisión periódica de sitios y de GitHub. 0 = apagada (pruebas).
    monitor_minutes: int = int(os.getenv("MONITOR_MINUTES", "10"))
    # Agente de la consola. AGENT_PROVIDER: vacío (apagado), 'ollama' u 'openai' (API compatible).
    agent_provider: str = os.getenv("AGENT_PROVIDER", "")
    agent_base_url: str = os.getenv("AGENT_BASE_URL", "http://localhost:11434")
    agent_uds: str = os.getenv("AGENT_UDS", "")
    agent_model: str = os.getenv("AGENT_MODEL", "")
    agent_api_key: str = os.getenv("AGENT_API_KEY", "")
    agent_num_ctx: int = int(os.getenv("AGENT_NUM_CTX", "8192"))  # solo Ollama
    cors_origins: list[str] = field(
        default_factory=lambda: [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
    )
    request_timeout_s: float = 10.0


settings = Settings()
