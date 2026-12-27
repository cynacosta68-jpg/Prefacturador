"""Control y ajuste por IMPORTE UNITARIO.

El resumen del final de cada reporte trae, por código, el importe unitario ("Importe Individual") o el total y la
cantidad. Cada práctica extraída debe valer exactamente ese unitario (× cantidad). Si no vale eso:

  • Se AJUSTA solo si lo impreso en el PDF es el comienzo del valor correcto (Conexia corta las columnas: "21922"
    es 219.229,xx). Así se corrige el corte de impresión sin tapar errores reales.
  • Si lo impreso no encaja con el unitario, la práctica NO se toca y el control la informa.

Prácticas Esp.: cada práctica viene en dos filas (H honorario, G/GE gasto) que suman el unitario. La división
entre ambas se toma, en este orden, de:
  1) el arancel aprendido de reportes anteriores que cerraron bien (exacto al centavo);
  2) la propia fila de gasto, con Saldo + Anticipo cuando el Saldo vino entero;
  3) la práctica del mismo código más precisa del reporte.
Cuando no es exacta (2 y 3), queda marcada como "división aproximada" (la suma por práctica sí es exacta).
"""
from __future__ import annotations

import re
from collections import OrderedDict
from decimal import ROUND_HALF_UP, Decimal

from .numeros import a_decimal

D = Decimal
C = D("0.01")
CERO = D("0")


def asignar_unitarios(cod: dict | None, tipo: str, practicas: list) -> dict:
    """Valor unitario de cada práctica del código. practicas: [(clave, cantidad, encaja(valor) -> bool)].
    • Las que encajan con el Importe Individual (arancel vigente) valen eso.
    • Las demás (arancel anterior por un aumento en el mes, o facturadas con una sola fila) se reparten en partes
      iguales lo que queda del total del código, si lo impreso encaja con ese valor.
    • Sin Importe Individual: total ÷ cantidad."""
    if not cod:
        return {}
    tot = cod.get("total")
    tot = D(tot["v"]) if tot and not tot.get("t") else None
    cant = D(cod["cantidad"]["v"]) if cod.get("cantidad") else None
    ind = cod.get("unitario")
    ind = D(ind["v"]) if ind and not ind.get("t") else None
    promedio = None
    if tot is not None and cant:
        u = (tot / cant).quantize(C, ROUND_HALF_UP)
        promedio = u if abs(u * cant - tot) <= C else None
    if tipo == "AMBULATORIO" or ind is None:
        u = promedio if promedio is not None else ind
        return {k: u for k, _, _ in practicas} if u is not None else {}
    a_ = [(k, q, f) for k, q, f in practicas if f(ind * q)]
    b_ = [(k, q, f) for k, q, f in practicas if not f(ind * q)]
    out = {k: ind for k, _, _ in a_}
    if b_ and tot is not None:
        q_b = sum((q for _, q, _ in b_), D(0))
        resto = tot - sum((ind * q for _, q, _ in a_), D(0))
        if q_b > 0 and resto > 0:
            u_b = (resto / q_b).quantize(C, ROUND_HALF_UP)
            if abs(u_b * q_b - resto) <= C and all(f(u_b * q) for _, q, f in b_):
                out.update({k: u_b for k, _, _ in b_})
    return out


def esperados(cod: dict | None, tipo: str, n_completas: int, n_simples: int) -> tuple[Decimal | None, Decimal | None]:
    """Valor esperado por práctica según el resumen del reporte: (práctica con honorario + gasto, práctica de una sola
    fila). El "Importe Individual" es el arancel completo (H + G); si una práctica se facturó solo con su fila H (o G),
    vale lo que queda del total del código. Sin Importe Individual: total ÷ cantidad para todas."""
    if not cod:
        return None, None
    tot = cod.get("total")
    tot = D(tot["v"]) if tot and not tot.get("t") else None
    cant = D(cod["cantidad"]["v"]) if cod.get("cantidad") else None
    ind = cod.get("unitario")
    ind = D(ind["v"]) if ind and not ind.get("t") else None
    promedio = None
    if tot is not None and cant:
        u = (tot / cant).quantize(C, ROUND_HALF_UP)
        promedio = u if abs(u * cant - tot) <= C else None
    if tipo == "AMBULATORIO" or ind is None:
        u = promedio if promedio is not None else ind
        return u, u
    if tot is None:
        return ind, None
    resto = tot - ind * n_completas
    if n_simples == 0:
        return (ind, None) if abs(resto) <= C else (promedio, promedio)
    simple = (resto / n_simples).quantize(C, ROUND_HALF_UP)
    if simple > 0 and abs(simple * n_simples - resto) <= C:
        return (ind if n_completas else None), simple
    return promedio, promedio


