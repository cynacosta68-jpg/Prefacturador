"""PDF "impresos" (sin texto): correcciones de errores típicos del OCR, siempre contra el resumen del reporte."""
import os
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.seros.services.parser_pdf import _limpiar_ocr, buscar_profesional, normalizar_fila
from app.seros.services.unitario import ajustar, compatible_ocr


def test_limpieza_de_tokens_ocr():
    assert _limpiar_ocr("1O076.0O") == "10076.00"
    assert _limpiar_ocr("35957004.") == "35957004"      # número de afiliado con punto de más
    assert _limpiar_ocr("83143.") == "83143."           # importe cortado legítimo: no se toca


def test_compatibilidad_ocr():
    assert compatible_ocr("1430400", D("14304.00"))       # punto perdido
    assert compatible_ocr("47994.844", D("47994.84"))     # dígito de más
    assert compatible_ocr("17740.3", D("17740.34"))       # dígito de menos
    assert compatible_ocr("14304.06", D("14304.00"))      # un dígito mal leído
    assert not compatible_ocr("15304.60", D("14304.00"))  # dos dígitos distintos: no


def test_codigo_y_nombre_robustos():
    c = normalizar_fila({"codigo": "= MAXIMIL A4201010", "afiliado_denominacion": "MEDINA GUILLERMO",
                         "total": "14304.00", "honorario": "14304.00", "gasto": "0.00", "fecha": "04/09/2026"},
                        "AMBULATORIO")
    assert c["codigo_original"] == "A4201010" and c["afiliado_denominacion"] == "MEDINA GUILLERMO MAXIMIL"
    c = normalizar_fila({"codigo": "", "descripcion": "<A4201010 CONSULTA MEDICA.", "total": "14304.00"}, "AMBULATORIO")
    assert c["codigo_original"] == "A4201010" and c["descripcion"] == "CONSULTA MEDICA."


def test_cantidad_e_importe_mal_leidos_ambulatorio():
    resumen = {"codigos": {"A2201010": {"total": {"v": "95989.68", "t": False}, "cantidad": {"v": "2", "t": False}},
                           "A4201010": {"total": {"v": "28608.00", "t": False}, "cantidad": {"v": "2", "t": False}}},
               "general": {}}
    def it(cod, cant, total):
        d = {"codigo": cod, "cantidad": cant, "total": total, "honorario": total, "gasto": "0.00", "rrn": "1"}
        c = normalizar_fila(d, "AMBULATORIO")
        c.pop("_notas")
        c["total_fact"] = c["total"]
        return {"d": d, "c": c, "notas": []}
    items = [it("A2201010", "4", "47994.84"), it("A2201010", "1", "47994.84"),       # "4" por "1"
             it("A4201010", "1", "1430400"), it("A4201010", "1", "14304.00")]        # punto perdido
    ajustar("AMBULATORIO", items, resumen, {}, ocr=True)
    assert items[0]["c"]["cantidad"] == D("1")
    assert items[2]["c"]["honorario"] == D("14304.00") and items[2]["c"]["total_fact"] == D("14304.00")


def test_profesional_por_cuit_cercano_o_nombre():
    perfiles = [("27112652650", "HERNANDEZ, Cristina Rosa"), ("27238244183", "GIORDANI, Natalia")]
    assert buscar_profesional(perfiles, "27112652659", None) == "27112652650"           # un dígito mal leído
    assert buscar_profesional(perfiles, None, "GIORDANI NATALIA") == "27238244183"      # por nombre
    assert buscar_profesional(perfiles, None, "PEREZ JUAN") is None


GIO = Path(os.getenv("REAL_PDF_DIR", "/tmp/seros/PDF SEROS")) / "GIORDANI NATALIA.pdf"


@pytest.mark.skipif(not GIO.exists(), reason="PDF real no disponible")
def test_real_pdf_impreso_por_ocr():
    from app.seros.services.control import controlar
    from app.seros.services.parser_pdf import parsear_pdf
    cache = {}
    r = parsear_pdf(GIO.read_bytes(), cache)
    assert cache and r.cuit_reporte == "27238244183" and len(r.filas) == 20
    items = []
    for d in r.filas:
        c = normalizar_fila(d, "AMBULATORIO")
        c.pop("_notas")
        c["total_fact"] = c["total"]
        items.append({"d": d, "c": c, "notas": []})
    ajustar("AMBULATORIO", items, r.resumen, {}, ocr=True)
    assert sum(i["c"]["total_fact"] for i in items) == D("261520.00")
    assert controlar("AMBULATORIO", [i["c"] for i in items], r.resumen, True)["estado"] == "OK"
