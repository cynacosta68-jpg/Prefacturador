from __future__ import annotations

import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..audit import auditar
from ..config import settings
from ..db import get_db
from ..models import AppUser, Credencial, Profesional
from ..security import cifrar, client_ip, current_user, descifrar, require_admin
from ..services.importador import importar_base

router = APIRouter(prefix="/api", tags=["usuarios"])


def _acceso(c: Credencial) -> dict:
    return {"id": c.id, "usuario_conexia": c.usuario_conexia, "estado": c.estado,
            "tiene_clave": bool(c.clave_cifrada), "ultimo_login_ok": c.ultimo_login_ok,
            "ultimo_error": c.ultimo_error, "updated_at": c.updated_at}


def _prof(p: Profesional, con_accesos: bool = False) -> dict:
    d = {"id": p.id, "nombre": p.nombre, "cuit": p.cuit, "matricula": p.matricula, "cuenta": p.cuenta,
         "categoria": (p.categoria or "").strip(), "especialidad": (p.especialidad or "").strip(),
         "activo": p.activo, "accesos": len(p.credenciales),
         "accesos_ok": sum(1 for c in p.credenciales if c.estado == "ok"),
         "accesos_invalidos": sum(1 for c in p.credenciales if c.estado == "invalida"),
         "usuarios_conexia": [c.usuario_conexia for c in p.credenciales]}
    if con_accesos:
        d["detalle_accesos"] = [_acceso(c) for c in p.credenciales]
    return d


@router.get("/profesionales")
def listar(q: str = "", db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    stmt = select(Profesional).options(selectinload(Profesional.credenciales)).order_by(Profesional.nombre)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Profesional.nombre.ilike(like), Profesional.cuit.ilike(like),
                              Profesional.cuenta.ilike(like),
                              Profesional.credenciales.any(Credencial.usuario_conexia.ilike(like))))
    return [_prof(p) for p in db.scalars(stmt)]


class CuentaIn(BaseModel):
    cuit: str
    cuenta: str = Field(default="", max_length=30)


