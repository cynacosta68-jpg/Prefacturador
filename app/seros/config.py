"""Configuración de S.E.R.O.S. dentro del Prefacturador. Todo sale de variables de entorno (Easypanel → Environment).

SEROS_DATABASE_URL    base donde vive S.E.R.O.S. Para conservar lo ya cargado, la «Internal connection URL» del Postgres
                      que usaba la aplicación anterior. Sin definir: SQLite en DATA_DIR/seros/seros.db (base nueva, vacía).
SEROS_ENCRYPTION_KEY  la misma APP_ENCRYPTION_KEY de la aplicación anterior (sin ella no se leen las claves guardadas).
                      Sin definir y con base local: se genera una y queda en DATA_DIR/seros/seros.key.
SEROS_WORKER_ENABLED  false para no arrancar el bot de descargas (por defecto arranca).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "si", "sí", "on")


def _db_url(raw: str) -> str:
    # tolera comillas, espacios y "DATABASE_URL=" pegado dentro del valor
    raw = (raw or "").strip().strip('"').strip("'").strip()
    if raw.upper().startswith("DATABASE_URL="):
        raw = raw.split("=", 1)[1].strip().strip('"').strip("'")
    # Easypanel entrega postgres://... ; SQLAlchemy 2 + psycopg 3 necesita postgresql+psycopg://
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    if raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    if not re.match(r"^(postgresql\+psycopg://[^:/@\s]+:[^@\s]*@[^:/\s]+(:\d+)?/\w+|sqlite:///.+)", raw):
        muestra = re.sub(r"(://[^:/@]*:)[^@]*@", r"\1****@", raw)[:80] or "(vacía)"
        raise RuntimeError(
            "SEROS_DATABASE_URL inválida. Debe ser la 'Internal connection URL' del servicio Postgres de Easypanel, "
            f"con la forma postgres://usuario:clave@host:5432/base (sin comillas). Valor recibido: {muestra}. "
            "Si la clave tiene @ / : # ? o espacios, cambiala por una alfanumérica.")
    return raw


def carpeta_datos() -> str:
    d = os.path.join(os.getenv("DATA_DIR", "/data"), "seros")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _base() -> str:
    raw = (os.getenv("SEROS_DATABASE_URL") or "").strip()
    return _db_url(raw) if raw else "sqlite:///" + os.path.join(carpeta_datos(), "seros.db")


def _clave() -> str:
    k = (os.getenv("SEROS_ENCRYPTION_KEY") or os.getenv("APP_ENCRYPTION_KEY") or "").strip()
    if k or (os.getenv("SEROS_DATABASE_URL") or "").strip():
        return k        # con la base de la aplicación anterior la clave tiene que ser la de esa aplicación: no se inventa
    ruta = os.path.join(carpeta_datos(), "seros.key")
    if not os.path.exists(ruta):
        from cryptography.fernet import Fernet
        fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(Fernet.generate_key().decode())
    with open(ruta, encoding="ascii") as f:
        return f.read().strip()


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=_base)
    # Clave Fernet (base64 urlsafe, 32 bytes) para cifrar las claves de Conexia en la base.
    encryption_key: str = field(default_factory=_clave)
    admin_user: str = field(default_factory=lambda: os.getenv("ADMIN_USER", "admin"))
    admin_password: str = field(default_factory=lambda: os.getenv("ADMIN_PASSWORD", ""))
    session_hours: int = field(default_factory=lambda: int(os.getenv("SESSION_HOURS", "12")))
    cookie_secure: bool = field(default_factory=lambda: _bool(os.getenv("COOKIE_SECURE"), True))
    worker_enabled: bool = field(default_factory=lambda: _bool(os.getenv("SEROS_WORKER_ENABLED"), True))
    headless: bool = field(default_factory=lambda: _bool(os.getenv("HEADLESS"), True))
    conexia_url: str = field(default_factory=lambda: os.getenv(
        "CONEXIA_URL", "https://seros.conexia.com.ar:8443/WebPrestador/"))
    max_upload_mb: int = field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_MB", "25")))
    timezone: str = field(default_factory=lambda: os.getenv("TZ", "America/Argentina/Buenos_Aires"))


settings = Settings()
