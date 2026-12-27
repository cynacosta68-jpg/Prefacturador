from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import auditar, jsonable
from ..bot.throttle import DEFAULTS, mezclar
from ..bot.worker import worker_vivo
from ..db import get_db
from ..models import ETIQUETA_TIPO, TIPOS, AppUser, Archivo, Credencial, Job, JobLog, JobTarea, Parametro, Profesional
from ..periodo import etiqueta, validar_periodo
from ..security import current_user, require_admin

router = APIRouter(prefix="/api/facturacion", tags=["facturacion"])


@router.get("/parametros")
def ver_parametros(db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    p = db.get(Parametro, "bot.throttle")
    return {"valores": mezclar(p.valor if p else {}), "defaults": DEFAULTS}


@router.put("/parametros")
def guardar_parametros(valores: dict, db: Session = Depends(get_db), user: AppUser = Depends(require_admin)):
    limpio = mezclar(valores)
    for k in ("pausa_entre_cuits", "pausa_entre_credenciales", "pausa_larga"):
        a, b = limpio[k]
        if not (0 <= float(a) <= float(b) <= 3600):
            raise HTTPException(422, f"Rango inválido en {k}")
    if int(limpio["max_logins_hora"]) < 1:
        raise HTTPException(422, "max_logins_hora debe ser ≥ 1")
    p = db.get(Parametro, "bot.throttle") or Parametro(clave="bot.throttle", valor={})
    p.valor = limpio
    db.merge(p)
    auditar(db, user.username, "parametros.bot", "parametro", "bot.throttle", limpio)
    db.commit()
    return {"valores": limpio}


class IniciarIn(BaseModel):
    tipo: str = Field(pattern="^(AMBULATORIO|PRACTICAS_ESP)$")
    periodo: str | None = None
    redescargar: bool = False          # False = omite CUIT/credencial ya descargados en el período
    cuits: list[str] | None = None     # opcional: solo algunos CUIT


def _resumen_job(db: Session, j: Job, estados: Counter | None = None) -> dict:
    if estados is None:
        estados = Counter(dict(db.execute(select(JobTarea.estado, func.count(JobTarea.id))
                                          .where(JobTarea.job_id == j.id).group_by(JobTarea.estado)).all()))
    total = sum(estados.values())
    hechas = sum(v for k, v in estados.items() if k not in ("pendiente", "ejecutando"))
    return {"id": j.id, "tipo": j.tipo, "tipo_etiqueta": ETIQUETA_TIPO[j.tipo], "periodo": j.periodo,
            "periodo_etiqueta": etiqueta(j.periodo), "estado": j.estado, "mensaje": j.mensaje,
            "creado_por": j.creado_por, "created_at": jsonable(j.created_at), "started_at": jsonable(j.started_at),
            "finished_at": jsonable(j.finished_at), "heartbeat": jsonable(j.heartbeat),
            "tareas": dict(estados), "total": total, "hechas": hechas,
            "progreso": round(100 * hechas / total) if total else 0}


@router.post("/iniciar")
def iniciar(data: IniciarIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    try:
        periodo = validar_periodo(data.periodo)
    except ValueError as e:
        raise HTTPException(422, str(e))
    # Si ya hay un job abierto del mismo tipo y período, se reanuda en vez de duplicarlo
    abierto = db.scalar(select(Job).where(Job.tipo == data.tipo, Job.periodo == periodo,
                                          Job.estado.in_(("pendiente", "ejecutando", "pausado"))))
    if abierto:
        if abierto.estado == "pausado":
            abierto.estado = "pendiente"
            auditar(db, user.username, "job.reanudado", "job", abierto.id)
            db.commit()
        return {"reanudado": True, **_resumen_job(db, abierto)}

    creds = db.execute(
        select(Credencial, Profesional).join(Profesional)
        .where(Profesional.activo.is_(True), Credencial.estado == "ok")
        .order_by(Credencial.usuario_conexia, Profesional.nombre)).all()
    if data.cuits:
        filtro = {c.replace("-", "").strip() for c in data.cuits}
        creds = [(c, p) for c, p in creds if p.cuit in filtro]
    if not creds:
        raise HTTPException(400, "No hay accesos habilitados. Cargá la base en Usuarios.")

    ya = set()
    if not data.redescargar:
        ya = set(db.execute(select(Archivo.cuit, Archivo.usuario_conexia)
                            .where(Archivo.tipo == data.tipo, Archivo.periodo == periodo)).all())
    j = Job(tipo=data.tipo, periodo=periodo, estado="pendiente", creado_por=user.username,
            params={"redescargar": data.redescargar})
    db.add(j)
    db.flush()
    orden = 0
    omitidas = 0
    for c, p in creds:  # agrupadas por usuario de Conexia (criterio de agrupamiento)
        orden += 1
        estado, msg = "pendiente", None
        if (p.cuit, c.usuario_conexia) in ya:
            estado, msg, omitidas = "omitida", "Ya descargado en este período", omitidas + 1
        db.add(JobTarea(job_id=j.id, credencial_id=c.id, profesional_id=p.id, grupo=c.usuario_conexia,
                        cuit=p.cuit, profesional_nombre=p.nombre, orden=orden, estado=estado, mensaje=msg))
    auditar(db, user.username, "job.creado", "job", j.id,
            {"tipo": data.tipo, "periodo": periodo, "tareas": orden, "omitidas": omitidas})
    db.commit()
    return {"reanudado": False, **_resumen_job(db, j)}


@router.get("/jobs")
def listar_jobs(tipo: str | None = None, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    q = select(Job).order_by(Job.id.desc()).limit(30)
    if tipo in TIPOS:
        q = q.where(Job.tipo == tipo)
    jobs = list(db.scalars(q))
    por_job: dict[int, Counter] = {j.id: Counter() for j in jobs}
    for jid, est, n in db.execute(select(JobTarea.job_id, JobTarea.estado, func.count(JobTarea.id))
                                  .where(JobTarea.job_id.in_(list(por_job) or [0]))
                                  .group_by(JobTarea.job_id, JobTarea.estado)):
        por_job[jid][est] = n
    return {"worker_activo": worker_vivo(), "jobs": [_resumen_job(db, j, por_job[j.id]) for j in jobs]}


@router.get("/activo")
def job_activo(db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    """Liviano, para el indicador del menú: solo la corrida en curso (si hay)."""
    j = db.scalar(select(Job).where(Job.estado.in_(("pendiente", "ejecutando"))).order_by(Job.id.desc()).limit(1))
    return {"job": _resumen_job(db, j) if j else None}


@router.get("/jobs/{jid}")
def ver_job(jid: int, desde_log: int = 0, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    j = db.get(Job, jid)
    if not j:
        raise HTTPException(404, "Job inexistente")
    tareas = [{"id": t.id, "grupo": t.grupo, "cuit": t.cuit, "profesional": t.profesional_nombre,
               "estado": t.estado, "intentos": t.intentos, "mensaje": t.mensaje, "archivos": t.archivos}
              for t in j.tareas]
    logs = db.scalars(select(JobLog).where(JobLog.job_id == jid, JobLog.id > desde_log)
                      .order_by(JobLog.id.desc()).limit(300)).all()
    return {**_resumen_job(db, j), "worker_activo": worker_vivo(), "detalle_tareas": tareas,
            "logs": [{"id": l.id, "ts": jsonable(l.ts), "nivel": l.nivel, "mensaje": l.mensaje}
                     for l in reversed(logs)]}


@router.post("/jobs/{jid}/{accion}")
def controlar(jid: int, accion: str, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    j = db.get(Job, jid)
    if not j:
        raise HTTPException(404, "Job inexistente")
    if accion == "pausar" and j.estado in ("pendiente", "ejecutando"):
        j.estado = "pausado"
    elif accion == "reanudar" and j.estado in ("pausado", "error"):
        j.estado, j.mensaje = "pendiente", None
    elif accion == "cancelar" and j.estado in ("pendiente", "ejecutando", "pausado"):
        j.estado = "cancelado"
    elif accion == "reintentar_errores" and j.estado in ("finalizado", "pausado", "error", "cancelado"):
        n = 0
        for t in j.tareas:
            if t.estado == "error" and t.mensaje != "Credencial inválida":
                t.estado, t.intentos, n = "pendiente", 0, n + 1
        if not n:
            raise HTTPException(400, "No hay tareas con error para reintentar")
        j.estado, j.finished_at = "pendiente", None
    else:
        raise HTTPException(400, f"No se puede '{accion}' un job en estado {j.estado}")
    auditar(db, user.username, f"job.{accion}", "job", j.id)
    db.commit()
    return _resumen_job(db, j)


@router.get("/exportar")
def exportar(periodo: str | None = None, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    """Excel del período: tareas del bot por CUIT (una hoja por tipo) y reportes descargados."""
    from datetime import datetime as _dt
    from urllib.parse import quote

    from fastapi.responses import Response

    from ..services.exportar import CONTROL_ETIQUETA, Col, libro

    try:
        periodo = validar_periodo(periodo)
    except ValueError as e:
        raise HTTPException(422, str(e))
    cols_t = [Col("Usuario Conexia", "grupo", ancho=18), Col("Profesional", "profesional", ancho=32),
              Col("CUIT", "cuit", ancho=13), Col("Estado", "estado", ancho=11), Col("Intentos", "intentos", "entero", 9),
              Col("Archivos", "archivos", "entero", 9, True), Col("Detalle", "mensaje", ancho=60),
              Col("Actualizado", "updated_at", "fecha", 16), Col("Corrida", "job", "entero", 8)]
    hojas = []
    for tipo in ("AMBULATORIO", "PRACTICAS_ESP"):
        j = db.scalar(select(Job).where(Job.tipo == tipo, Job.periodo == periodo).order_by(Job.id.desc()).limit(1))
        if not j:
            continue
        filas = [{"grupo": t.grupo, "profesional": t.profesional_nombre, "cuit": t.cuit, "estado": t.estado,
                  "intentos": t.intentos, "archivos": t.archivos, "mensaje": t.mensaje, "updated_at": t.updated_at,
                  "job": j.id} for t in j.tareas]
        estados = Counter(t.estado for t in j.tareas)
        hojas.append((ETIQUETA_TIPO[tipo], cols_t, filas,
                      f"{ETIQUETA_TIPO[tipo]} — {etiqueta(periodo)} — corrida #{j.id} ({j.estado}): "
                      + ", ".join(f"{v} {k}" for k, v in estados.items())))
    cols_a = [Col("Reporte", "nombre", ancho=40), Col("Tipo", "tipo", ancho=13), Col("Profesional", "profesional", ancho=30),
              Col("CUIT", "cuit", ancho=13), Col("Usuario Conexia", "usuario", ancho=16), Col("Lugar de atención", "lugar", ancho=28),
              Col("Domicilio", "domicilio", ancho=28), Col("Origen", "origen", ancho=8), Col("Formato", "formato", ancho=8),
              Col("Analizado", "analizado", ancho=9), Col("Filas", "filas", "entero", 8, True),
              Col("Duplicadas", "duplicadas", "entero", 10, True), Col("Control de totales", "control", ancho=16),
              Col("Error de lectura", "error", ancho=40), Col("Descargado", "creado", "fecha", 16)]
    arch = [{"nombre": a.nombre_archivo, "tipo": ETIQUETA_TIPO.get(a.tipo, a.tipo), "profesional": a.profesional_nombre,
             "cuit": a.cuit, "usuario": a.usuario_conexia, "lugar": a.lugar_atencion, "domicilio": a.domicilio,
             "origen": a.origen, "formato": a.formato, "analizado": "Sí" if a.analizado else "No", "filas": a.filas,
             "duplicadas": a.duplicadas, "control": CONTROL_ETIQUETA.get(a.control_estado, a.control_estado),
             "error": a.error_lectura, "creado": a.created_at}
            for a in db.execute(select(Archivo.nombre_archivo, Archivo.tipo, Archivo.profesional_nombre, Archivo.cuit,
                                       Archivo.usuario_conexia, Archivo.lugar_atencion, Archivo.domicilio, Archivo.origen,
                                       Archivo.formato, Archivo.analizado, Archivo.filas, Archivo.duplicadas,
                                       Archivo.control_estado, Archivo.error_lectura, Archivo.created_at)
                                .where(Archivo.periodo == periodo).order_by(Archivo.tipo, Archivo.profesional_nombre))]
    hojas.append(("Reportes descargados", cols_a, arch, f"Reportes descargados — {etiqueta(periodo)}"))
    contenido = libro(hojas)
    nombre = f"Facturacion_{periodo}_{_dt.now():%Y%m%d-%H%M}.xlsx"
    auditar(db, user.username, "facturacion.exportar_excel", None, None, {"periodo": periodo})
    db.commit()
    return Response(contenido, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})