@router.patch("/profesionales/cuenta")
def cambiar_cuenta(data: CuentaIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    """Cambia la cuenta (matrícula EVWEB) de un profesional desde cualquier pantalla. Vale para todas sus prácticas
    (el template la toma del profesional al prepararse)."""
    cuit = re.sub(r"\D", "", data.cuit or "")
    p = db.scalar(select(Profesional).where(Profesional.cuit == cuit))
    if not p:
        raise HTTPException(404, "No hay un profesional con ese CUIT en Usuarios")
    antes = p.cuenta
    p.cuenta = (data.cuenta or "").strip().upper() or None
    auditar(db, user.username, "profesional.cuenta", "profesional", p.id,
            {"cuit": cuit, "antes": antes, "despues": p.cuenta})
    db.commit()
    return {"cuit": cuit, "cuenta": p.cuenta, "profesional": p.nombre}


@router.get("/profesionales/opciones")
def opciones_profesionales(periodo: str | None = None, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    """Lista liviana para los selectores de profesional (los que tienen algo cargado en el período, primero)."""
    from ..models import Practica
    con_datos = set()
    if periodo:
        con_datos = set(db.scalars(select(Practica.cuit).where(Practica.periodo == periodo).distinct()))
    return [{"cuit": c, "nombre": n, "con_datos": c in con_datos}
            for c, n in db.execute(select(Profesional.cuit, Profesional.nombre).order_by(Profesional.nombre))]


@router.get("/profesionales/{pid}")
def detalle(pid: int, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    p = db.get(Profesional, pid)
    if not p:
        raise HTTPException(404, "Profesional inexistente")
    return _prof(p, True)


class ProfIn(BaseModel):
    nombre: str = Field(min_length=2, max_length=200)
    cuit: str
    matricula: str | None = None
    cuenta: str | None = None
    categoria: str | None = None
    especialidad: str | None = None
    activo: bool = True


def _cuit(s: str) -> str:
    c = re.sub(r"\D", "", s or "")
    if len(c) != 11:
        raise HTTPException(422, "El CUIT debe tener 11 dígitos")
    return c


@router.post("/profesionales")
def crear(data: ProfIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    cuit = _cuit(data.cuit)
    if db.scalar(select(Profesional).where(Profesional.cuit == cuit)):
        raise HTTPException(409, "Ya existe un profesional con ese CUIT")
    p = Profesional(**(data.model_dump() | {"cuit": cuit, "cuenta": (data.cuenta or "").upper() or None}))
    db.add(p)
    db.flush()
    auditar(db, user.username, "profesional.alta", "profesional", p.id, {"cuit": cuit, "nombre": p.nombre})
    db.commit()
    return _prof(p, True)


@router.put("/profesionales/{pid}")
def editar(pid: int, data: ProfIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    p = db.get(Profesional, pid)
    if not p:
        raise HTTPException(404, "Profesional inexistente")
    antes = _prof(p)
    cuit = _cuit(data.cuit)
    if cuit != p.cuit and db.scalar(select(Profesional).where(Profesional.cuit == cuit)):
        raise HTTPException(409, "Ya existe un profesional con ese CUIT")
    for k, v in data.model_dump().items():
        setattr(p, k, v)
    p.cuit, p.cuenta = cuit, (data.cuenta or "").upper() or None
    auditar(db, user.username, "profesional.edicion", "profesional", p.id,
            {"antes": {k: antes[k] for k in ("nombre", "cuit", "cuenta", "matricula")},
             "despues": {"nombre": p.nombre, "cuit": p.cuit, "cuenta": p.cuenta, "matricula": p.matricula}})
    db.commit()
    return _prof(p, True)


@router.delete("/profesionales/{pid}")
def eliminar(pid: int, db: Session = Depends(get_db), user: AppUser = Depends(require_admin)):
    p = db.get(Profesional, pid)
    if not p:
        raise HTTPException(404, "Profesional inexistente")
    auditar(db, user.username, "profesional.baja", "profesional", p.id, {"cuit": p.cuit, "nombre": p.nombre})
    db.delete(p)
    db.commit()
    return {"ok": True}


class AccesoIn(BaseModel):
    usuario_conexia: str = Field(min_length=1, max_length=120)
    clave: str | None = Field(default=None, max_length=200)  # vacío = no cambiar
    estado: str | None = Field(default=None, pattern="^(ok|inactiva|invalida|sin_datos)$")


@router.post("/profesionales/{pid}/accesos")
def crear_acceso(pid: int, data: AccesoIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    p = db.get(Profesional, pid)
    if not p:
        raise HTTPException(404, "Profesional inexistente")
    if any(c.usuario_conexia == data.usuario_conexia for c in p.credenciales):
        raise HTTPException(409, "Ese acceso ya existe para el profesional")
    c = Credencial(profesional=p, usuario_conexia=data.usuario_conexia.strip(), clave_cifrada=cifrar(data.clave),
                   estado="ok" if data.clave else "sin_datos")
    db.add(c)
    db.flush()
    auditar(db, user.username, "acceso.alta", "acceso", c.id, {"cuit": p.cuit, "usuario": c.usuario_conexia})
    db.commit()
    return _acceso(c)


@router.put("/accesos/{cid}")
def editar_acceso(cid: int, data: AccesoIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    c = db.get(Credencial, cid)
    if not c:
        raise HTTPException(404, "Acceso inexistente")
    cambios = {"usuario": [c.usuario_conexia, data.usuario_conexia]}
    c.usuario_conexia = data.usuario_conexia.strip()
    if data.clave:
        c.clave_cifrada = cifrar(data.clave)
        c.estado = "ok"
        cambios["clave"] = "actualizada"
    if data.estado:
        c.estado = data.estado
    auditar(db, user.username, "acceso.edicion", "acceso", c.id, cambios)
    db.commit()
    return _acceso(c)


@router.delete("/accesos/{cid}")
def eliminar_acceso(cid: int, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    c = db.get(Credencial, cid)
    if not c:
        raise HTTPException(404, "Acceso inexistente")
    auditar(db, user.username, "acceso.baja", "acceso", c.id, {"usuario": c.usuario_conexia})
    db.delete(c)
    db.commit()
    return {"ok": True}


@router.get("/accesos/{cid}/clave")
def ver_clave(cid: int, request: Request, db: Session = Depends(get_db), user: AppUser = Depends(require_admin)):
    """Revela la clave de Conexia. Solo administradores y queda auditado."""
    c = db.get(Credencial, cid)
    if not c:
        raise HTTPException(404, "Acceso inexistente")
    auditar(db, user.username, "acceso.clave_revelada", "acceso", c.id, {"usuario": c.usuario_conexia},
            ip=client_ip(request))
    db.commit()
    return {"clave": descifrar(c.clave_cifrada) or ""}


@router.post("/usuarios/importar")
async def importar(file: UploadFile = File(...), reemplazar: bool = Form(False),
                   db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(400, "Subí la base en formato .xlsx")
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, "Archivo demasiado grande")
    if data[:2] != b"PK":
        raise HTTPException(400, "El archivo no es un Excel válido")
    try:
        return importar_base(db, data, user.username, reemplazar)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/usuarios/resumen")
def resumen(db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    return {
        "profesionales": db.scalar(select(func.count(Profesional.id))) or 0,
        "accesos": db.scalar(select(func.count(Credencial.id))) or 0,
        "accesos_ok": db.scalar(select(func.count(Credencial.id)).where(Credencial.estado == "ok")) or 0,
        "accesos_invalidos": db.scalar(select(func.count(Credencial.id)).where(Credencial.estado == "invalida")) or 0,
        "credenciales_distintas": db.scalar(select(func.count(func.distinct(Credencial.usuario_conexia)))) or 0,
    }
