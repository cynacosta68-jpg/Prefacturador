"""Administración de prácticas y Facturación a emitir (mismas filas, distinto estado)."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import auditar, jsonable, practica_dict, versionar
from ..config import settings
from ..db import get_db
from ..models import (P_APROBADA, P_ELIMINADA, P_EMITIDA, P_PENDIENTE, TIPOS, AppUser, Archivo, Practica,
                      PracticaVersion, Profesional)
from ..periodo import validar_periodo
from ..security import current_user
from ..services.analisis import estado_analisis, iniciar_analisis
from ..services.control import aplicar_criterio, controlar_archivo, recontrolar
from ..services.numeros import a_decimal, afiliado_numero, cod_practica
from ..services.parser_pdf import parsear_pdf
from ..bot.worker import nombre_archivo

router = APIRouter(prefix="/api", tags=["practicas"])


class AnalizarIn(BaseModel):
    tipo: str = Field(pattern="^(AMBULATORIO|PRACTICAS_ESP)$")
    periodo: str | None = None
    forzar: bool = False
    esperar: bool = False   # True = responde al terminar (scripts/tests); la interfaz usa segundo plano


@router.post("/practicas/analizar")
def analizar(data: AnalizarIn, user: AppUser = Depends(current_user)):
    periodo = validar_periodo(data.periodo) if data.periodo else None
    return iniciar_analisis(data.tipo, periodo, user.username, data.forzar, esperar=data.esperar)


@router.get("/practicas/analisis")
def estado_del_analisis(tipo: str, _: AppUser = Depends(current_user)):
    if tipo not in TIPOS:
        raise HTTPException(422, "Tipo inválido")
    return estado_analisis(tipo)


@router.post("/archivos/subir")
async def subir(tipo: str = Form(...), periodo: str = Form(""), files: list[UploadFile] = File(...),
                db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    """Carga manual de PDFs (p. ej. bajados a mano de Conexia) para el mismo circuito de análisis."""
    if tipo not in TIPOS:
        raise HTTPException(422, "Tipo inválido")
    periodo = validar_periodo(periodo or None)
    from ..models import ETIQUETA_TIPO
    from ..services.parser_pdf import buscar_profesional, identificar_reporte
    creados, repetidos, reactivados = [], [], []
    perfiles = None
    familia = {"PRACTICAS": "PRACTICAS_ESP"}
    for f in files[:200]:
        data = await f.read(settings.max_upload_mb * 1024 * 1024 + 1)
        if len(data) > settings.max_upload_mb * 1024 * 1024 or data[:4] != b"%PDF":
            repetidos.append({"nombre": f.filename, "motivo": "No es un PDF válido o supera el tamaño"})
            continue
        sha = hashlib.sha256(data).hexdigest()
        previo = db.scalar(select(Archivo).where(Archivo.sha256 == sha))
        con_practicas = bool(previo) and bool(db.scalar(select(func.count(Practica.id)).where(
            Practica.archivo_id == previo.id)))
        if previo and con_practicas:
            repetidos.append({"nombre": f.filename, "tipo": previo.tipo, "motivo":
                              f"Ya estaba cargado (duplicado) en {ETIQUETA_TIPO.get(previo.tipo, previo.tipo)}, "
                              f"período {previo.periodo}"})
            continue
        ident = identificar_reporte(data)      # solo el encabezado: rápido aunque el PDF sea "impreso"
        # El tipo lo define el encabezado del reporte, no la solapa desde la que se subió: un Ambulatorio subido en
        # Prácticas Esp. (o al revés) quedaba sin analizar "para no mezclar" y después no se podía volver a subir.
        detectado = familia.get(ident["tipo"], ident["tipo"])
        destino = detectado if detectado in TIPOS else tipo
        if previo:
            # Ya estaba cargado pero no dejó ninguna práctica (tipo equivocado, error de lectura o sin analizar):
            # en lugar de rechazarlo por duplicado se corrige el tipo y se deja listo para analizar otra vez.
            previo.tipo, previo.periodo = destino, periodo
            previo.analizado, previo.analizado_at, previo.error_lectura = False, None, None
            previo.advertencias, previo.filas, previo.duplicadas = None, 0, 0
            previo.control_estado, previo.control_fallas = None, 0
            reactivados.append({"id": previo.id, "nombre": previo.nombre_archivo, "tipo": destino})
            continue
        etiqueta = {"PRACTICAS": "Prácticas", "PRACTICAS_ESP": "Prácticas Esp"}.get(ident["tipo"])
        m = re.search(r"\b(\d{11})\b", f.filename or "")
        if perfiles is None:
            perfiles = list(db.execute(select(Profesional.cuit, Profesional.nombre)).all())
        cuit = (buscar_profesional(perfiles, ident["cuit"], ident["nombre"]) or ident["cuit"]
                or (m.group(1) if m else None))
        prof = db.scalar(select(Profesional).where(Profesional.cuit == cuit)) if cuit else None
        nombre = (nombre_archivo(prof.nombre, destino, None, "pdf", False, etiqueta) if prof
                  else re.sub(r'[\\/:*?"<>|]', "", f.filename or "reporte.pdf")[:250])
        a = Archivo(tipo=destino, periodo=periodo, cuit=cuit, profesional_id=prof.id if prof else None,
                    profesional_nombre=prof.nombre if prof else None, nombre_archivo=nombre, formato="pdf",
                    contenido=data, sha256=sha, tamanio=len(data), origen="manual")
        db.add(a)
        db.flush()
        creados.append({"id": a.id, "nombre": nombre, "cuit": cuit, "profesional": a.profesional_nombre,
                        "tipo": destino})
    auditar(db, user.username, "archivos.subidos", "tipo", tipo, {"creados": len(creados), "rechazados": len(repetidos),
                                                               "reactivados": len(reactivados)})
    db.commit()
    return {"creados": creados, "rechazados": repetidos, "reactivados": reactivados}


@router.get("/archivos")
def listar_archivos(tipo: str | None = None, periodo: str | None = None, cuit: str | None = None,
                    db: Session = Depends(get_db),
                    _: AppUser = Depends(current_user)):
    q = select(Archivo.id, Archivo.tipo, Archivo.periodo, Archivo.cuit, Archivo.profesional_nombre,
               Archivo.lugar_atencion, Archivo.domicilio, Archivo.nombre_archivo, Archivo.formato, Archivo.tamanio,
               Archivo.origen, Archivo.analizado, Archivo.filas, Archivo.duplicadas, Archivo.tipo_detectado,
               Archivo.validado_total, Archivo.advertencias, Archivo.control_estado, Archivo.control_at,
               Archivo.control_fallas, Archivo.error_lectura, Archivo.created_at).order_by(Archivo.id.desc())
    if tipo in TIPOS:
        q = q.where(Archivo.tipo == tipo)
    if periodo:
        q = q.where(Archivo.periodo == periodo)
    if cuit:
        q = q.where(Archivo.cuit == cuit)
    return [{k: jsonable(v) for k, v in r._mapping.items()} for r in db.execute(q.limit(2000))]


@router.post("/archivos/{aid}/reanalizar")
def reanalizar_archivo(aid: int, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    a = db.get(Archivo, aid)
    if not a:
        raise HTTPException(404, "Archivo inexistente")
    tipo = a.tipo
    a.ocr_cache = None                    # se vuelve a leer desde cero (también por OCR)
    a.error_lectura = None
    auditar(db, user.username, "archivo.volver_a_leer", "archivo", a.id, {"nombre": a.nombre_archivo})
    db.commit()
    db.close()
    r = iniciar_analisis(tipo, None, user.username, forzar=True, archivo_ids=[aid])
    return {**r, "tipo": tipo}


@router.delete("/archivos/{aid}")
def descartar_archivo(aid: int, con_practicas: bool = False, db: Session = Depends(get_db),
                      user: AppUser = Depends(current_user)):
    """Elimina un reporte subido o descargado. Si tiene prácticas (pendientes o aprobadas) se eliminan con él cuando se
    confirma (con_practicas=true). Nunca si alguna ya fue emitida en un template."""
    from ..models import PracticaVersion
    a = db.get(Archivo, aid)
    if not a:
        raise HTTPException(404, "Archivo inexistente")
    practicas = list(db.scalars(select(Practica).where(Practica.archivo_id == aid)))
    emitidas = [p for p in practicas if p.estado == P_EMITIDA]
    if emitidas:
        raise HTTPException(409, f"{len(emitidas)} práctica(s) de este reporte ya se emitieron en un template: "
                                 "deshacé ese template en Repositorios antes de eliminar el reporte")
    if practicas and not con_practicas:
        raise HTTPException(409, f"El reporte tiene {len(practicas)} práctica(s) cargadas")
    ids = [p.id for p in practicas]
    por_estado = {}
    for p in practicas:
        por_estado[p.estado] = por_estado.get(p.estado, 0) + 1
    if ids:
        from sqlalchemy import delete as _delete
        db.execute(_delete(PracticaVersion).where(PracticaVersion.practica_id.in_(ids)))
        db.execute(_delete(Practica).where(Practica.id.in_(ids)))
        # otros reportes que tenían vinculadas estas prácticas (el mismo reporte bajado por otra credencial)
        afectados = []
        for otro in db.scalars(select(Archivo).where(Archivo.id != aid, Archivo.vinculadas.isnot(None))):
            quedan = [x for x in (otro.vinculadas or []) if int(x) not in set(ids)]
            if len(quedan) != len(otro.vinculadas or []):
                otro.vinculadas = quedan or None
                afectados.append(otro)
    else:
        afectados = []
    auditar(db, user.username, "archivo.eliminado", "archivo", a.id,
            {"nombre": a.nombre_archivo, "cuit": a.cuit, "periodo": a.periodo, "practicas": por_estado,
             "error": a.error_lectura})
    db.delete(a)
    db.flush()
    for otro in afectados:
        controlar_archivo(db, otro)
    db.commit()
    return {"ok": True, "practicas_eliminadas": len(ids)}


@router.get("/archivos/{aid}/descargar")
def descargar_archivo(aid: int, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    a = db.get(Archivo, aid)
    if not a:
        raise HTTPException(404, "Archivo inexistente")
    auditar(db, user.username, "archivo.descargado", "archivo", a.id)
    db.commit()
    mime = "application/pdf" if a.formato == "pdf" else "text/html"
    return Response(a.contenido, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{_quote(a.nombre_archivo)}"})


def _quote(s: str) -> str:
    from urllib.parse import quote
    return quote(s)


def _condiciones(tipo: str | None, estado: str, periodo: str | None, q: str, control: str | None,
                 cuit: str | None = None) -> list:
    conds = [Practica.estado == estado]
    if tipo in TIPOS:
        conds.append(Practica.tipo == tipo)
    if periodo:
        conds.append(Practica.periodo == periodo)
    if cuit:
        conds.append(Practica.cuit == cuit)
    if q:
        like = f"%{q.strip()}%"
        conds.append(or_(Practica.profesional_nombre.ilike(like), Practica.cuit.ilike(like),
                         Practica.afiliado_denominacion.ilike(like), Practica.afiliado_numero.ilike(like),
                         Practica.rrn.ilike(like), Practica.cod_practica.ilike(like)))
    if control:
        estados = ("OK", "OK_PARCIAL") if control == "OK" else (control,)
        conds.append(Practica.archivo_id.in_(select(Archivo.id).where(Archivo.control_estado.in_(estados))))
    return conds


class Filtro(BaseModel):
    tipo: str | None = None
    estado: str = P_PENDIENTE
    periodo: str | None = None
    q: str = ""
    control: str | None = None
    cuit: str | None = None


def ids_por_filtro(db: Session, f: Filtro, limite: int = 20000) -> list[int]:
    return list(db.scalars(select(Practica.id).where(*_condiciones(f.tipo, f.estado, f.periodo, f.q, f.control, f.cuit))
                           .limit(limite)))


ORDEN_COLUMNAS = {
    "profesional": Practica.profesional_nombre, "domicilio": Practica.domicilio,
    "afiliado": Practica.afiliado_denominacion, "fecha": Practica.fecha_prestacion, "codigo": Practica.cod_practica,
    "cantidad": Practica.cantidad, "honorario": Practica.honorario, "gasto": Practica.gasto, "total": Practica.total,
    "rrn": Practica.rrn, "version": Practica.version, "tipo": Practica.tipo, "cuit": Practica.cuit,
}


@router.get("/practicas")
def listar(tipo: str | None = None, estado: str = P_PENDIENTE, periodo: str | None = None, q: str = "",
           control: str | None = None, cuit: str | None = None, pagina: int = 1, por_pagina: int = 200,
           orden: str | None = None, dir: str = "asc",
           db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    conds = _condiciones(tipo, estado, periodo, q, control, cuit)
    total, s_total, s_hon, s_gas = db.execute(
        select(func.count(Practica.id), func.coalesce(func.sum(Practica.total), 0),
               func.coalesce(func.sum(Practica.honorario), 0), func.coalesce(func.sum(Practica.gasto), 0))
        .where(*conds)).one()
    todas = por_pagina <= 0                      # 0 = "Todas"
    por_pagina = max(1, min(total, 20000)) if todas else max(20, min(por_pagina, 1000))
    paginas = max(1, -(-total // por_pagina))
    pagina = max(1, min(pagina, paginas))
    col = ORDEN_COLUMNAS.get(orden or "")
    orden_sql = ([col.desc() if dir == "desc" else col.asc()] if col is not None else []) + \
        [Practica.profesional_nombre, Practica.fecha_prestacion, Practica.id]
    filas = db.scalars(select(Practica).where(*conds).order_by(*orden_sql)
                       .offset((pagina - 1) * por_pagina).limit(por_pagina)).all()
    cuits = {p.cuit for p in filas}
    cuentas = dict(db.execute(select(Profesional.cuit, Profesional.cuenta).where(Profesional.cuit.in_(cuits))).all())
    arch = {p.archivo_id for p in filas if p.archivo_id}
    controles = dict(db.execute(select(Archivo.id, Archivo.control_estado).where(Archivo.id.in_(arch))).all())
    out = []
    for p in filas:
        d = practica_dict(p)
        d["cuenta_propia"] = bool(p.cuenta)          # cuenta puesta solo a esta práctica (edición masiva/individual)
        d["cuenta"] = p.cuenta or cuentas.get(p.cuit)
        d["control"] = controles.get(p.archivo_id)
        out.append(d)
    return {"filas": out, "total": total, "pagina": pagina, "paginas": paginas, "por_pagina": por_pagina,
            "todas": todas, "sumas": {"total": float(s_total), "honorario": float(s_hon), "gasto": float(s_gas)}}


@router.get("/practicas/contadores")
def contadores(periodo: str | None = None, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    q = select(Practica.tipo, Practica.estado, func.count(Practica.id)).group_by(Practica.tipo, Practica.estado)
    if periodo:
        q = q.where(Practica.periodo == periodo)
    out: dict = {}
    for t, e, n in db.execute(q):
        out.setdefault(t, {})[e] = n
    pend = db.execute(select(Archivo.tipo, func.count(Archivo.id)).where(Archivo.analizado.is_(False))
                      .group_by(Archivo.tipo)).all()
    err = db.execute(select(Archivo.tipo, func.count(Archivo.id)).where(Archivo.control_estado == "ERROR")
                     .group_by(Archivo.tipo)).all()
    return {"practicas": out, "archivos_sin_analizar": dict(pend), "archivos_con_error": dict(err)}


EDITABLES = {"afiliado_numero", "afiliado_denominacion", "fecha_prestacion", "cod_practica", "descripcion",
             "cantidad", "honorario", "gasto", "rrn", "domicilio", "observaciones", "cuit", "cuenta"}


def _aplicar(p: Practica, cambios: dict) -> dict:
    hechos = {}
    for k, v in cambios.items():
        if k not in EDITABLES:
            raise HTTPException(422, f"El campo {k} no es editable")
        antes = getattr(p, k)
        if k in ("cantidad", "honorario", "gasto"):
            v = a_decimal(v, default=None)
            if v is None or v < 0:
                raise HTTPException(422, f"{k}: importe inválido")
        elif k == "cod_practica":
            v = cod_practica(v, p.tipo)
            if not v:
                raise HTTPException(422, "Código de práctica inválido")
        elif k == "afiliado_numero":
            v = afiliado_numero(v)
        elif k == "cuit":
            v = re.sub(r"\D", "", str(v))
            if len(v) != 11:
                raise HTTPException(422, "CUIT inválido")
        elif k == "fecha_prestacion":
            v = _fecha(v)
        elif k == "cuenta":                      # vacía = vuelve a usar la cuenta del profesional
            v = (str(v or "").strip().upper() or None)
            if v and len(v) > 20:
                raise HTTPException(422, "Cuenta: máximo 20 caracteres")
        else:
            v = (str(v).strip() or None) if v is not None else None
        if jsonable(antes) != jsonable(v):
            setattr(p, k, v)
            hechos[k] = [jsonable(antes), jsonable(v)]
    if "honorario" in hechos or "gasto" in hechos:
        p.total = (p.honorario or Decimal("0")) + (p.gasto or Decimal("0"))
    return hechos


def _fecha(v) -> datetime:
    s = str(v or "").strip()
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    raise HTTPException(422, "Fecha inválida (usar dd/mm/aaaa hh:mm)")


@router.patch("/practicas/{pid}")
def editar(pid: int, cambios: dict, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    p = db.get(Practica, pid)
    if not p:
        raise HTTPException(404, "Práctica inexistente")
    if p.estado in (P_EMITIDA, P_ELIMINADA):
        raise HTTPException(409, "Primero deshacé el template o restaurá la práctica")
    hechos = _aplicar(p, cambios)
    if hechos:
        versionar(db, p, "edicion", user.username)
        auditar(db, user.username, "practica.edicion", "practica", p.id, {"cambios": hechos})
        db.flush()
        recontrolar(db, [p.id])
    db.commit()
    return practica_dict(p)


TRANSICIONES = {
    "aprobar": ({P_PENDIENTE}, P_APROBADA),
    "devolver": ({P_APROBADA}, P_PENDIENTE),        # "Eliminar" en Facturación a emitir
    "eliminar": ({P_PENDIENTE}, P_ELIMINADA),
    "restaurar": ({P_ELIMINADA}, P_PENDIENTE),
}


class BulkIn(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=20000)
    filtro: Filtro | None = None      # "todas las que coinciden con el filtro"
    accion: str = Field(pattern="^(aprobar|devolver|eliminar|restaurar|editar)$")
    cambios: dict | None = None
    # edición masiva: copia el importe impreso en el reporte (Total Fact.) de CADA fila a su honorario o a su gasto
    # (reportes que traen las columnas de honorario/gasto en 0 o cortadas)
    importe_reporte_a: str | None = Field(default=None, pattern="^(honorario|gasto)$")


@router.post("/practicas/bulk")
def bulk(data: BulkIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    if data.filtro is not None:
        data.ids = ids_por_filtro(db, data.filtro)
    if not data.ids:
        raise HTTPException(422, "No hay prácticas seleccionadas")
    filas = db.scalars(select(Practica).where(Practica.id.in_(data.ids))).all()
    ok, saltadas = 0, 0
    for p in filas:
        if data.accion == "editar":
            if p.estado in (P_EMITIDA, P_ELIMINADA) or not (data.cambios or data.importe_reporte_a):
                saltadas += 1
                continue
            cambios = dict(data.cambios or {})
            if data.importe_reporte_a and p.total_fact is not None and data.importe_reporte_a not in cambios:
                cambios[data.importe_reporte_a] = str(p.total_fact)
            if _aplicar(p, cambios):
                versionar(db, p, "edicion_masiva", user.username)
                ok += 1
            continue
        origenes, destino = TRANSICIONES[data.accion]
        if p.estado not in origenes:
            saltadas += 1
            continue
        p.estado = destino
        versionar(db, p, data.accion, user.username)
        ok += 1
    auditar(db, user.username, f"practicas.{data.accion}", "practica", None,
            {"cantidad": ok, "saltadas": saltadas, "ids": data.ids[:500], "cambios": data.cambios,
             **({"importe_reporte_a": data.importe_reporte_a} if data.importe_reporte_a else {})})
    if ok and data.accion in ("editar", "eliminar", "restaurar"):
        db.flush()
        recontrolar(db, data.ids)
    db.commit()
    return {"procesadas": ok, "saltadas": saltadas}


@router.get("/practicas/{pid}/versiones")
def versiones(pid: int, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    p = db.get(Practica, pid)
    if not p:
        raise HTTPException(404, "Práctica inexistente")
    vs = db.scalars(select(PracticaVersion).where(PracticaVersion.practica_id == pid)
                    .order_by(PracticaVersion.version.desc())).all()
    return {"practica": practica_dict(p, con_origen=True),
            "versiones": [{"version": v.version, "accion": v.accion, "usuario": v.usuario,
                           "fecha": jsonable(v.created_at), "datos": v.datos} for v in vs]}


class RestaurarIn(BaseModel):
    version: int


@router.post("/practicas/{pid}/restaurar-version")
def restaurar_version(pid: int, data: RestaurarIn, db: Session = Depends(get_db),
                      user: AppUser = Depends(current_user)):
    p = db.get(Practica, pid)
    v = db.scalar(select(PracticaVersion).where(PracticaVersion.practica_id == pid,
                                                PracticaVersion.version == data.version))
    if not p or not v:
        raise HTTPException(404, "Versión inexistente")
    if p.estado in (P_EMITIDA, P_ELIMINADA):
        raise HTTPException(409, "No se puede restaurar una práctica emitida o eliminada")
    cambios = {k: v.datos.get(k) for k in EDITABLES if k in v.datos}
    if cambios.get("fecha_prestacion"):
        cambios["fecha_prestacion"] = datetime.fromisoformat(cambios["fecha_prestacion"]).strftime("%d/%m/%Y %H:%M")
    hechos = _aplicar(p, {k: val for k, val in cambios.items() if val is not None})
    versionar(db, p, f"restaurada_v{data.version}", user.username)
    db.flush()
    recontrolar(db, [p.id])
    auditar(db, user.username, "practica.restaurar_version", "practica", p.id, {"version": data.version, "cambios": hechos})
    db.commit()
    return practica_dict(p)


# ── Control de totales ─────────────────────────────────────────────────────
@router.get("/control")
def control_resumen(tipo: str | None = None, periodo: str | None = None, db: Session = Depends(get_db),
                    _: AppUser = Depends(current_user)):
    q = select(Archivo.id, Archivo.nombre_archivo, Archivo.profesional_nombre, Archivo.tipo, Archivo.control_estado,
               Archivo.control_fallas, Archivo.filas, Archivo.control_at, Archivo.error_lectura,
               Archivo.criterio_honorario).where(Archivo.analizado.is_(True))
    if tipo in TIPOS:
        q = q.where(Archivo.tipo == tipo)
    if periodo:
        q = q.where(Archivo.periodo == periodo)
    return [{"archivo_id": r.id, "nombre": r.nombre_archivo, "profesional": r.profesional_nombre, "tipo": r.tipo,
             "estado": r.control_estado or "SIN_TOTALES", "fallas": r.control_fallas or 0, "filas": r.filas,
             "control_at": jsonable(r.control_at), "error": r.error_lectura, "criterio": r.criterio_honorario}
            for r in db.execute(q.order_by(Archivo.profesional_nombre, Archivo.id))]


@router.get("/archivos/{aid}/control")
def control_archivo(aid: int, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    a = db.get(Archivo, aid)
    if not a:
        raise HTTPException(404, "Archivo inexistente")
    r = controlar_archivo(db, a) if a.resumen_reporte is not None else {
        "estado": "SIN_TOTALES", "checks": [], "mensaje": "El reporte no trae totales legibles."}
    # prácticas eliminadas de este reporte: si el control no coincide, suele ser porque falta alguna de ellas
    from ..services.control import controlar, practicas_del_archivo
    elim = list(db.scalars(select(Practica).where(Practica.archivo_id == a.id, Practica.estado == P_ELIMINADA)
                           .order_by(Practica.fecha_prestacion)))
    from ..services.analisis import NOTA_SOBRANTE
    en_pdf = [p for p in elim if NOTA_SOBRANTE not in (p.observaciones or "")]
    con_eliminadas = None
    if en_pdf and a.resumen_reporte is not None and r["estado"] == "DIFERENCIA":
        con_eliminadas = controlar(a.tipo, practicas_del_archivo(db, a) + en_pdf, a.resumen_reporte)["estado"]
    db.commit()
    return {"archivo_id": a.id, "nombre": a.nombre_archivo, "profesional": a.profesional_nombre,
            "tipo": a.tipo, "criterio": a.criterio_honorario, "advertencias": a.advertencias or [],
            "filas": a.filas, "leido_ocr": bool(a.leido_ocr), "error": a.error_lectura, **r,
            "eliminadas": [{"id": p.id, "afiliado": p.afiliado_denominacion, "fecha": jsonable(p.fecha_prestacion),
                            "rrn": p.rrn, "codigo": p.codigo_original, "importe": jsonable(p.total),
                            "en_pdf": p in en_pdf} for p in elim],
            "coincide_restaurando": con_eliminadas in ("OK", "OK_PARCIAL") if con_eliminadas else False}


# ── Exportar a Excel y resumen de selección ─────────────────────────────────
class SeleccionIn(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=50000)
    filtro: Filtro | None = None
    seccion: str | None = None   # administracion | emitir: define el nombre del archivo


def _ids_seleccion(db: Session, data: SeleccionIn) -> list[int]:
    if data.ids:
        return data.ids
    if data.filtro is not None:
        return ids_por_filtro(db, data.filtro, limite=50000)
    raise HTTPException(422, "Indicá una selección o un filtro")


@router.post("/practicas/resumen")
def resumen_seleccion(data: SeleccionIn, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    """Cantidad de líneas e importes de la selección (también si abarca varias páginas)."""
    ids = _ids_seleccion(db, data)
    if not ids:
        return {"lineas": 0, "profesionales": 0, "honorario": 0.0, "gasto": 0.0, "importe": 0.0, "total_facturado": 0.0,
                "por_tipo": {}}
    tot = db.execute(select(func.count(Practica.id), func.count(func.distinct(Practica.cuit)),
                            func.coalesce(func.sum(Practica.honorario), 0), func.coalesce(func.sum(Practica.gasto), 0),
                            func.coalesce(func.sum(Practica.total), 0)).where(Practica.id.in_(ids))).one()
    por_tipo = {t: {"lineas": n, "importe": float(h + g)} for t, n, h, g in db.execute(
        select(Practica.tipo, func.count(Practica.id), func.coalesce(func.sum(Practica.honorario), 0),
               func.coalesce(func.sum(Practica.gasto), 0)).where(Practica.id.in_(ids)).group_by(Practica.tipo))}
    return {"lineas": tot[0], "profesionales": tot[1], "honorario": float(tot[2]), "gasto": float(tot[3]),
            "importe": float(tot[2] + tot[3]), "total_facturado": float(tot[4]), "por_tipo": por_tipo}


@router.post("/practicas/exportar")
def exportar_practicas(data: SeleccionIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    from datetime import datetime as _dt
    from urllib.parse import quote

    from ..models import ETIQUETA_TIPO
    from ..services.exportar import COLS_PRACTICAS, CONTROL_ETIQUETA, libro

    ids = _ids_seleccion(db, data)
    filas_db = []
    for i in range(0, len(ids), 1000):  # en tandas: listas largas de ids
        filas_db += db.scalars(select(Practica).where(Practica.id.in_(ids[i:i + 1000]))).all()
    filas_db.sort(key=lambda p: (p.profesional_nombre or "", p.fecha_prestacion or _dt.min, p.id))
    cuentas = dict(db.execute(select(Profesional.cuit, Profesional.cuenta)).all())
    arch = dict((r.id, (r.control_estado, r.nombre_archivo)) for r in db.execute(
        select(Archivo.id, Archivo.control_estado, Archivo.nombre_archivo)
        .where(Archivo.id.in_({p.archivo_id for p in filas_db if p.archivo_id}))))
    filas = []
    for p in filas_db:
        d = practica_dict(p)
        ctrl, nombre = arch.get(p.archivo_id, (None, None))
        d.update(cuenta=p.cuenta or cuentas.get(p.cuit), tipo_etiqueta=ETIQUETA_TIPO.get(p.tipo, p.tipo),
                 control_etiqueta=CONTROL_ETIQUETA.get(ctrl, ctrl), archivo_nombre=nombre)
        filas.append(d)
    estado = {"emitir": "APROBADA", "administracion": "PENDIENTE"}.get(data.seccion or "") or \
        (data.filtro.estado if data.filtro else (filas_db[0].estado if filas_db else ""))
    if data.seccion == "administracion" and data.filtro and data.filtro.estado == "ELIMINADA":
        estado = "ELIMINADA"
    seccion = {"APROBADA": "Facturacion_a_emitir", "PENDIENTE": "Administracion_practicas",
               "ELIMINADA": "Practicas_eliminadas"}.get(estado, "Practicas")
    titulo = {"APROBADA": "Facturación a emitir", "PENDIENTE": "Administración de prácticas",
              "ELIMINADA": "Prácticas eliminadas"}.get(estado, "Prácticas")
    contenido = libro([("Prácticas", COLS_PRACTICAS, filas, f"{titulo} — {len(filas)} líneas")])
    nombre = f"{seccion}_{_dt.now():%Y%m%d-%H%M}.xlsx"
    auditar(db, user.username, "practicas.exportar_excel", None, None,
            {"filas": len(filas), "estado": estado, "por_filtro": data.ids is None})
    db.commit()
    return Response(contenido, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})


# ── Totales por profesional (solo lectura) ───────────────────────────────────
def _condiciones_pp(periodo: str | None, desde: str | None, hasta: str | None, estado: str | None,
                    cuit: str | None = None) -> list:
    from datetime import timedelta
    conds = [Practica.estado == estado] if estado in (P_PENDIENTE, P_APROBADA, P_EMITIDA) \
        else [Practica.estado != P_ELIMINADA]
    if periodo:
        conds.append(Practica.periodo == periodo)
    try:
        if desde:
            conds.append(Practica.fecha_prestacion >= datetime.fromisoformat(desde))
        if hasta:
            conds.append(Practica.fecha_prestacion < datetime.fromisoformat(hasta) + timedelta(days=1))
    except ValueError:
        raise HTTPException(422, "Fecha inválida (AAAA-MM-DD)")
    if cuit:
        conds.append(Practica.cuit == cuit)
    return conds


def _totales_por_profesional(db: Session, conds: list) -> dict:
    from ..models import AMBULATORIO
    nombres = dict(db.execute(select(Profesional.cuit, Profesional.nombre)).all())
    acc: dict[str, dict] = {}
    unicas: dict[str, set] = {}
    for cuit, nombre, tipo, cant, total, rrn, cod, fecha, afil in db.execute(
            select(Practica.cuit, Practica.profesional_nombre, Practica.tipo, Practica.cantidad, Practica.total,
                   Practica.rrn, Practica.codigo_original, Practica.fecha_prestacion, Practica.afiliado_numero)
            .where(*conds)):
        k = cuit or "—"
        a = acc.setdefault(k, {"cuit": cuit, "profesional": nombres.get(cuit) or nombre or "(sin nombre)",
                               "amb_cant": 0.0, "amb_total": 0.0, "esp_cant": 0, "esp_total": 0.0, "lineas": 0})
        a["lineas"] += 1
        if tipo == AMBULATORIO:
            a["amb_cant"] += float(cant or 1)
            a["amb_total"] += float(total or 0)
        else:
            a["esp_total"] += float(total or 0)
            unicas.setdefault(k, set()).add((rrn, cod, fecha, afil))  # H + G = una práctica
    for k, s in unicas.items():
        acc[k]["esp_cant"] = len(s)
    filas = sorted(acc.values(), key=lambda x: x["profesional"])
    for f in filas:
        f["amb_total"], f["esp_total"] = round(f["amb_total"], 2), round(f["esp_total"], 2)
        f["total"] = round(f["amb_total"] + f["esp_total"], 2)
    tot = {k: round(sum(f[k] for f in filas), 2) for k in ("amb_cant", "amb_total", "esp_cant", "esp_total", "total")}
    tot["profesionales"] = len(filas)
    return {"filas": filas, "totales": tot}


@router.get("/practicas/por-profesional")
def por_profesional(periodo: str | None = None, desde: str | None = None, hasta: str | None = None,
                    estado: str | None = None, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    return _totales_por_profesional(db, _condiciones_pp(periodo, desde, hasta, estado))


@router.get("/practicas/por-profesional/excel")
def por_profesional_excel(periodo: str | None = None, desde: str | None = None, hasta: str | None = None,
                          estado: str | None = None, db: Session = Depends(get_db),
                          user: AppUser = Depends(current_user)):
    from urllib.parse import quote

    from ..services.exportar import Col, libro
    r = _totales_por_profesional(db, _condiciones_pp(periodo, desde, hasta, estado))
    cols = [Col("Profesional", "profesional", ancho=34), Col("CUIT", "cuit", ancho=13),
            Col("Ambulatorio: cantidad", "amb_cant", "monto", 13, True),
            Col("Ambulatorio: total extraído", "amb_total", "monto", 18, True),
            Col("Prácticas Esp: cantidad", "esp_cant", "entero", 13, True),
            Col("Prácticas Esp: total extraído", "esp_total", "monto", 18, True),
            Col("Total extraído", "total", "monto", 18, True)]
    rango = " ".join(x for x in (f"período {periodo}" if periodo else "todos los períodos",
                                 f"desde {desde}" if desde else "", f"hasta {hasta}" if hasta else "") if x)
    contenido = libro([("Por profesional", cols, r["filas"], f"Totales extraídos por profesional — {rango}")])
    auditar(db, user.username, "practicas.exportar_por_profesional", None, None,
            {"periodo": periodo, "desde": desde, "hasta": hasta, "estado": estado})
    db.commit()
    nombre = f"Totales_por_profesional_{periodo or 'todos'}.xlsx"
    return Response(contenido, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})


@router.get("/practicas/por-profesional/{cuit}")
def detalle_profesional(cuit: str, periodo: str | None = None, desde: str | None = None, hasta: str | None = None,
                        estado: str | None = None, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    conds = _condiciones_pp(periodo, desde, hasta, estado, cuit=cuit)
    filas = db.scalars(select(Practica).where(*conds)
                       .order_by(Practica.tipo, Practica.fecha_prestacion, Practica.id)).all()
    controles = dict(db.execute(select(Archivo.id, Archivo.control_estado)
                                .where(Archivo.id.in_({p.archivo_id for p in filas if p.archivo_id}))).all())
    out = []
    for p in filas:
        d = practica_dict(p)
        d["control"] = controles.get(p.archivo_id)
        out.append(d)
    resumen = _totales_por_profesional(db, conds)["filas"]
    prof = db.scalar(select(Profesional).where(Profesional.cuit == cuit))
    return {"cuit": cuit, "profesional": prof.nombre if prof else (filas[0].profesional_nombre if filas else cuit),
            "cuenta": prof.cuenta if prof else None, "resumen": resumen[0] if resumen else None, "filas": out}


# ── Criterio de honorarios en Prácticas Esp. (Total Fact. o Saldo) ───────────
class CriterioIn(BaseModel):
    criterio: str = Field(pattern="^(TOTAL_FACT|SALDO)$")


@router.post("/archivos/{aid}/criterio")
def cambiar_criterio(aid: int, data: CriterioIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    a = db.get(Archivo, aid)
    if not a or a.tipo != "PRACTICAS_ESP":
        raise HTTPException(404, "Reporte de Prácticas Esp. inexistente")
    r = aplicar_criterio(db, a, data.criterio, user.username)
    auditar(db, user.username, "archivo.criterio_honorario", "archivo", a.id, {"criterio": data.criterio, **r})
    db.commit()
    return r


class CriterioMasivoIn(BaseModel):
    periodo: str | None = None


@router.post("/control/criterio-saldo")
def criterio_saldo_masivo(data: CriterioMasivoIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    """Aplica 'honorario = Saldo' a los reportes de Prácticas Esp. cuyo control da diferencia."""
    q = select(Archivo).where(Archivo.tipo == "PRACTICAS_ESP", Archivo.control_estado == "DIFERENCIA",
                              or_(Archivo.criterio_honorario.is_(None), Archivo.criterio_honorario != "SALDO"))
    if data.periodo:
        q = q.where(Archivo.periodo == data.periodo)
    res = {"reportes": 0, "cambiadas": 0, "ahora_coinciden": 0, "siguen_con_diferencia": 0}
    for a in db.scalars(q).all():
        r = aplicar_criterio(db, a, "SALDO", user.username)
        res["reportes"] += 1
        res["cambiadas"] += r["cambiadas"]
        res["ahora_coinciden" if r["estado"] in ("OK", "OK_PARCIAL") else "siguen_con_diferencia"] += 1
    auditar(db, user.username, "control.criterio_saldo_masivo", None, None, {"periodo": data.periodo, **res})
    db.commit()
    return res



# ── Ajuste por importe unitario en reportes ya cargados ──────────────────────
@router.post("/archivos/{aid}/ajustar-unitario")
def ajustar_unitario_archivo(aid: int, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    from ..services.analisis import reajustar_archivo
    a = db.get(Archivo, aid)
    if not a:
        raise HTTPException(404, "Reporte inexistente")
    try:
        r = reajustar_archivo(db, a, user.username)
    except Exception as e:
        raise HTTPException(422, f"No se pudo releer el reporte: {(str(e).splitlines() or ['?'])[0]}")
    db.commit()
    return r


class AjusteMasivoIn(BaseModel):
    periodo: str | None = None
    tipo: str | None = None


@router.post("/control/ajustar-unitario")
def ajustar_unitario_masivo(data: AjusteMasivoIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    """Reprocesa con el ajuste por importe unitario los reportes cuyo control da diferencia."""
    from ..services.analisis import reajustar_archivo
    q = select(Archivo.id).where(Archivo.control_estado == "DIFERENCIA")
    if data.periodo:
        q = q.where(Archivo.periodo == data.periodo)
    if data.tipo in TIPOS:
        q = q.where(Archivo.tipo == data.tipo)
    res = {"reportes": 0, "cambiadas": 0, "ahora_coinciden": 0, "siguen_con_diferencia": 0, "errores": 0,
           "protegidas_emitidas": 0}
    for aid in list(db.scalars(q)):
        a = db.get(Archivo, aid)
        try:
            with db.begin_nested():
                r = reajustar_archivo(db, a, user.username)
        except Exception:
            res["errores"] += 1
            continue
        res["reportes"] += 1
        res["cambiadas"] += r["cambiadas"]
        res["protegidas_emitidas"] += r["protegidas_emitidas"]
        res["ahora_coinciden" if r["estado"] in ("OK", "OK_PARCIAL") else "siguen_con_diferencia"] += 1
    db.commit()
    return res



# ── Revisar información ya cargada (relee todos los reportes del período) ────
class RevisionIn(BaseModel):
    periodo: str | None = None
    tipo: str | None = None
    esperar: bool = False


@router.post("/control/revisar")
def revisar_cargado(data: RevisionIn, user: AppUser = Depends(current_user)):
    from ..services.analisis import iniciar_revision
    periodo = validar_periodo(data.periodo) if data.periodo else None
    return iniciar_revision(periodo, data.tipo if data.tipo in TIPOS else None, user.username, data.esperar)


@router.get("/control/revision")
def estado_de_revision(_: AppUser = Depends(current_user)):
    from ..services.analisis import estado_revision
    return estado_revision()



# ── Actualizar códigos de práctica ya cargados con la regla vigente ──────────
class ActualizarCodigosIn(BaseModel):
    incluir_emitidas: bool = False


@router.post("/practicas/actualizar-codigos")
def actualizar_codigos(data: ActualizarCodigosIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    """Recalcula el código EVWEB (6 dígitos) de las prácticas ya cargadas desde su código original
    (Ambulatorio: 'A4201010' → '420101') y su clave anti-duplicados. Respeta los códigos editados a mano."""
    estados = [P_PENDIENTE, P_APROBADA] + ([P_EMITIDA] if data.incluir_emitidas else [])
    res = {"revisadas": 0, "actualizadas": 0, "editadas_a_mano": 0, "claves_actualizadas": 0,
           "emitidas_sin_tocar": db.scalar(select(func.count(Practica.id)).where(Practica.estado == P_EMITIDA))
           if not data.incluir_emitidas else 0}
    filas = list(db.scalars(select(Practica).where(Practica.estado.in_(estados)).order_by(Practica.archivo_id,
                                                                                            Practica.id)))
    for p in filas:
        res["revisadas"] += 1
        nuevo = cod_practica(p.codigo_original, p.tipo) or p.cod_practica
        dig = "".join(ch for ch in (p.codigo_original or "") if ch.isdigit())
        regla_vieja = dig[-6:] if dig else None
        if nuevo != p.cod_practica and p.cod_practica not in (regla_vieja, nuevo, None, ""):
            res["editadas_a_mano"] += 1            # alguien lo cambió a mano: se respeta
            nuevo = p.cod_practica
        if nuevo != p.cod_practica:
            antes = p.cod_practica
            p.cod_practica = nuevo
            versionar(db, p, "codigo_actualizado", user.username)
            res["actualizadas"] += 1
            p.observaciones = "; ".join(x for x in ((p.observaciones or ""),
                                                     f"Código EVWEB actualizado {antes} → {nuevo}") if x)[:2000]
    db.flush()
    from ..services.analisis import recalcular_claves
    res["claves_actualizadas"] = recalcular_claves(db)
    auditar(db, user.username, "practicas.actualizar_codigos", None, None, res)
    db.commit()
    return res
