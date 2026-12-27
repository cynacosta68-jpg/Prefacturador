"""Facturación a emitir → Preparar template → Vista previa → ¿Aceptar? → Repositorios (con DESHACER)."""
from __future__ import annotations

import io
import zipfile
from datetime import datetime
from decimal import Decimal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import auditar, jsonable, versionar
from ..db import get_db
from ..models import (ETIQUETA_TIPO, P_APROBADA, P_EMITIDA, TIPOS, AppUser, Archivo, LoteTemplate, Practica,
                      Profesional)
from ..security import current_user
from ..services import template_evweb as tpl
from ..services.control import archivos_afectados, controlar_archivo

router = APIRouter(prefix="/api", tags=["templates"])


class PrepararIn(BaseModel):
    ids: list[int] | None = None   # vacío = todas las aprobadas (del período, si se indica)
    periodo: str | None = None
    filtro: dict | None = None     # "todas las que coinciden" en Facturación a emitir


def _aprobadas(db: Session, data: PrepararIn) -> list[Practica]:
    if data.filtro and not data.ids:
        from .practicas import Filtro, ids_por_filtro
        data.ids = ids_por_filtro(db, Filtro(**(data.filtro | {"estado": P_APROBADA})))
        if not data.ids:
            return []
    q = select(Practica).where(Practica.estado == P_APROBADA)
    if data.ids:
        q = q.where(Practica.id.in_(data.ids))
    elif data.periodo:
        q = q.where(Practica.periodo == data.periodo)
    return list(db.scalars(q.order_by(Practica.profesional_nombre, Practica.fecha_prestacion, Practica.id)))


def _profesionales(db: Session) -> dict[str, Profesional]:
    return {p.cuit: p for p in db.scalars(select(Profesional))}


def _control(db: Session, practicas: list[Practica]) -> dict:
    """Control de totales de todos los reportes de donde salen estas prácticas (recalculado ahora)."""
    items = []
    for a in sorted(archivos_afectados(db, [p.id for p in practicas]), key=lambda x: x.profesional_nombre or ""):
        r = controlar_archivo(db, a) if a.resumen_reporte is not None else {"estado": "SIN_TOTALES", "checks": []}
        items.append({"archivo_id": a.id, "nombre": a.nombre_archivo, "profesional": a.profesional_nombre,
                      "estado": r["estado"], "fallas": [c for c in r["checks"] if not c["ok"]][:30]})
    return {"archivos": items,
            "bloqueado": any(i["estado"] == "DIFERENCIA" for i in items),
            "sin_totales": sum(1 for i in items if i["estado"] == "SIN_TOTALES")}


