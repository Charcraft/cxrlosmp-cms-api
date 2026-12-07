"""Biblioteca de medios, etiquetas del blog y resumen en palabras para la consola."""
import struct
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.ids import iso, uuid7
from app.models import ContentType, Document, DocStatus, Media
from app.schemas import MediaOut, MediaPatch
from app.security import require_admin
from app.services import summary

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_admin)])
files_router = APIRouter()

# Solo imágenes rasterizadas: SVG puede llevar scripts y no se acepta.
_KINDS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}


def _media_dir() -> Path:
    d = Path(settings.media_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def sniff(data: bytes) -> str | None:
    """Tipo real según los primeros bytes (no se confía en el nombre ni en el encabezado)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def dimensions(data: bytes, mime: str) -> tuple[int | None, int | None]:
    try:
        if mime == "image/png":
            return struct.unpack(">II", data[16:24])
        if mime == "image/gif":
            return struct.unpack("<HH", data[6:10])
        if mime == "image/webp":
            chunk = data[12:16]
            if chunk == b"VP8X":
                w = int.from_bytes(data[24:27], "little") + 1
                h = int.from_bytes(data[27:30], "little") + 1
                return w, h
            if chunk == b"VP8L":
                b = int.from_bytes(data[21:25], "little")
                return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
            if chunk == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return w & 0x3FFF, h & 0x3FFF
        if mime == "image/jpeg":
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    except (struct.error, IndexError):
        pass
    return None, None


def _url(m: Media) -> str:
    return f"{settings.media_url.rstrip('/')}/{m.filename}"


def _usage(db: Session) -> dict[str, list[str]]:
    """Dónde se usa cada archivo: busca su nombre en los bloques IMAGE de todos los documentos."""
    used: dict[str, list[str]] = {}
    for d in db.scalars(select(Document).where(Document.status != DocStatus.ARCHIVADO)):
        for b in d.canvas_blocks or []:
            if b.get("block_type") == "IMAGE":
                name = str((b.get("content_payload") or {}).get("src", "")).rsplit("/", 1)[-1]
                used.setdefault(name, []).append(d.title)
    return used


def _out(m: Media, used: dict[str, list[str]]) -> dict:
    return {"media_id": m.media_id, "url": _url(m), "original_name": m.original_name, "mime": m.mime, "size": m.size,
            "width": m.width, "height": m.height, "alt": m.alt, "created_at": iso(m.created_at),
            "used_in": sorted(set(used.get(m.filename, [])))}


@router.get("/media", response_model=list[MediaOut], tags=["Medios"], summary="Listar la biblioteca de imágenes")
def list_media(db: Session = Depends(get_db)):
    used = _usage(db)
    return [_out(m, used) for m in db.scalars(select(Media).order_by(Media.media_id.desc()))]


@router.post("/media", status_code=201, response_model=MediaOut, tags=["Medios"], summary="Subir una imagen",
             openapi_extra={"requestBody": {"required": True, "content": {m: {"schema": {"type": "string", "format": "binary"}} for m in _KINDS}}})
async def upload_media(request: Request, name: str = Query(..., max_length=160), alt: str = Query("", max_length=200),
                       db: Session = Depends(get_db)):
    """El cuerpo es el archivo tal cual (sin formulario). PNG, JPG, WebP o GIF; máximo MEDIA_MAX_MB."""
    limit = settings.media_max_mb * 1024 * 1024
    declared = int(request.headers.get("content-length") or 0)
    if declared > limit:
        raise HTTPException(413, f"La imagen pesa más de {settings.media_max_mb} MB.")
    data = await request.body()
    if not data:
        raise HTTPException(422, "No llegó ningún archivo.")
    if len(data) > limit:
        raise HTTPException(413, f"La imagen pesa más de {settings.media_max_mb} MB.")
    mime = sniff(data)
    if mime is None:
        raise HTTPException(415, "Solo se aceptan imágenes PNG, JPG, WebP o GIF.")
    width, height = dimensions(data, mime)
    m = Media(filename=f"{uuid7()}.{_KINDS[mime]}", original_name=Path(name).name[:160], mime=mime, size=len(data),
              width=width, height=height, alt=alt.strip())
    (_media_dir() / m.filename).write_bytes(data)
    db.add(m)
    db.commit()
    return _out(m, {})


@router.patch("/media/{media_id}", response_model=MediaOut, tags=["Medios"], summary="Cambiar el texto alternativo")
def patch_media(media_id: str, body: MediaPatch, db: Session = Depends(get_db)):
    m = db.get(Media, media_id)
    if m is None:
        raise HTTPException(404, "La imagen no existe.")
    m.alt = body.alt.strip()
    db.commit()
    return _out(m, _usage(db))


@router.delete("/media/{media_id}", status_code=204, tags=["Medios"], summary="Borrar una imagen sin usar")
def delete_media(media_id: str, db: Session = Depends(get_db)):
    m = db.get(Media, media_id)
    if m is None:
        raise HTTPException(404, "La imagen no existe.")
    used = _usage(db).get(m.filename)
    if used:
        raise HTTPException(409, f"La imagen se usa en: {', '.join(sorted(set(used)))}. Quítala de ahí primero.")
    (_media_dir() / m.filename).unlink(missing_ok=True)
    db.delete(m)
    db.commit()
    return Response(status_code=204)


@files_router.get("/media/{filename}", include_in_schema=False)
def media_file(filename: str):
    """Solo para desarrollo local: en producción nginx sirve /cms/media/ directo de la carpeta."""
    if "/" in filename or "\\" in filename or filename.startswith("."):
        raise HTTPException(404)
    path = _media_dir() / filename
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable"})


@router.get("/tags", tags=["Documentos"], summary="Etiquetas del blog con cuántas entradas tiene cada una")
def tags(db: Session = Depends(get_db)):
    total, published = Counter(), Counter()
    for d in db.scalars(select(Document).where(Document.content_type == ContentType.DEV_BLOG)):
        tag = str((d.metadata_values or {}).get("canonical_tag") or "").strip().lower().lstrip("#")
        if tag:
            total[tag] += 1
            published[tag] += d.status == DocStatus.PUBLICADO
    return [{"tag": t, "total": n, "publicadas": published[t]} for t, n in total.most_common()]


@router.get("/insights/summary", tags=["Estadísticas y negocio"], summary="Resumen en palabras: qué pasó y qué hacer")
def insights_summary(days: int = Query(7, ge=1, le=365), db: Session = Depends(get_db)):
    return summary.build(db, days)
