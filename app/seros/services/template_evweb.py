"""Template de importación EVWEB (hoja 'ImportacionesEvweb', 22 columnas, igual al ejemplo)."""
from __future__ import annotations

import io
from datetime import datetime
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Font

from ..models import Practica, Profesional
from ..periodo import fecha_presentacion

COLUMNAS = ["matricula", "afiliado_numero", "afiliado_denominacion", "fecha_prestacion", "cod_practica",
            "cantidad", "actuacion", "tipo_facturacion", "honorario", "1er_ayudante", "2do_ayudante", "gasto",
            "modulo", "aparatologia", "id_anticipo", "iva", "numaut", "cuit", "fecha_presentacion",
            "Coseguro", "ModalidadCoseguro", "nroAutorizacion"]
TEXTO = {"matricula", "afiliado_numero", "afiliado_denominacion", "nroAutorizacion"}


def _num(v) -> float:
    return float(v or Decimal("0"))


def fila_template(p: Practica, prof: Profesional | None, f_presentacion: datetime) -> tuple[dict, list[str]]:
    errores = []
    matricula = p.cuenta or (prof.cuenta if prof else None) or ""
    if not matricula:
        errores.append(f"Sin número de cuenta para CUIT {p.cuit}")
    if not p.cod_practica:
        errores.append("Sin código de práctica")
    if not p.fecha_prestacion:
        errores.append("Sin fecha de prestación")
    if not p.afiliado_numero:
        errores.append("Sin número de afiliado")
    cod = int(p.cod_practica) if (p.cod_practica or "").isdigit() else None
    cant = p.cantidad or Decimal("1")
    fila = {
        "matricula": matricula,
        "afiliado_numero": p.afiliado_numero or "",
        "afiliado_denominacion": (p.afiliado_denominacion or "").upper(),
        "fecha_prestacion": p.fecha_prestacion,
        "cod_practica": cod,
        "cantidad": int(cant) if cant == int(cant) else float(cant),
        "actuacion": 0,
        "tipo_facturacion": None,
        "honorario": _num(p.honorario),
        "1er_ayudante": 0,
        "2do_ayudante": 0,
        "gasto": _num(p.gasto),
        "modulo": 0,
        "aparatologia": 0,
        "id_anticipo": None,
        "iva": 0,
        "numaut": None,
        "cuit": None,
        "fecha_presentacion": f_presentacion,
        "Coseguro": None,
        "ModalidadCoseguro": None,
        "nroAutorizacion": p.rrn or None,
    }
    return fila, errores


def construir(practicas: list[Practica], profesionales: dict[str, Profesional],
              procesamiento: datetime | None = None) -> tuple[list[dict], list[dict]]:
    """Devuelve (filas válidas, filas con error). Cada fila lleva _practica_id."""
    fp = fecha_presentacion((procesamiento or datetime.now()).date())
    ok, mal = [], []
    for p in practicas:
        fila, errores = fila_template(p, profesionales.get(p.cuit or ""), fp)
        fila["_practica_id"] = p.id
        fila["_profesional"] = p.profesional_nombre
        fila["_tipo"] = p.tipo
        (mal if errores else ok).append({**fila, "_errores": errores} if errores else fila)
    return ok, mal


def a_xlsx(filas: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "ImportacionesEvweb"
    ws.append(COLUMNAS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for f in filas:
        ws.append([f.get(k) for k in COLUMNAS])
    for fila in ws.iter_rows(min_row=2):
        for c, k in zip(fila, COLUMNAS):
            if k in ("fecha_prestacion", "fecha_presentacion") and c.value is not None:
                c.number_format = "dd/mm/yyyy hh:mm"
            elif k in TEXTO and c.value is not None:
                c.value = str(c.value)
                c.number_format = "@"
    ws.auto_filter.ref = f"A1:V{max(1, ws.max_row)}"
    anchos = {"A": 10, "B": 14, "C": 30, "D": 17, "E": 12, "S": 17, "V": 16}
    for col, w in anchos.items():
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def serializable(f: dict) -> dict:
    return {k: (v.strftime("%d/%m/%Y %H:%M") if isinstance(v, datetime) else v) for k, v in f.items()}
