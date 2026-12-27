"""Seguridad: contraseñas (bcrypt), sesiones persistentes, cifrado de claves de Conexia (Fernet),
protección CSRF, rate-limit de login y cabeceras HTTP."""
from __future__ import annotations

import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import AppSession, AppUser

COOKIE = "seros_sid"
MAX_INTENTOS = 5
BLOQUEO_MIN = 15


# ── Contraseñas de la app ─────────────────────────────────────────────────────
def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(pw: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), h.encode())
    except Exception:
        return False


# ── Cifrado de claves de Conexia ──────────────────────────────────────────────
_fernet: Fernet | None = None


def fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        if not settings.encryption_key:
            raise RuntimeError("Falta SEROS_ENCRYPTION_KEY: cargá en Easypanel la misma APP_ENCRYPTION_KEY que usaba "
                               "la aplicación de S.E.R.O.S. anterior (sin ella no se pueden leer las claves guardadas)")
        _fernet = Fernet(settings.encryption_key.encode())
    return _fernet


def cifrar(texto: str | None) -> str | None:
    if not texto:
        return None
    return fernet().encrypt(texto.encode()).decode()


def descifrar(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise RuntimeError("No se pudo descifrar una clave: SEROS_ENCRYPTION_KEY no es la de la base o el dato está dañado")


def enmascarar(s: str | None) -> str:
    if not s:
        return ""
    return s[0] + "•" * max(3, len(s) - 2) + s[-1] if len(s) > 2 else "•••"


# ── Sesiones persistentes (sobreviven a reinicios del contenedor) ─────────────
def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def crear_sesion(db: Session, user: AppUser, request: Request) -> str:
    token = secrets.token_urlsafe(40)
    db.add(AppSession(
        token_hash=_h(token), user_id=user.id,
        expires_at=datetime.utcnow() + timedelta(hours=settings.session_hours),
        ip=client_ip(request), user_agent=(request.headers.get("user-agent") or "")[:300],
    ))
    db.commit()
    return token


def cerrar_sesion(db: Session, token: str | None) -> None:
    if token:
        db.query(AppSession).filter(AppSession.token_hash == _h(token)).delete()
        db.commit()


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "")[:64]


def current_user(request: Request, db: Session = Depends(get_db)) -> AppUser:
    """Se entra con la sesión del Prefacturador: mismo usuario, mismo cierre por inactividad y mismo permiso de módulo.
    El usuario de S.E.R.O.S. se busca por nombre (así conserva su historial y dónde dejó) y, si no existe, se crea."""
    from .. import seguridad as pf          # al usarlo, no al importar: los procesos del bot no cargan el Prefacturador
    from ..main import modulos_de
    ses = pf.sesion(request.cookies.get("sesion", ""))
    if not ses:
        raise HTTPException(401, "Sesión vencida")
    # CSRF: toda operación que modifica exige cabecera propia (no la puede enviar un form de otro sitio)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-requested-with") != "seros":
        raise HTTPException(403, "Solicitud rechazada")
    if ses["debe_cambiar"]:
        raise HTTPException(403, "Tenés que cambiar tu contraseña en el Prefacturador antes de continuar.")
    if "prefact" not in modulos_de(ses["rol"], ses.get("modulos")):
        raise HTTPException(403, "Tu usuario no tiene habilitado el módulo Pre-facturación.")
    rol = "admin" if ses["rol"] == "admin" else "operador"
    u = db.query(AppUser).filter(AppUser.username == ses["usuario"]).first()
    if not u:
        u = AppUser(username=ses["usuario"], password_hash="!" + secrets.token_hex(24), rol=rol)   # sin clave propia
        db.add(u)
        db.commit()
    elif u.rol != rol or not u.activo:
        u.rol, u.activo = rol, True
        db.commit()
    return u


def require_admin(user: AppUser = Depends(current_user)) -> AppUser:
    if user.rol != "admin":
        raise HTTPException(403, "Solo administradores")
    return user


# ── Rate limit simple por IP para /login ──────────────────────────────────────
_hits: dict[str, deque] = defaultdict(deque)


def rate_limit_login(ip: str, limite: int = 20, ventana_s: int = 300) -> None:
    now = time.time()
    q = _hits[ip]
    while q and now - q[0] > ventana_s:
        q.popleft()
    if len(q) >= limite:
        raise HTTPException(429, "Demasiados intentos. Esperá unos minutos.")
    q.append(now)


# ── Cabeceras de seguridad ────────────────────────────────────────────────────
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if settings.cookie_secure:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if "/api/" in request.url.path:
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp
