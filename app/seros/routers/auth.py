from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import auditar
from ..config import settings
from ..db import get_db
from ..models import AppUser
from ..periodo import etiqueta, periodo_anterior
from ..security import (BLOQUEO_MIN, COOKIE, MAX_INTENTOS, cerrar_sesion, client_ip, crear_sesion,
                        current_user, hash_password, rate_limit_login, require_admin, verify_password)

router = APIRouter(prefix="/api", tags=["auth"])


class LoginIn(BaseModel):
    usuario: str = Field(min_length=1, max_length=80)
    clave: str = Field(min_length=1, max_length=200)


@router.post("/login")
def login(data: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    raise HTTPException(410, "S.E.R.O.S. ahora se abre desde el Prefacturador, con tu usuario de siempre.")
    ip = client_ip(request)
    rate_limit_login(ip)
    u = db.scalar(select(AppUser).where(AppUser.username == data.usuario.strip()))
    if u and u.bloqueado_hasta and u.bloqueado_hasta > datetime.utcnow():
        raise HTTPException(423, "Usuario bloqueado temporalmente por intentos fallidos")
    if not u or not u.activo or not verify_password(data.clave, u.password_hash):
        if u:
            u.intentos_fallidos += 1
            if u.intentos_fallidos >= MAX_INTENTOS:
                u.bloqueado_hasta = datetime.utcnow() + timedelta(minutes=BLOQUEO_MIN)
                u.intentos_fallidos = 0
        auditar(db, data.usuario[:80], "login.fallido", ip=ip)
        db.commit()
        raise HTTPException(401, "Usuario o clave incorrectos")
    u.intentos_fallidos, u.bloqueado_hasta = 0, None
    token = crear_sesion(db, u, request)
    auditar(db, u.username, "login.ok", ip=ip)
    db.commit()
    response.set_cookie(COOKIE, token, httponly=True, secure=settings.cookie_secure, samesite="strict",
                        max_age=settings.session_hours * 3600, path="/")
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db),
           user: AppUser = Depends(current_user)):
    cerrar_sesion(db, request.cookies.get(COOKIE))
    auditar(db, user.username, "logout")
    db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: AppUser = Depends(current_user)):
    p = periodo_anterior()
    return {"usuario": user.username, "rol": user.rol, "ui_state": user.ui_state or {},
            "ui_state_at": user.ui_state_at, "periodo_default": p, "periodo_etiqueta": etiqueta(p)}


class EstadoIn(BaseModel):
    estado: dict


@router.put("/estado")
def guardar_estado(data: EstadoIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    """Guarda dónde quedó el usuario (sección, tipo, filtros, selección) para reanudar al volver."""
    if len(str(data.estado)) > 500_000:
        raise HTTPException(413, "Estado demasiado grande")
    u = db.get(AppUser, user.id)
    u.ui_state, u.ui_state_at = data.estado, datetime.utcnow()
    db.commit()
    return {"ok": True}


class ClaveIn(BaseModel):
    actual: str
    nueva: str = Field(min_length=10, max_length=200)


@router.post("/me/clave")
def cambiar_clave(data: ClaveIn, db: Session = Depends(get_db), user: AppUser = Depends(current_user)):
    raise HTTPException(410, "La contraseña se cambia en el Prefacturador.")
    u = db.get(AppUser, user.id)
    if not verify_password(data.actual, u.password_hash):
        raise HTTPException(400, "La clave actual no coincide")
    u.password_hash = hash_password(data.nueva)
    auditar(db, u.username, "clave.cambiada")
    db.commit()
    return {"ok": True}


class UsuarioAppIn(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    clave: str = Field(min_length=10, max_length=200)
    rol: str = Field(pattern="^(admin|operador)$")


@router.get("/app-usuarios")
def listar_app_usuarios(db: Session = Depends(get_db), _: AppUser = Depends(require_admin)):
    return [{"id": u.id, "username": u.username, "rol": u.rol, "activo": u.activo}
            for u in db.scalars(select(AppUser).order_by(AppUser.username))]


@router.post("/app-usuarios")
def crear_app_usuario(data: UsuarioAppIn, db: Session = Depends(get_db), admin: AppUser = Depends(require_admin)):
    raise HTTPException(410, "Los usuarios se administran en el Prefacturador.")
    if db.scalar(select(AppUser).where(AppUser.username == data.username)):
        raise HTTPException(409, "Ese usuario ya existe")
    db.add(AppUser(username=data.username, password_hash=hash_password(data.clave), rol=data.rol))
    auditar(db, admin.username, "app_usuario.alta", "app_usuario", data.username, {"rol": data.rol})
    db.commit()
    return {"ok": True}