def unitario_del_resumen(cod: dict | None) -> Decimal | None:
    if not cod:
        return None
    u = cod.get("unitario")
    if u and not u.get("t"):
        return D(u["v"])
    tot, cant = cod.get("total"), cod.get("cantidad")
    if tot and cant and not tot.get("t") and D(cant["v"]) > 0:
        un = (D(tot["v"]) / D(cant["v"])).quantize(C, ROUND_HALF_UP)
        if abs(un * D(cant["v"]) - D(tot["v"])) <= C:   # si no divide exacto es un promedio: no sirve
            return un
    return None


def intervalos(txt, maximo: Decimal | None = None) -> list[tuple[Decimal, Decimal]]:
    """Valores posibles de un importe impreso, contemplando que la columna lo haya cortado."""
    s = str(txt or "").strip().replace(",", "")
    if s.startswith("-"):                       # saldo negativo cortado: "-1225" = -122573.xx
        return [(-hi, -lo) for lo, hi in intervalos(s[1:], None if maximo is None else abs(maximo) * 10)]
    if not s or not s.replace(".", "").isdigit():
        return []
    if s.count(".") > 1:
        return []                               # dos importes pegados: no es un valor válido
    if "." in s:
        ent, dec = s.split(".", 1)
        if len(dec) >= 2:
            v = D(s)
            return [(v, v)]
        if len(dec) == 1:
            b = D(f"{ent}.{dec}")
            return [(b, b + D("0.09"))]
        b = D(ent)
        return [(b, b + D("0.99"))]
    p = D(s)
    out = []
    for n in range(0, 4):                       # "21922" puede ser 21922 / 219220-219229 / 2192200-2192299...
        lo, hi = p * 10 ** n, (p + 1) * 10 ** n - C
        if maximo is None or lo <= maximo + C:
            out.append((lo, hi))
    return out


def encaja(txt, valor: Decimal) -> bool:
    return any(lo - C <= valor <= hi + C for lo, hi in intervalos(txt))


def compatible_ocr(txt, valor: Decimal) -> bool:
    """¿Lo leído por OCR es el valor esperado con un error típico de OCR? Mismos dígitos sin el punto
    ("1430400" = 14304.00), un dígito mal leído, o un dígito de más/de menos al final ("47994.844")."""
    a = "".join(ch for ch in str(txt or "") if ch.isdigit())
    b = "".join(ch for ch in f"{valor:.2f}" if ch.isdigit())
    if not a:
        return False
    if a == b:
        return True
    if len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1:
        return True
    return (len(a) == len(b) + 1 and a.startswith(b)) or (len(a) + 1 == len(b) and b.startswith(a))


def _medio(lo: Decimal, hi: Decimal) -> Decimal:
    return ((lo + hi) / 2).quantize(C, ROUND_HALF_UP)


def _nota(it: dict, texto: str) -> None:
    it["notas"] = [n for n in it["notas"] if not n.startswith(("Total reconstruido", "Total truncado", "Saldo",
                                                             "Anticipo"))]
    it["notas"].append(texto)


