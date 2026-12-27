"""Exportación a Excel con el mismo estilo de la aplicación (encabezado naval, filtros, totales)."""
from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

TINTA = "132238"
NIEBLA = "DCE6F2"
FMT_MONTO = '#,##0.00'
FMT_FECHA = 'dd/mm/yyyy hh:mm'
FMT_ENTERO = '#,##0'


@dataclass
class Col:
    titulo: str
    clave: str
    tipo: str = "texto"   # texto | monto | fecha | entero
    ancho: int = 14
    suma: bool = False


def _valor(v, tipo):
    if v is None or v == "":
        return None
    if tipo == "monto":
        return float(v) if not isinstance(v, float) else v
    if tipo == "entero":
        try:
            return int(Decimal(str(v)))
        except Exception:
            return v
    if tipo == "fecha":
        if isinstance(v, datetime):
            return v
        try:
            return datetime.fromisoformat(str(v))
        except ValueError:
            return str(v)
    return str(v)


def agregar_hoja(wb: Workbook, nombre: str, columnas: list[Col], filas: list[dict], titulo: str | None = None) -> None:
    ws = wb.create_sheet(nombre[:31])
    fila0 = 1
    if titulo:
        ws.cell(1, 1, titulo).font = Font(bold=True, size=12, color=TINTA)
        ws.cell(2, 1, f"Generado el {datetime.now():%d/%m/%Y %H:%M}").font = Font(size=9, color="5B6878")
        fila0 = 4
    borde = Border(bottom=Side(style="thin", color="D5DCE5"))
    for j, c in enumerate(columnas, 1):
        cel = ws.cell(fila0, j, c.titulo)
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor=TINTA)
        cel.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(j)].width = c.ancho
    for i, f in enumerate(filas, fila0 + 1):
        for j, c in enumerate(columnas, 1):
            cel = ws.cell(i, j, _valor(f.get(c.clave), c.tipo))
            if c.tipo == "monto":
                cel.number_format = FMT_MONTO
            elif c.tipo == "fecha":
                cel.number_format = FMT_FECHA
            elif c.tipo == "entero":
                cel.number_format = FMT_ENTERO
            elif c.tipo == "texto":
                cel.number_format = "@"
    ultima = fila0 + len(filas)
    if filas and any(c.suma for c in columnas):
        tot = ultima + 1
        ws.cell(tot, 1, "TOTAL").font = Font(bold=True)
        for j, c in enumerate(columnas, 1):
            if c.suma:
                L = get_column_letter(j)
                cel = ws.cell(tot, j, f"=SUBTOTAL(9,{L}{fila0 + 1}:{L}{ultima})")
                cel.number_format = FMT_MONTO if c.tipo == "monto" else FMT_ENTERO
                cel.font = Font(bold=True)
            ws.cell(tot, j).fill = PatternFill("solid", fgColor=NIEBLA)
            ws.cell(tot, j).border = borde
    ws.freeze_panes = ws.cell(fila0 + 1, 1)
    if filas:
        ws.auto_filter.ref = f"A{fila0}:{get_column_letter(len(columnas))}{ultima}"


def libro(hojas: list[tuple[str, list[Col], list[dict], str | None]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for nombre, columnas, filas, titulo in hojas:
        agregar_hoja(wb, nombre, columnas, filas, titulo)
    if not wb.sheetnames:
        wb.create_sheet("Vacío")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


COLS_PRACTICAS = [
    Col("Profesional", "profesional_nombre", ancho=30), Col("CUIT", "cuit", ancho=13), Col("Cuenta", "cuenta", ancho=9),
    Col("Tipo", "tipo_etiqueta", ancho=13), Col("Domicilio", "domicilio", ancho=28),
    Col("N° afiliado", "afiliado_numero", ancho=13), Col("Afiliado", "afiliado_denominacion", ancho=28),
    Col("Fecha prestación", "fecha_prestacion", "fecha", 16), Col("Código original", "codigo_original", ancho=12),
    Col("Código práctica", "cod_practica", ancho=10), Col("Descripción", "descripcion", ancho=30),
    Col("H/G", "tipo_importe", ancho=6), Col("Cantidad", "cantidad", "monto", 9, True),
    Col("Honorario", "honorario", "monto", 14, True), Col("Gasto", "gasto", "monto", 14, True),
    Col("Importe considerado", "total", "monto", 15, True),
    Col("Total Fact. del reporte (informativo)", "total_fact", "monto", 17),
    Col("Anticipo", "anticipo", "monto", 13, True),
    Col("Saldo", "saldo", "monto", 13, True), Col("RRN", "rrn", ancho=12),
    Col("Control de totales", "control_etiqueta", ancho=16), Col("Estado", "estado", ancho=11),
    Col("Versión", "version", "entero", 8), Col("Observaciones", "observaciones", ancho=40),
    Col("Reporte", "archivo_nombre", ancho=34), Col("Período", "periodo", ancho=9),
]

CONTROL_ETIQUETA = {"OK": "Coincide", "OK_PARCIAL": "Coincide (parcial)", "DIFERENCIA": "Diferencia",
                    "SIN_TOTALES": "Sin totales", "ERROR": "No se pudo leer", None: ""}
