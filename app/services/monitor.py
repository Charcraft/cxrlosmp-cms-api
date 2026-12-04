"""Comprobaciones reales contra internet: sitios de los proyectos, enlaces y actividad de GitHub."""
import asyncio
import ipaddress
import logging
import re
import socket
import time
from datetime import timedelta
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import delete, select

from app.config import settings
from app.db import SessionLocal
from app.ids import aware, now_utc
from app.models import Project, RepoActivity, SiteCheck

log = logging.getLogger("cms.monitor")
_UA = {"User-Agent": "CXRLOSMP-CMS-monitor/1.0"}
_OWN_HOSTS = {urlsplit(o).hostname for o in settings.cors_origins}


def _public(url: str) -> bool:
    """Evita que una URL guardada en el CMS apunte a servicios internos del servidor."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    if parts.hostname in _OWN_HOSTS and parts.scheme == "https":
        return True
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return True  # no resuelve: la petición fallará y se registra como caída
    return all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def probe(url: str) -> dict:
    """GET con redirecciones revisadas una por una. No descarga el cuerpo."""
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=15, headers=_UA, follow_redirects=False) as client:
            for _ in range(6):
                if not _public(url):
                    return {"ok": False, "status_code": None, "ms": None, "error": "La dirección no es pública"}
                with client.stream("GET", url) as resp:
                    if resp.is_redirect and resp.headers.get("location"):
                        url = urljoin(url, resp.headers["location"])
                        continue
                    ms = (time.perf_counter() - started) * 1000
                    ok = resp.status_code < 400
                    return {"ok": ok, "status_code": resp.status_code, "ms": round(ms, 1), "error": None if ok else f"Respondió {resp.status_code}"}
        return {"ok": False, "status_code": None, "ms": None, "error": "Demasiadas redirecciones"}
    except httpx.TimeoutException:
        return {"ok": False, "status_code": None, "ms": None, "error": "No respondió en 15 segundos"}
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return {"ok": False, "status_code": None, "ms": None, "error": "No se pudo conectar"}


def check_sites() -> int:
    with SessionLocal() as db:
        targets = [(p.project_id, p.url) for p in db.scalars(select(Project).where(Project.url.is_not(None)))]
        for project_id, url in targets:
            db.add(SiteCheck(project_id=project_id, at=now_utc(), **probe(url)))
            db.commit()
        db.execute(delete(SiteCheck).where(SiteCheck.at < now_utc() - timedelta(days=90)))
        db.commit()
    return len(targets)


def refresh_repos() -> int:
    """Commits por semana. GitHub responde 202 mientras calcula: se vuelve a intentar en la siguiente vuelta."""
    done = 0
    with SessionLocal() as db:
        for p in list(db.scalars(select(Project).where(Project.repo_url.is_not(None)))):
            match = re.match(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", p.repo_url or "")
            current = db.get(RepoActivity, p.project_id)
            if not match or (current and now_utc() - aware(current.fetched_at) < timedelta(hours=6) and current.weeks):
                continue
            try:
                resp = httpx.get(f"https://api.github.com/repos/{match[1]}/{match[2]}/stats/participation", timeout=20, headers=_UA)
            except httpx.HTTPError:
                continue
            if resp.status_code != 200:
                continue
            row = current or RepoActivity(project_id=p.project_id)
            row.weeks, row.fetched_at = resp.json().get("all") or [], now_utc()
            db.add(row)
            db.commit()
            done += 1
    return done


async def loop() -> None:
    while True:
        for job in (check_sites, refresh_repos):
            try:
                await asyncio.to_thread(job)
            except Exception:  # una revisión fallida no detiene las siguientes
                log.exception("Falló %s", job.__name__)
        await asyncio.sleep(settings.monitor_minutes * 60)