def _ajustar_anticipos(items: list[dict], cod: dict) -> None:
    a = cod.get("anticipo")
    if not a:
        return
    if a.get("t") and "." not in a["v"]:      # anticipo del resumen cortado en la parte entera: no sirve
        return
    a_cod = D(a["v"]).quantize(C)              # "155150.0" → 155150.00
    con = [it for it in items if str(it["d"].get("anticipo") or "").strip() not in ("", "0.00", "0", "---")]
    if not con or abs(sum((it["c"]["anticipo"] for it in con), CERO) - a_cod) <= C:
        return
    textos = {str(it["d"]["anticipo"]).strip() for it in con}
    if len(textos) == 1:
        parte = (a_cod / len(con)).quantize(C, ROUND_HALF_UP)
        if encaja(textos.pop(), parte):
            for i, it in enumerate(con):
                it["c"]["anticipo"] = parte if i < len(con) - 1 else a_cod - parte * (len(con) - 1)
            return
    if len(con) == 1 and encaja(con[0]["d"]["anticipo"], a_cod):
        con[0]["c"]["anticipo"] = a_cod


def _fijar(it: dict, total: Decimal, es_gasto: bool, cabe=None) -> None:
    c, d = it["c"], it["d"]
    c["total_fact"] = total
    if es_gasto:
        c["honorario"], c["gasto"] = CERO, total
    else:
        c["honorario"], c["gasto"] = total, CERO
    saldo = total - (c.get("anticipo") or CERO)
    if (cabe or encaja)(d.get("saldo"), saldo) or not d.get("saldo"):
        c["saldo"] = saldo
    c["total"] = c["honorario"] + c["gasto"]


