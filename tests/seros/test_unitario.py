"""Ajuste por importe unitario: importes cortados por Conexia ("21922" = 219.229,xx)."""
import os
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.seros.services.control import controlar
from app.seros.services.parser_pdf import normalizar_fila, parsear_pdf
from app.seros.services.unitario import ajustar, encaja, intervalos


def _items(r):
    out = []
    for d in r.filas:
        c = normalizar_fila(d, r.tipo_detectado)
        n = c.pop("_notas")
        c["total_fact"] = c["total"]
        out.append({"d": d, "c": c, "notas": n})
    return out


def _fila(rrn, cod, ti, saldo, ant, total):
    d = {"rrn": rrn, "codigo": cod, "tipo_imp": ti, "saldo": saldo, "anticipo": ant, "total": total,
         "fecha": "26/08/2026 02:08", "afiliado_numero": "96-1", "cantidad": "1", "recargo": "0.00"}
    c = normalizar_fila(d, "PRACTICAS_ESP")
    n = c.pop("_notas")
    c["total_fact"] = c["total"]
    return {"d": d, "c": c, "notas": n}


def test_intervalos_de_importes_cortados():
    assert encaja("21922", D("219229.50")) and encaja("21922", D("21922.40"))
    assert not encaja("21922", D("219330.00"))
    assert intervalos("30873.") == [(D("30873"), D("30873.99"))]
    assert intervalos("0.00") == [(D("0.00"), D("0.00"))]


def test_ajuste_cierra_al_unitario_y_usa_arancel():
    resumen = {"codigos": {"493037": {"total": {"v": "564874.12", "t": False}, "cantidad": {"v": "2", "t": False},
                                      "anticipo": {"v": "70610.00", "t": False}}}, "general": {}}
    items = [_fila("1", "493037", "GE", "88331.", "70610", "15894"), _fila("1", "493037", "H", "12349", "0.00", "12349"),
             _fila("2", "493037", "GE", "15894", "0.00", "15894"), _fila("2", "493037", "H", "12349", "0.00", "12349")]
    st = ajustar("PRACTICAS_ESP", items, resumen, {"493037": (D("158941.46"), D("123495.60"))})
    assert st["ajustadas"] == 2 and st["exactas"] == 2
    gastos = [it["c"]["gasto"] for it in items if it["c"]["tipo_importe"] == "GE"]
    assert gastos == [D("158941.46")] * 2
    assert items[0]["c"]["saldo"] == D("88331.46")
    assert sum(it["c"]["total_fact"] for it in items) == D("564874.12")
    assert controlar("PRACTICAS_ESP", [it["c"] for it in items], resumen)["estado"] == "OK"


def test_no_se_ajusta_lo_que_no_encaja():
    resumen = {"codigos": {"493037": {"total": {"v": "282437.06", "t": False}, "cantidad": {"v": "1", "t": False}}},
               "general": {}}
    items = [_fila("1", "493037", "GE", "99999.", "0.00", "99999."), _fila("1", "493037", "H", "50000.", "0.00", "50000.")]
    st = ajustar("PRACTICAS_ESP", items, resumen, {})
    assert st["ajustadas"] == 0 and st["no_ajustables"]
    c = controlar("PRACTICAS_ESP", [it["c"] for it in items], resumen)
    assert c["estado"] == "DIFERENCIA" and any(x["campo"] == "unitario" and not x["ok"] for x in c["checks"])


ALV = Path(os.getenv("REAL_PDF_DIR", "/mnt/user-data/uploads")) / "ALVAREZ__Juan_Antonio__Prácticas_Esp_.pdf"


@pytest.mark.skipif(not ALV.exists(), reason="PDF real no disponible")
def test_real_alvarez_cortado():
    r = parsear_pdf(ALV.read_bytes())
    assert r.tipo_detectado == "PRACTICAS_ESP" and len(r.filas) == 34
    items = _items(r)
    tarifas = {"493037": (D("158941.46"), D("123495.60")), "493068": (D("226902.60"), D("277865.10"))}
    st = ajustar("PRACTICAS_ESP", items, r.resumen, tarifas)
    assert st["ajustadas"] == 17 and st["exactas"] == 7          # 6 de 493037 + 1 de 493068
    for it in items:
        it["c"]["total"] = it["c"]["honorario"] + it["c"]["gasto"]
    assert sum(it["c"]["total"] for it in items) == D("6317843.66")
    assert controlar("PRACTICAS_ESP", [it["c"] for it in items], r.resumen)["estado"] in ("OK", "OK_PARCIAL")


ABZ = Path(os.getenv("REAL_PDF_DIR", "/mnt/user-data/uploads")) / "ABOUZED__Roberto_Alfredo__Ambulatorio_.pdf"