@router.post("/templates/preparar")
def preparar(data: PrepararIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    practicas = _aprobadas(db, data)
    if not practicas:
        raise HTTPException(400, "No hay prácticas aprobadas para preparar")
    ok, mal = tpl.construir(practicas, _profesionales(db))
    control = _control(db, practicas)
    auditar(db, user.username, "template.preparado", None, None,
            {"validas": len(ok), "con_error": len(mal), "bloqueado_por_control": control["bloqueado"]})
    db.commit()
    return {
        "control": control,
        "columnas": tpl.COLUMNAS,
        "filas": [tpl.serializable(f) for f in ok],
        "errores": [tpl.serializable(f) for f in mal],
        "totales": {"filas": len(ok), "honorario": round(sum(f["honorario"] for f in ok), 2),
                    "gasto": round(sum(f["gasto"] for f in ok), 2)},
    }


class AceptarIn(BaseModel):
    ids: list[int] = Field(min_length=1)
    forzar: bool = False              # emitir aunque el control de totales dé diferencias
    motivo: str | None = Field(default=None, max_length=1000)


@router.post("/templates/aceptar")
def aceptar(data: AceptarIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    """El servidor vuelve a construir el template con los ids (no confía en lo que muestra el navegador)."""
    practicas = _aprobadas(db, PrepararIn(ids=data.ids))
    ok, mal = tpl.construir(practicas, _profesionales(db))
    if not ok:
        raise HTTPException(400, "Ninguna fila válida para emitir")
    control = _control(db, practicas)
    if control["bloqueado"]:
        if not data.forzar or len((data.motivo or "").strip()) < 10:
            db.commit()  # guarda el control recalculado
            con_dif = [i["profesional"] or i["nombre"] for i in control["archivos"] if i["estado"] == "DIFERENCIA"]
            raise HTTPException(409, "El control de totales no coincide con el reporte en: " + ", ".join(con_dif)
                                + ". Corregí las prácticas o justificá la emisión.")
        auditar(db, user.username, "template.emitido_con_diferencias", None, None,
                {"motivo": data.motivo.strip(), "archivos": [i["archivo_id"] for i in control["archivos"]
                                                            if i["estado"] == "DIFERENCIA"]})
    periodo = max(p.periodo for p in practicas)
    version = (db.scalar(select(func.max(LoteTemplate.version)).where(LoteTemplate.periodo == periodo)) or 0) + 1
    contenido = tpl.a_xlsx(ok)
    nombre = f"Template_EVWEB_{periodo}_v{version}_{datetime.now().strftime('%Y%m%d-%H%M')}.xlsx"
    tipos = sorted({f["_tipo"] for f in ok})
    lote = LoteTemplate(periodo=periodo, version=version, estado="EMITIDO",
                        tipos=", ".join(ETIQUETA_TIPO[t] for t in tipos), filas=len(ok),
                        total_honorario=Decimal(str(round(sum(f["honorario"] for f in ok), 2))),
                        total_gasto=Decimal(str(round(sum(f["gasto"] for f in ok), 2))),
                        nombre_archivo=nombre, contenido=contenido,
                        snapshot=[tpl.serializable(f) for f in ok], creado_por=user.username)
    db.add(lote)
    db.flush()
    ids_ok = {f["_practica_id"] for f in ok}
    for p in practicas:
        if p.id in ids_ok:
            p.estado, p.lote_id = P_EMITIDA, lote.id
            versionar(db, p, f"emitida_lote_{lote.id}", user.username)
    auditar(db, user.username, "template.emitido", "lote", lote.id,
            {"version": version, "periodo": periodo, "filas": len(ok), "excluidas_por_error": len(mal),
             "control": {i["nombre"]: i["estado"] for i in control["archivos"]},
             "forzado": control["bloqueado"], "motivo": data.motivo if control["bloqueado"] else None})
    db.commit()
    return {"lote_id": lote.id, "version": version, "nombre": nombre, "filas": len(ok),
            "excluidas": [tpl.serializable(f) for f in mal]}


def _lote(l: LoteTemplate) -> dict:
    return {"id": l.id, "periodo": l.periodo, "version": l.version, "estado": l.estado, "tipos": l.tipos,
            "filas": l.filas, "total_honorario": jsonable(l.total_honorario), "total_gasto": jsonable(l.total_gasto),
            "nombre_archivo": l.nombre_archivo, "creado_por": l.creado_por, "created_at": jsonable(l.created_at),
            "deshecho_por": l.deshecho_por, "deshecho_at": jsonable(l.deshecho_at)}


@router.get("/lotes")
def lotes(periodo: str | None = None, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    q = select(LoteTemplate).order_by(LoteTemplate.id.desc())
    if periodo:
        q = q.where(LoteTemplate.periodo == periodo)
    return [_lote(l) for l in db.scalars(q)]


@router.get("/lotes/{lid}/descargar")
def descargar_lote(lid: int, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    l = db.get(LoteTemplate, lid)
    if not l:
        raise HTTPException(404, "Lote inexistente")
    auditar(db, user.username, "lote.descargado", "lote", l.id)
    db.commit()
    return Response(l.contenido, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(l.nombre_archivo)}"})


@router.post("/lotes/{lid}/deshacer")
def deshacer(lid: int, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    l = db.get(LoteTemplate, lid)
    if not l or l.estado != "EMITIDO":
        raise HTTPException(400, "El lote no existe o ya fue deshecho")
    n = 0
    for p in db.scalars(select(Practica).where(Practica.lote_id == lid, Practica.estado == P_EMITIDA)):
        p.estado, p.lote_id = P_APROBADA, None
        versionar(db, p, f"deshecho_lote_{lid}", user.username)
        n += 1
    l.estado, l.deshecho_por, l.deshecho_at = "DESHECHO", user.username, datetime.utcnow()
    auditar(db, user.username, "lote.deshecho", "lote", l.id, {"practicas_devueltas": n})
    db.commit()
    return {"ok": True, "practicas_devueltas": n}


def _zip_response(nombre: str, archivos: list[tuple[str, bytes]]) -> Response:
    buf = io.BytesIO()
    usados: dict[str, int] = {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, data in archivos:
            k = usados.get(n, 0)
            usados[n] = k + 1
            if k:
                base, _, ext = n.rpartition(".")
                n = f"{base} ({k + 1}).{ext}"
            zf.writestr(n, data)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})


@router.get("/repositorio/templates.zip")
def zip_templates(periodo: str | None = None, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    q = select(LoteTemplate).where(LoteTemplate.estado == "EMITIDO")
    if periodo:
        q = q.where(LoteTemplate.periodo == periodo)
    ls = db.scalars(q.order_by(LoteTemplate.id)).all()
    if not ls:
        raise HTTPException(404, "No hay templates emitidos")
    auditar(db, user.username, "repositorio.zip_templates", None, None, {"periodo": periodo, "lotes": len(ls)})
    db.commit()
    return _zip_response(f"Templates_EVWEB_{periodo or 'todos'}.zip", [(l.nombre_archivo, l.contenido) for l in ls])


@router.get("/repositorio/pdfs.zip")
def zip_pdfs(periodo: str | None = None, tipo: str | None = None, cuit: str | None = None,
             db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    q = select(Archivo)
    if periodo:
        q = q.where(Archivo.periodo == periodo)
    if cuit:
        q = q.where(Archivo.cuit == cuit)
    if tipo in TIPOS:
        q = q.where(Archivo.tipo == tipo)
    arch = db.scalars(q.order_by(Archivo.profesional_nombre, Archivo.id)).all()
    if not arch:
        raise HTTPException(404, "No hay reportes descargados para ese filtro")
    auditar(db, user.username, "repositorio.zip_pdfs", None, None, {"periodo": periodo, "tipo": tipo, "archivos": len(arch)})
    db.commit()
    sufijo = ETIQUETA_TIPO.get(tipo or "", "Todos").replace(" ", "_")
    return _zip_response(f"Reportes_{sufijo}_{periodo or 'todos'}.zip", [(a.nombre_archivo, a.contenido) for a in arch])


@router.get("/repositorio/resumen")
def resumen_repo(db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    filas = db.execute(select(Archivo.periodo, Archivo.tipo, func.count(Archivo.id))
                       .group_by(Archivo.periodo, Archivo.tipo).order_by(Archivo.periodo.desc())).all()
    out: dict = {}
    for per, t, n in filas:
        out.setdefault(per, {})[t] = n
    return out