def ajustar(tipo: str, items: list[dict], resumen: dict | None, tarifas: dict | None = None, ocr: bool = False) -> dict:
    """items: [{"d": fila cruda, "c": campos normalizados (con total_fact), "notas": [...]}]. Modifica en el lugar."""
    st = {"ajustadas": 0, "exactas": 0, "aproximadas": 0, "no_ajustables": [], "sin_unitario": set()}
    cabe = (lambda txt, v: encaja(txt, v) or compatible_ocr(txt, v)) if ocr else encaja
    codigos = (resumen or {}).get("codigos") or {}
    tarifas = tarifas or {}
    por_codigo: dict[str, list[dict]] = {}
    for it in items:
        por_codigo.setdefault(it["c"].get("codigo_original") or "", []).append(it)

    for cod, filas in por_codigo.items():
        if tipo == "AMBULATORIO":
            u = esperados(codigos.get(cod), tipo, 0, 0)[0]
        else:
            u = None
        if tipo == "AMBULATORIO" and u is None:
            st["sin_unitario"].add(cod)
            continue
        if codigos.get(cod):
            _ajustar_anticipos(filas, codigos[cod])

        if tipo == "AMBULATORIO":
            for it in filas:
                c, d = it["c"], it["d"]
                if ocr and u and re.fullmatch(r"\d+[.,]\d{2}", str(d.get("total") or "").strip()):
                    # cantidad mal leída ("4" por "1"): el importe (bien leído, con sus decimales) vale k × unitario
                    tf = c.get("total_fact") or CERO
                    k = (tf / u).quantize(D(1)) if tf else CERO
                    if 1 <= k <= 20 and abs(k * u - tf) <= C and k != (c.get("cantidad") or 1):
                        _nota(it, f"Cantidad leída {c.get('cantidad')} corregida a {k} (importe = {k} × {u})")
                        c["cantidad"] = k
                e = (u * (c.get("cantidad") or 1)).quantize(C)
                if (c.get("total_fact") or CERO) == e:
                    gasto = c.get("gasto") or CERO
                    if (c.get("honorario") or CERO) + gasto != e:     # honorario mal leído y total bien
                        c["honorario"] = e - gasto
                        c["total"] = e
                        _nota(it, f"Honorario corregido a {e - gasto} (total del reporte {e})")
                        st["ajustadas"] += 1
                        st["exactas"] += 1
                    continue
                if not cabe(d.get("total"), e):
                    st["no_ajustables"].append(f"{cod} RRN {c.get('rrn')}")
                    continue
                gasto = c.get("gasto") or CERO
                c["total_fact"], c["honorario"] = e, e - gasto
                c["total"] = c["honorario"] + gasto
                otros = (c.get("anticipo") or CERO)
                if cabe(d.get("saldo"), e - otros):
                    c["saldo"] = e - otros
                _nota(it, f"Ajustado al importe unitario del reporte ({cod}: {u}); el PDF imprimía {d.get('total')}")
                st["ajustadas"] += 1
                st["exactas"] += 1
            continue

        # ── Prácticas Esp.: agrupar las filas de cada práctica (H + G)
        practicas: "OrderedDict[tuple, list[dict]]" = OrderedDict()
        for it in filas:
            c = it["c"]
            practicas.setdefault((c.get("rrn"), c.get("fecha_prestacion"), c.get("afiliado_numero")), []).append(it)

        def _rangos(rows):
            """Valores posibles de la práctica según lo impreso (suma de sus filas)."""
            r = [(D(0), D(0))]
            for row in rows:
                iv = intervalos(row["d"].get("total"))
                if not iv:
                    return []
                r = [(a + lo, b + hi) for a, b in r for lo, hi in iv]
            return r

        lista = []
        for k, rows in practicas.items():
            qty = max((r["c"].get("cantidad") or D(1)) for r in rows)
            rg = _rangos(rows)
            leido = sum((a_decimal(r["d"].get("total"), default=None) or CERO for r in rows), CERO)
            lista.append((k, qty, (lambda rg_, le_: lambda v: any(lo - C <= v <= hi + C for lo, hi in rg_)
                                   or (ocr and v > 0 and abs(le_ - v) <= v * D("0.015")))(rg, leido)))
        unitarios = asignar_unitarios(codigos.get(cod), tipo, lista)
        if not unitarios:
            st["sin_unitario"].add(cod)
            continue
        u = unitario_del_resumen(codigos.get(cod)) or next(iter(unitarios.values()))

        pendientes = []
        for k, rows in practicas.items():
            qty = max((r["c"].get("cantidad") or D(1)) for r in rows)
            u_p = unitarios.get(k)
            if u_p is None:
                st["no_ajustables"].append(f"{cod} RRN {k[0]}")
                continue
            e = (u_p * qty).quantize(C)
            s = sum(((r["c"].get("total_fact") or CERO) for r in rows), CERO)
            if s == e:                     # exacto: un centavo de menos por práctica se acumula en el código
                continue
            g = [r for r in rows if (r["c"].get("tipo_importe") or "").upper().startswith("G")]
            h = [r for r in rows if r not in g]
            if len(rows) == 1:
                if cabe(rows[0]["d"].get("total"), e):
                    _fijar(rows[0], e, bool(g), cabe)
                    _nota(rows[0], f"Ajustado al importe del reporte ({cod}: {e}; práctica facturada con una sola "
                                   f"fila); el PDF imprimía {rows[0]['d'].get('total')}")
                    st["ajustadas"] += 1
                    st["exactas"] += 1
                else:
                    st["no_ajustables"].append(f"{cod} RRN {k[0]}")
                continue
            if len(g) != 1 or len(h) != 1:
                st["no_ajustables"].append(f"{cod} RRN {k[0]}")
                continue
            gr, hr = g[0], h[0]
            cands = []
            for glo, ghi in intervalos(gr["d"].get("total"), e):
                for hlo, hhi in intervalos(hr["d"].get("total"), e):
                    lo, hi = max(glo, e - hhi), min(ghi, e - hlo)
                    if lo <= hi + C:
                        cands.append((lo, min(hi, ghi)))
            # el saldo de la fila de gasto + anticipo acota más (si el saldo vino entero)
            ant = gr["c"].get("anticipo") or CERO
            if ant and gr["d"].get("saldo"):
                acot = []
                for lo, hi in cands:
                    for slo, shi in intervalos(gr["d"]["saldo"], e):
                        a, b = max(lo, slo + ant), min(hi, shi + ant)
                        if a <= b + C:
                            acot.append((a, b))
                cands = acot or cands
            if not cands and ocr:
                # OCR: si una de las dos filas se leyó bien, la otra es la diferencia con el unitario
                vg = a_decimal(gr["d"].get("total"), default=None)
                vh = a_decimal(hr["d"].get("total"), default=None)
                if vg is not None and CERO < vg < e and compatible_ocr(hr["d"].get("total"), e - vg):
                    cands = [(vg, vg)]
                elif vh is not None and CERO < vh < e and compatible_ocr(gr["d"].get("total"), e - vh):
                    cands = [(e - vh, e - vh)]
            if not cands:
                st["no_ajustables"].append(f"{cod} RRN {k[0]}")
                continue
            cands.sort(key=lambda x: x[1] - x[0])
            pendientes.append((gr, hr, e, cands))

        if not pendientes:
            continue
        tarifa = tarifas.get(cod)
        mejor = min((cands[0] for _, _, _, cands in pendientes), key=lambda x: x[1] - x[0])
        g_cod = mejor[0] if mejor[0] == mejor[1] else _medio(*mejor)
        for gr, hr, e, cands in pendientes:
            dentro = lambda v: any(lo - C <= v <= hi + C for lo, hi in cands)  # noqa: E731
            tarifa_g = tarifa[0] if tarifa and abs(tarifa[0] + tarifa[1] - e) <= C else None
            if tarifa_g is not None and dentro(tarifa_g):
                gv, exacta, origen = tarifa_g, True, "arancel de reportes anteriores"
            elif dentro(g_cod):
                gv, exacta, origen = g_cod, mejor[0] == mejor[1], "mismo código en el reporte"
            else:
                lo, hi = cands[0]
                gv, exacta, origen = (lo if lo == hi else _medio(lo, hi)), lo == hi, "valores impresos"
            hv = e - gv
            impresos = f"G {gr['d'].get('total')} / H {hr['d'].get('total')}"
            _fijar(gr, gv, True, cabe)
            _fijar(hr, hv, False, cabe)
            aviso = "" if e == u else " (arancel distinto del Importe Individual del resumen: aumento en el período)"
            texto = (f"Ajustado al importe del reporte ({cod}: {e}{aviso}); el PDF imprimía {impresos}. "
                     + ("División honorario/gasto exacta" if exacta
                        else f"División honorario/gasto aproximada ({origen})"))
            _nota(gr, texto)
            _nota(hr, texto)
            st["ajustadas"] += 1
            st["exactas" if exacta else "aproximadas"] += 1
    if ocr:
        for it in items:
            c, d = it["c"], it["d"]
            esperado = (c.get("total_fact") or CERO) - (c.get("anticipo") or CERO) - (c.get("recargo") or CERO)
            if c.get("saldo") != esperado and compatible_ocr(d.get("saldo"), esperado):
                c["saldo"] = esperado
    st["sin_unitario"] = sorted(st["sin_unitario"])
    return st


