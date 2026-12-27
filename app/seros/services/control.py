"""Control de totales: lo listado debe ser igual a lo que el propio reporte dice que suma.

Se compara, para cada archivo, la suma de sus prácticas (con los valores ACTUALES, después de cualquier
edición) contra los totales impresos en el reporte:
  1) por código de práctica (resumen del final del reporte, importes completos): total, honorario, gasto,
     anticipo, saldo y cantidad;
  2) Total General del reporte.
Si una línea se copió mal, un valor quedó cortado o se editó un importe, la diferencia aparece acá y
el template no se emite sin una justificación explícita.

Estados: OK | OK_PARCIAL (el reporte trae algún total truncado y se verificó por prefijo) |
         DIFERENCIA | SIN_TOTALES (el reporte no trae totales legibles).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import AMBULATORIO, P_ELIMINADA, P_EMITIDA, PRACTICAS_ESP, Archivo, Practica
from .parser_pdf import coincide_truncado

CAMPOS = ("total", "honorario", "gasto", "anticipo", "saldo")
ETIQUETAS = {"total": "Total facturado", "honorario": "Honorarios", "gasto": "Gastos", "anticipo": "Anticipo",
             "saldo": "Saldo", "cantidad": "Cantidad", "filas": "Filas del código", "unitario": "Importe unitario"}
TOLERANCIA = Decimal("0.01")


def _g(p, k):
    return p.get(k) if isinstance(p, dict) else getattr(p, k, None)


def _dec(v) -> Decimal:
    return Decimal(str(v)) if v is not None else Decimal("0")


def _comparar(nivel: str, codigo: str | None, campo: str, obtenido: Decimal, esperado: dict) -> dict:
    esp_txt = esperado["v"]
    if esperado.get("t"):
        ok = coincide_truncado(obtenido, esp_txt)
        dif = None
    else:
        dif = obtenido - Decimal(esp_txt)
        ok = abs(dif) <= TOLERANCIA
    return {"nivel": nivel, "codigo": codigo, "campo": campo, "etiqueta": ETIQUETAS.get(campo, campo),
            "esperado": esp_txt, "obtenido": f"{obtenido:.2f}", "diferencia": None if dif is None else f"{dif:.2f}",
            "ok": ok, "parcial": bool(esperado.get("t"))}


def controlar(tipo: str, filas: list, resumen: dict | None, ocr: bool = False) -> dict:
    resumen = resumen or {}
    codigos_esp: dict = resumen.get("codigos") or {}
    general_esp: dict = resumen.get("general") or {}
    if not codigos_esp and not general_esp:
        return {"estado": "SIN_TOTALES", "checks": [], "filas": len(filas),
                "mensaje": "El reporte no trae totales legibles: no se puede verificar."}

    por_codigo: dict[str, dict] = defaultdict(lambda: {c: Decimal("0") for c in CAMPOS} | {"cantidad": Decimal("0")})
    practicas_unicas: dict[str, set] = defaultdict(set)
    total_gral = {c: Decimal("0") for c in CAMPOS}
    for p in filas:
        cod = (_g(p, "codigo_original") or _g(p, "cod_practica") or "").strip()
        acc = por_codigo[cod]
        for c in CAMPOS:
            # "total" se compara con el Total Fact. leído del reporte (detecta errores de copia),
            # aunque el importe considerado sea otro (criterio Saldo)
            tf = _g(p, "total_fact") if c == "total" else None
            v = _dec(tf if tf is not None else _g(p, c))
            acc[c] += v
            total_gral[c] += v
        acc["cantidad"] += _dec(_g(p, "cantidad") or 1)
        f = _g(p, "fecha_prestacion")
        practicas_unicas[cod].add((_g(p, "rrn"), f.isoformat() if hasattr(f, "isoformat") else f,
                                   _g(p, "afiliado_numero")))

    checks: list[dict] = []
    for cod, esperado in codigos_esp.items():
        if cod not in por_codigo:
            checks.append({"nivel": "codigo", "codigo": cod, "campo": "filas", "etiqueta": ETIQUETAS["filas"],
                           "esperado": esperado.get("total", {}).get("v", "—"), "obtenido": "0.00",
                           "diferencia": None, "ok": False, "parcial": False,
                           "nota": "El reporte tiene este código y el listado no tiene ninguna fila."})
            continue
        obt = por_codigo[cod]
        for campo in CAMPOS:
            if campo in esperado:
                checks.append(_comparar("codigo", cod, campo, obt[campo], esperado[campo]))
        if "cantidad" in esperado:
            # Prácticas Esp.: cada práctica viene en dos filas (H y G); se cuentan prácticas, no filas
            cant = obt["cantidad"] if tipo == AMBULATORIO else Decimal(len(practicas_unicas[cod]))
            checks.append(_comparar("codigo", cod, "cantidad", cant, esperado["cantidad"]))
    for cod in por_codigo:
        if codigos_esp and cod not in codigos_esp:
            checks.append({"nivel": "codigo", "codigo": cod, "campo": "filas", "etiqueta": ETIQUETAS["filas"],
                           "esperado": "0.00", "obtenido": f"{por_codigo[cod]['total']:.2f}", "diferencia": None,
                           "ok": False, "parcial": False,
                           "nota": "El listado tiene un código que no figura en el resumen del reporte."})
    for campo in CAMPOS:
        if campo in general_esp:
            checks.append(_comparar("general", None, campo, total_gral[campo], general_esp[campo]))

    # importe unitario: cada práctica debe valer el unitario del reporte (× cantidad)
    practicas_cod: dict[str, dict] = defaultdict(dict)
    for i, p in enumerate(filas):
        cod = (_g(p, "codigo_original") or _g(p, "cod_practica") or "").strip()
        f = _g(p, "fecha_prestacion")
        k = (_g(p, "rrn"), f.isoformat() if hasattr(f, "isoformat") else f, _g(p, "afiliado_numero")) \
            if tipo != AMBULATORIO else (_g(p, "id") or i)
        tf = _g(p, "total_fact")
        g = practicas_cod[cod].setdefault(k, {"s": Decimal("0"), "q": Decimal("0"), "ng": 0, "n": 0})
        g["s"] += _dec(tf if tf is not None else _g(p, "total"))
        g["n"] += 1
        g["ng"] += 1 if (_g(p, "tipo_importe") or "").upper().startswith("G") else 0
        g["q"] = (g["q"] + _dec(_g(p, "cantidad") or 1)) if tipo == AMBULATORIO \
            else max(g["q"], _dec(_g(p, "cantidad") or 1))
    from .unitario import asignar_unitarios
    for cod, esperado in codigos_esp.items():
        if cod not in practicas_cod:
            continue
        pr = practicas_cod[cod]
        lista = [(k, v["q"], (lambda s_, q_: lambda val: abs(s_ - val) <= TOLERANCIA)(v["s"], v["q"]))
                 for k, v in pr.items()]
        unit = asignar_unitarios(esperado, tipo, lista)
        if not unit:
            continue
        malas = [(k, v) for k, v in pr.items() if k not in unit or abs(v["s"] - unit[k] * v["q"]) > TOLERANCIA]
        valores = sorted(set(unit.values()))
        un = valores[0] if len(valores) == 1 else None
        ej = (malas[0][1]["s"] / (malas[0][1]["q"] or 1)) if malas else (un or valores[0])
        esperado_txt = f"{un:.2f}" if un is not None else " / ".join(f"{x:.2f}" for x in valores)
        checks.append({"nivel": "codigo", "codigo": cod, "campo": "unitario", "etiqueta": "Importe unitario",
                       "esperado": esperado_txt if un is not None else f"{valores[-1]:.2f}",
                       "obtenido": f"{ej:.2f}", "diferencia": None, "ok": not malas, "parcial": False,
                       "nota": (f"{len(malas)} de {len(pr)} práctica(s) no valen el importe unitario del reporte"
                                if malas else (f"Dos aranceles en el período: {esperado_txt}" if un is None else None))})

    if ocr:
        for c in checks:
            if not c["ok"] and c["campo"] in ("saldo", "anticipo", "recargo", "mutual"):
                c["ok"], c["parcial"] = True, True
                c["nota"] = ((c.get("nota") or "") + " Leído por OCR: no afecta lo facturado.").strip()
    fallas = [c for c in checks if not c["ok"]]
    if fallas:
        estado = "DIFERENCIA"
    elif any(c["parcial"] for c in checks):
        estado = "OK_PARCIAL"
    else:
        estado = "OK"
    checks.sort(key=lambda c: (c["ok"], c["nivel"] != "general", c["codigo"] or "", c["campo"]))
    return {"estado": estado, "checks": checks, "filas": len(filas),
            "mensaje": (f"{len(fallas)} diferencia(s) contra los totales del reporte" if fallas
                        else "Coincide con los totales del reporte")}


def practicas_del_archivo(db: Session, a: Archivo) -> list[Practica]:
    ids = [int(x) for x in (a.vinculadas or [])]
    cond = Practica.archivo_id == a.id
    if ids:
        cond = or_(cond, Practica.id.in_(ids))
    return list(db.scalars(select(Practica).where(cond, Practica.estado != P_ELIMINADA)))


def controlar_archivo(db: Session, a: Archivo) -> dict:
    r = controlar(a.tipo, practicas_del_archivo(db, a), a.resumen_reporte, bool(a.leido_ocr))
    a.control_estado, a.control_detalle, a.control_at = r["estado"], r["checks"], datetime.utcnow()
    a.control_fallas = sum(1 for c in r["checks"] if not c["ok"])
    a.validado_total = r["estado"] in ("OK", "OK_PARCIAL") if r["estado"] != "SIN_TOTALES" else None
    return r


def archivos_afectados(db: Session, practica_ids: list[int]) -> list[Archivo]:
    """Archivos cuyo control depende de estas prácticas (propias o vinculadas por duplicado)."""
    if not practica_ids:
        return []
    arch_ids = set(db.scalars(select(Practica.archivo_id).where(Practica.id.in_(practica_ids))))
    out = {a.id: a for a in db.scalars(select(Archivo).where(Archivo.id.in_([i for i in arch_ids if i])))}
    ids = set(practica_ids)
    for aid, vinc in db.execute(select(Archivo.id, Archivo.vinculadas).where(Archivo.vinculadas.is_not(None))):
        if aid not in out and ids & {int(x) for x in (vinc or [])}:
            out[aid] = db.get(Archivo, aid)
    return list(out.values())


def recontrolar(db: Session, practica_ids: list[int]) -> None:
    for a in archivos_afectados(db, practica_ids):
        if a.resumen_reporte is not None:
            controlar_archivo(db, a)


NOTA_SALDO = "Honorario tomado de Saldo: el Total Fact. no coincidía con el reporte"


def aplicar_criterio(db: Session, a: Archivo, criterio: str, usuario: str | None) -> dict:
    """Prácticas Esp.: honorario de las filas H (o sin tipo) = Total Fact. (criterio normal) o Saldo.
    Total Fact. queda guardado como dato informativo y no se suma. No toca prácticas emitidas."""
    from ..audit import versionar
    if a.tipo != PRACTICAS_ESP or criterio not in ("TOTAL_FACT", "SALDO"):
        return {"cambiadas": 0, "estado": a.control_estado}
    cambiadas = 0
    for p in db.scalars(select(Practica).where(Practica.archivo_id == a.id, Practica.estado != P_ELIMINADA,
                                               Practica.estado != P_EMITIDA)):
        if (p.tipo_importe or "").upper().startswith("G"):
            continue
        base = p.total_fact if p.total_fact is not None else p.total
        nuevo = (p.saldo if criterio == "SALDO" else base) or Decimal("0")
        obs = [o for o in (p.observaciones or "").split("; ") if o and o != NOTA_SALDO]
        if criterio == "SALDO":
            obs.append(NOTA_SALDO)
        if p.honorario != nuevo or "; ".join(obs) != (p.observaciones or ""):
            p.honorario = nuevo
            p.total = (p.honorario or Decimal("0")) + (p.gasto or Decimal("0"))
            p.observaciones = "; ".join(obs) or None
            versionar(db, p, "criterio_saldo" if criterio == "SALDO" else "criterio_total_fact", usuario)
            cambiadas += 1
    a.criterio_honorario = criterio
    db.flush()
    r = controlar_archivo(db, a)
    return {"cambiadas": cambiadas, "estado": r["estado"]}
