import os
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.seros.services.control import controlar
from app.seros.services.parser_pdf import normalizar_fila, parsear_pdf
from tests.seros.pdf_sintetico import pdf_ambulatorio, pdf_practicas_esp


def _leer(data):
    r = parsear_pdf(data)
    return r, [normalizar_fila(d) for d in r.filas]


def test_ambulatorio_partidos_y_cruce_de_pagina():
    r, filas = _leer(pdf_ambulatorio())
    assert r.tipo_detectado == "AMBULATORIO"
    assert r.domicilio == "ROCA 255 - B. PUEYRREDON"
    assert len(filas) == 4
    nombres = [f["afiliado_denominacion"] for f in filas]
    assert "BARRIENTOS MIRIAM DENISE" in nombres            # nombre partido
    assert "DOJORTI PACHECO SELENE A" in nombres            # fila que sigue en la página 2
    assert all(f["saldo"] == D("10076.00") and f["honorario"] == D("13076.00") for f in filas)  # "10076.0" + "0"
    assert filas[0]["cod_practica"] == "420101" and filas[0]["gasto"] == D("0")
    assert controlar("AMBULATORIO", filas, r.resumen)["estado"] == "OK"


def test_practicas_esp_truncados_reconstruidos_y_H_G():
    r, filas = _leer(pdf_practicas_esp())
    assert r.tipo_detectado == "PRACTICAS_ESP" and r.domicilio == "MITRE 860"
    assert len(filas) == 8
    ge = filas[0]
    assert ge["tipo_importe"] == "GE" and ge["total"] == D("115095.54")      # PDF: "115095."
    assert ge["gasto"] == D("115095.54") and ge["honorario"] == D("0")
    h = filas[3]
    assert h["tipo_importe"] == "H" and h["honorario"] == D("277865.10")     # PDF: "277865."
    assert r.resumen["codigos"]["493068"]["total"]["v"] == "1009535.40"
    assert r.resumen["general"]["total"]["v"] == "1301474.28"                 # el Total General completo
    assert controlar("PRACTICAS_ESP", filas, r.resumen)["estado"] == "OK"


def test_control_detecta_linea_mal_copiada_o_cortada():
    r, filas = _leer(pdf_practicas_esp())
    filas[2]["gasto"] = D("22690.26")          # valor cortado / mal copiado
    filas[2]["total"] = D("22690.26")
    c = controlar("PRACTICAS_ESP", filas, r.resumen)
    assert c["estado"] == "DIFERENCIA"
    fallas = {(x["codigo"], x["campo"]) for x in c["checks"] if not x["ok"]}
    assert ("493068", "gasto") in fallas and (None, "total") in fallas

    r, filas = _leer(pdf_ambulatorio())
    c = controlar("AMBULATORIO", filas[:-1], r.resumen)   # falta una fila
    assert c["estado"] == "DIFERENCIA"
    assert any(x["campo"] == "cantidad" and not x["ok"] for x in c["checks"])


def test_sin_totales():
    assert controlar("AMBULATORIO", [], None)["estado"] == "SIN_TOTALES"


REALES = Path(os.getenv("REAL_PDF_DIR", "/mnt/user-data/uploads"))


@pytest.mark.skipif(not (REALES / "Ejemplo_de_ambulatorio_.pdf").exists(), reason="PDF real no disponible")
def test_reales():
    for nombre, tipo, n in (("Ejemplo_de_ambulatorio_.pdf", "AMBULATORIO", 18),
                            ("Ejemplo_de_practicas_esp.pdf", "PRACTICAS_ESP", 24)):
        r, filas = _leer((REALES / nombre).read_bytes())
        assert r.tipo_detectado == tipo and len(filas) == n
        assert controlar(tipo, filas, r.resumen)["estado"] == "OK"