def tarifas_aprendidas(db, codigos: list[str]) -> dict[str, tuple[Decimal, Decimal]]:
    """Arancel (gasto, honorario) por código, aprendido de reportes de Prácticas Esp. que cerraron bien."""
    from collections import Counter

    from sqlalchemy import or_, select

    from ..models import PRACTICAS_ESP, Archivo, Practica
    if not codigos:
        return {}
    filas = db.execute(
        select(Practica.codigo_original, Practica.archivo_id, Practica.rrn, Practica.fecha_prestacion,
               Practica.afiliado_numero, Practica.tipo_importe, Practica.total_fact, Practica.total)
        .join(Archivo, Archivo.id == Practica.archivo_id)
        .where(Practica.tipo == PRACTICAS_ESP, Practica.codigo_original.in_(codigos),
               Archivo.control_estado.in_(("OK", "OK_PARCIAL")),
               or_(Practica.observaciones.is_(None), ~Practica.observaciones.contains("aproximada")))).all()
    grupos: dict[tuple, dict] = {}
    for cod, aid, rrn, f, afil, ti, tf, tot in filas:
        g = grupos.setdefault((cod, aid, rrn, f, afil), {"G": [], "H": []})
        g["G" if (ti or "").upper().startswith("G") else "H"].append(tf if tf is not None else tot)
    cuenta: dict[str, Counter] = {}
    for (cod, *_), g in grupos.items():
        if len(g["G"]) == 1 and len(g["H"]) == 1:
            cuenta.setdefault(cod, Counter())[(D(g["G"][0]), D(g["H"][0]))] += 1
    return {cod: c.most_common(1)[0][0] for cod, c in cuenta.items()}
