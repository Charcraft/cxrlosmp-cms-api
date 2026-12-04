"""Autenticación del administrador (JWT) y tokens de servicio para los vecinos."""
import hmac
import sys
from datetime import timedelta

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.ids import now_utc

_bearer = HTTPBearer(auto_error=False)
_DEV_PASSWORD = "admin-local"  # solo cuando no hay ADMIN_PASSWORD_HASH (entorno local)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_admin(email: str, password: str) -> bool:
    if not hmac.compare_digest(email.strip().lower(), settings.admin_email.lower()):
        return False
    if settings.admin_password_hash:
        return bcrypt.checkpw(password.encode(), settings.admin_password_hash.encode())
    return hmac.compare_digest(password, _DEV_PASSWORD)


def create_token(subject: str) -> tuple[str, int]:
    expires = settings.jwt_minutes * 60
    payload = {"sub": subject, "role": "admin", "exp": now_utc() + timedelta(seconds=expires)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256"), expires


def require_admin(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> str:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta el token de acceso.")
    try:
        data = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "La sesión expiró. Vuelve a iniciar sesión.")
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token inválido.")
    if data.get("role") != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin permisos.")
    return str(data["sub"])


def _service_token(expected: str):
    def check(authorization: str | None = Header(default=None)) -> None:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if not token or not hmac.compare_digest(token, expected):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token de servicio inválido.")

    return check


require_build_token = _service_token(settings.build_token)
require_agent_token = _service_token(settings.agent_token)


if __name__ == "__main__":  # python -m app.security hash "contraseña"
    if len(sys.argv) == 3 and sys.argv[1] == "hash":
        print(hash_password(sys.argv[2]))
    else:
        print('Uso: python -m app.security hash "contraseña"')
