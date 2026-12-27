"""Período de facturación: por defecto, el mes anterior a la fecha de consulta."""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime

MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
         "Septiembre", "Octubre", "Noviembre", "Diciembre"]


def periodo_anterior(hoy: date | None = None) -> str:
    hoy = hoy or date.today()
    y, m = (hoy.year, hoy.month - 1) if hoy.month > 1 else (hoy.year - 1, 12)
    return f"{y:04d}-{m:02d}"


def validar_periodo(p: str | None) -> str:
    if not p:
        return periodo_anterior()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", p):
        raise ValueError("Período inválido (formato AAAA-MM)")
    return p


def mes_anio(p: str) -> tuple[str, str]:
    """'2026-08' → ('Agosto', '2026') tal como aparecen en los combos de Conexia."""
    y, m = p.split("-")
    return MESES[int(m) - 1], y


def etiqueta(p: str) -> str:
    mes, anio = mes_anio(p)
    return f"{mes} {anio}"


def fecha_presentacion(procesamiento: date | None = None) -> datetime:
    """Último día del mes anterior a la fecha de procesamiento (regla del template EVWEB)."""
    p = periodo_anterior(procesamiento)
    y, m = map(int, p.split("-"))
    return datetime(y, m, calendar.monthrange(y, m)[1], 0, 0)
