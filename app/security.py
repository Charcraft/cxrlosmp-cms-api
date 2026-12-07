"""Autenticación del administrador (JWT) y tokens de servicio para los vecinos."""
import hmac
import sys
from datetime import timedelta

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.ids import now_utc

_bearer = HTTPBearer(auto_error=False)
_DEV_PASSWORD = "admin-local"  # solo cuando no hay ADMIN_PASSWORD_HASH (entorno local)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


# Roles: "admin" hace todo; "lector" puede ver toda la consola pero no cambia nada (cuenta de demostración).
ROLES = ("admin", "lector")
_READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def verify_user(email: str, password: str) -> str | None:
    """Devuelve el rol si las credenciales son correctas."""
    email = email.strip().lower()
    if hmac.compare_digest(email, settings.admin_email.lower()):
        if settings.admin_password_hash:
            return "admin" if bcrypt.checkpw(password.encode(), settings.admin_password_hash.encode()) else None
        return "admin" if hmac.compare_digest(password, _DEV_PASSWORD) else None
    if settings.demo_email and settings.demo_password_hash and hmac.compare_digest(email, settings.demo_email.lower()):
        return "lector" if bcrypt.checkpw(password.encode(), settings.demo_password_hash.encode()) else None
    return None


def verify_admin(email: str, password: str) -> bool:
    return verify_user(email, password) == "admin"


def create_token(subject: str, role: str = "admin") -> tuple[str, int]:
    expires = settings.jwt_minutes * 60
    payload = {"sub": subject, "role": role, "exp": now_utc() + timedelta(seconds=expires)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256"), expires


def decode_session(token: str) -> dict:
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "La sesión expiró. Vuelve a iniciar sesión.")
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token inválido.")
    if data.get("role") not in ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin permisos.")
    return data


def require_admin(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> str:
    """Protege la consola. El rol lector solo pasa en lecturas (GET); cualquier cambio exige admin."""
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta el token de acceso.")
    data = decode_session(creds.credentials)
    if data["role"] != "admin" and request.method not in _READ_METHODS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cuenta de solo lectura: puedes ver todo, pero no hacer cambios.")
    return str(data["sub"])


def session_role(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta el token de acceso.")
    return decode_session(creds.credentials)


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
