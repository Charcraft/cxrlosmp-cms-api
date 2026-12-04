"""Fechas en la zona horaria del negocio y periodos para las gráficas."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.config import settings
from app.ids import aware

TZ = ZoneInfo(settings.timezone)


def today() -> date:
    return datetime.now(TZ).date()


def local_day(dt: datetime) -> date:
    return aware(dt).astimezone(TZ).date()


def day_start(day: date) -> datetime:
    """Medianoche local de `day`, en UTC, para comparar contra columnas con hora."""
    return datetime(day.year, day.month, day.day, tzinfo=TZ).astimezone(timezone.utc)


def buckets(start: date, end: date) -> tuple[str, list[date]]:
    """Parte el periodo en días, semanas (lunes) o meses según su largo."""
    span = (end - start).days + 1
    if span <= 14:
        return "dia", [start + timedelta(days=i) for i in range(span)]
    if span <= 120:
        first = start - timedelta(days=start.weekday())
        return "semana", [first + timedelta(days=7 * i) for i in range((end - first).days // 7 + 1)]
    out, cur = [], start.replace(day=1)
    while cur <= end:
        out.append(cur)
        cur = (cur + timedelta(days=32)).replace(day=1)
    return "mes", out


def bucket_of(day: date, unit: str) -> date:
    if unit == "dia":
        return day
    return day - timedelta(days=day.weekday()) if unit == "semana" else day.replace(day=1)
