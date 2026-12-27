"""Importa 'Base de datos usuarios' (Profesional, Matricula, CUIT, Categoria, Especialidad, Cuenta,
Usuario Conexia, Clave Conexia). Una fila por acceso: el mismo CUIT puede repetirse con otro usuario."""
from __future__ import annotations

import io
import re
import unicodedata

import openpyxl
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import auditar
from ..models import Credencial, Profesional
from ..security import cifrar

SINONIMOS = {
    "nombre": ["profesional", "nombre", "prestador"],
    "matricula": ["matricula"],
    "cuit": ["cuit", "cuil"],
    "categoria": ["categoria"],
    "especialidad": ["especialidad"],
    "cuenta": ["cuenta", "nro cuenta"],
    "usuario": ["usuario conexia", "usuario", "user", "login"],
    "clave": ["clave conexia", "clave", "password", "contrasena"],
}
SIN_DATOS = ("sin datos", "sin dato", "s/d", "-", "")


def _n(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip().lower()


def _texto(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def leer_base(data: bytes) -> list[dict]:
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    filas = list(ws.iter_rows(values_only=True))
    wb.close()
    hdr_idx, cols = None, {}
    for i, fila in enumerate(filas[:15]):
        hs = [_n(c) for c in fila]
        encontrados = {}
        for campo, sins in SINONIMOS.items():
            for j, h in enumerate(hs):
                if h and any(h == s or h.startswith(s) for s in sins) and j not in encontrados.values():
                    encontrados[campo] = j
                    break
        if {"nombre", "cuit"} <= encontrados.keys():
            hdr_idx, cols = i, encontrados
            break
    if hdr_idx is None:
        raise ValueError("No encontré las columnas Profesional y CUIT en la primera hoja")
    out = []
    for fila in filas[hdr_idx + 1:]:
        if not fila or all(c in (None, "") for c in fila):
            continue
        g = lambda k: _texto(fila[cols[k]]) if k in cols and cols[k] < len(fila) else ""
        cuit = re.sub(r"\D", "", g("cuit"))
        if len(cuit) != 11:
            continue
        out.append({"nombre": re.sub(r"\s+", " ", g("nombre")), "matricula": g("matricula"), "cuit": cuit,
                    "categoria": g("categoria"), "especialidad": g("especialidad"),
                    "cuenta": g("cuenta").upper(), "usuario": g("usuario"), "clave": g("clave")})
    return out


def importar_base(db: Session, data: bytes, usuario: str, reemplazar: bool = False) -> dict:
    filas = leer_base(data)
    stats = {"filas": len(filas), "profesionales_nuevos": 0, "profesionales_actualizados": 0,
             "accesos_nuevos": 0, "accesos_actualizados": 0, "sin_credenciales": 0, "accesos_inactivados": 0}
    vistos: set[tuple[int, str]] = set()
    por_cuit = {p.cuit: p for p in db.scalars(select(Profesional))}
    for f in filas:
        p = por_cuit.get(f["cuit"])
        if p is None:
            p = Profesional(cuit=f["cuit"], nombre=f["nombre"])
            db.add(p)
            db.flush()
            por_cuit[f["cuit"]] = p
            stats["profesionales_nuevos"] += 1
        else:
            stats["profesionales_actualizados"] += 1
        p.nombre = f["nombre"] or p.nombre
        p.matricula = f["matricula"] or p.matricula
        p.categoria = f["categoria"] or p.categoria
        p.especialidad = f["especialidad"] or p.especialidad
        p.cuenta = f["cuenta"] or p.cuenta
        p.activo = True

        u = f["usuario"]
        if _n(u).startswith(SIN_DATOS[:2]) or not u:
            stats["sin_credenciales"] += 1
            continue
        c = next((c for c in p.credenciales if c.usuario_conexia == u), None)
        if c is None:
            c = Credencial(profesional=p, usuario_conexia=u)
            db.add(c)
            stats["accesos_nuevos"] += 1
        else:
            stats["accesos_actualizados"] += 1
        sin_clave = _n(f["clave"]).startswith(SIN_DATOS[:2]) or not f["clave"]
        c.clave_cifrada = None if sin_clave else cifrar(f["clave"])
        c.estado = "sin_datos" if sin_clave else "ok"
        db.flush()
        vistos.add((p.id, u))

    if reemplazar:
        for c in db.scalars(select(Credencial)):
            if (c.profesional_id, c.usuario_conexia) not in vistos and c.estado != "inactiva":
                c.estado = "inactiva"
                stats["accesos_inactivados"] += 1
    auditar(db, usuario, "usuarios.importar", "base", None, stats)
    db.commit()
    return stats