@pytest.mark.skipif(not ABZ.exists(), reason="PDF real no disponible")
def test_real_abouzed_no_absorbe_el_pie():
    from collections import Counter
    r = parsear_pdf(ABZ.read_bytes())
    items = _items(r)
    assert len(items) == 87
    assert Counter(it["c"]["codigo_original"] for it in items)["A4228010"] == 43
    melo = next(it["c"] for it in items if it["c"]["rrn"] == "158124929")
    assert melo["cantidad"] == D("1") and melo["afiliado_denominacion"] == "MELO MARIA ESTER"
    assert controlar("AMBULATORIO", [it["c"] for it in items], r.resumen)["estado"] == "OK"


AVI = Path(os.getenv("REAL_PDF_DIR", "/mnt/user-data/uploads")) / "AVILA__Claudia_Teresita__Ambulatorio_.pdf"


@pytest.mark.skipif(not AVI.exists(), reason="PDF real no disponible")
def test_real_avila_ultima_linea_y_cruce_de_pagina():
    from collections import Counter
    r = parsear_pdf(AVI.read_bytes())
    items = _items(r)
    assert len(items) == 30
    assert sum(it["c"]["cantidad"] for it in items if it["c"]["codigo_original"] == "A4222010") == D("19")
    barria = next(it["c"] for it in items if it["c"]["rrn"] == "157900597")
    assert barria["cantidad"] == D("1") and barria["afiliado_denominacion"] == "BARRIA JESSICA IVANA"
    morales = next(it["c"] for it in items if it["c"]["rrn"] == "157223001")      # sigue en la página 2
    assert morales["afiliado_denominacion"] == "MORALES CLAUDIA SILVANA" and morales["saldo"] == D("21132.00")
    assert controlar("AMBULATORIO", [it["c"] for it in items], r.resumen)["estado"] == "OK"


def test_practica_con_una_sola_fila_vale_el_resto_del_total():
    """El Importe Individual es el arancel completo (H + G). Una práctica facturada solo con su fila H vale lo que queda
    del total del código (caso real MORON: individual 218.213,16, total 169.975,20, el PDF imprime 16997)."""
    from app.seros.services.unitario import esperados
    cod = {"unitario": {"v": "218213.16", "t": False}, "total": {"v": "388188.36", "t": False},
           "cantidad": {"v": "2", "t": False}}
    assert esperados(cod, "PRACTICAS_ESP", 1, 1) == (D("218213.16"), D("169975.20"))   # una completa + una solo H
    resumen = {"codigos": {"130104": dict(cod, total={"v": "169975.20", "t": False}, cantidad={"v": "1", "t": False})},
               "general": {}}
    items = [_fila("1", "130104", "H", "16997", "0.00", "16997")]
    st = ajustar("PRACTICAS_ESP", items, resumen, {})
    assert st["ajustadas"] == 1 and items[0]["c"]["honorario"] == D("169975.20")
    assert controlar("PRACTICAS_ESP", [it["c"] for it in items], resumen)["estado"] == "OK"


REALES4 = [("GIANNONI__Victor_Hugo__Prácticas_Esp_.pdf", "10843115.20"), ("FELHI__Claudio_Gustavo__Prácticas_Esp_.pdf", "4560722.54"),
           ("SCHWARTZ__Diego__Prácticas_Esp_.pdf", "7770651.14"), ("HERRERA__Juan_Carlos__Prácticas_Esp_.pdf", "5807013.16")]


@pytest.mark.parametrize("nombre,total", REALES4)
def test_reales_aranceles_anticipos_y_negativos(nombre, total):
    """GIANNONI/SCHWARTZ: anticipo cortado por fila. FELHI: saldo negativo cortado. HERRERA: dos aranceles en el mes."""
    f = Path(os.getenv("REAL_PDF_DIR", "/mnt/user-data/uploads")) / nombre
    if not f.exists():
        pytest.skip("PDF real no disponible")
    r = parsear_pdf(f.read_bytes())
    items = _items(r)
    ajustar("PRACTICAS_ESP", items, r.resumen, {})
    for it in items:
        it["c"]["total"] = it["c"]["honorario"] + it["c"]["gasto"]
    assert sum(it["c"]["total"] for it in items) == D(total)
    assert controlar("PRACTICAS_ESP", [it["c"] for it in items], r.resumen)["estado"] in ("OK", "OK_PARCIAL")


def test_dos_aranceles_en_el_mismo_codigo():
    from app.seros.services.unitario import asignar_unitarios
    cod = {"unitario": {"v": "2921.95", "t": False}, "total": {"v": "49417.85", "t": False},
           "cantidad": {"v": "17", "t": False}}
    nuevos = [(i, D(1), lambda v: D("2921.94") <= v <= D("2922.03")) for i in range(14)]
    viejos = [(100 + i, D(1), lambda v: D("2836.83") <= v <= D("2836.92")) for i in range(3)]
    u = asignar_unitarios(cod, "PRACTICAS_ESP", nuevos + viejos)
    assert u[0] == D("2921.95") and u[100] == D("2836.85")
