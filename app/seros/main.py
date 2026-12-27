"""S.E.R.O.S. · Facturación EVWEB, integrada al Prefacturador: se monta en /seros y usa su sesión.
La lógica (bot de Conexia, lectura de reportes, controles, template) es la de la aplicación original."""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .config import settings
from .db import Base, engine
from .routers import auth, facturacion, historial, practicas, templates, usuarios
from .security import fernet, security_headers

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s %(message)s")
log = logging.getLogger("seros")
STATIC = Path(__file__).resolve().parent / "static"


MIGRACIONES = [  # columnas agregadas después de la primera versión (idempotentes)
    ("archivos", "resumen_reporte", "JSON"), ("archivos", "control_estado", "VARCHAR(12)"),
    ("archivos", "control_detalle", "JSON"), ("archivos", "control_at", "TIMESTAMP"),
    ("archivos", "vinculadas", "JSON"), ("practicas", "tipo_importe", "VARCHAR(4)"),
    ("archivos", "control_fallas", "INTEGER DEFAULT 0"), ("archivos", "error_lectura", "TEXT"),
    ("practicas", "total_fact", "NUMERIC(14, 2)"), ("archivos", "criterio_honorario", "VARCHAR(10)"),
    ("archivos", "ocr_cache", "JSON"), ("archivos", "leido_ocr", "BOOLEAN"),
    ("practicas", "cuenta", "VARCHAR(20)"),
]
INDICES = [
    "CREATE INDEX IF NOT EXISTS ix_practica_listado ON practicas (estado, periodo, tipo, profesional_nombre)",
    "CREATE INDEX IF NOT EXISTS ix_archivos_control_estado ON archivos (control_estado)",
    # prácticas cargadas antes de existir total_fact: su total era el Total Fact. del reporte
    "UPDATE practicas SET total_fact = total WHERE total_fact IS NULL",
]


def _migrar() -> None:
    pg = engine.dialect.name == "postgresql"
    for tabla, col, tipo in MIGRACIONES:
        sql = (f"ALTER TABLE {tabla} ADD COLUMN IF NOT EXISTS {col} {tipo}" if pg
               else f"ALTER TABLE {tabla} ADD COLUMN {col} {tipo}")
        try:
            with engine.begin() as c:
                c.execute(text(sql))
        except Exception:
            pass  # ya existe (SQLite no soporta IF NOT EXISTS)
    for sql in INDICES:
        try:
            with engine.begin() as c:
                c.execute(text(sql))
        except Exception:
            pass


def _inicializar() -> None:
    fernet()  # falla temprano si falta APP_ENCRYPTION_KEY
    Base.metadata.create_all(engine)
    _migrar()
    # Los usuarios son los del Prefacturador: cada uno se da de alta acá la primera vez que entra (security.current_user)


def iniciar() -> None:
    """Lo llama el Prefacturador al arrancar (una aplicación montada no recibe el aviso de inicio)."""
    _inicializar()
    # una sola vez por versión: claves anti-duplicados con el código original (en segundo plano)
    import threading as _th

    from .services.analisis import migrar_claves_una_vez
    _th.Thread(target=migrar_claves_una_vez, daemon=True, name="migra-claves").start()
    if settings.worker_enabled:
        from .bot.worker import iniciar_worker
        iniciar_worker()
        log.info("Worker del bot de S.E.R.O.S. iniciado")


def detener() -> None:
    if settings.worker_enabled:
        from .bot.worker import detener_worker
        detener_worker()


app = FastAPI(title="S.E.R.O.S. · Facturación EVWEB", docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(security_headers)
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402

app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)   # listados 5-10 veces más livianos

for r in (auth.router, usuarios.router, facturacion.router, practicas.router, templates.router, historial.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    try:
        with engine.connect() as c:
            c.execute(text("select 1"))
        return {"ok": True}
    except Exception:
        return JSONResponse({"ok": False}, status_code=503)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _version_estaticos() -> str:
    import hashlib
    h = hashlib.sha256()
    for f in ("js/app.js", "css/app.css"):
        h.update((STATIC / f).read_bytes())
    return h.hexdigest()[:12]


VERSION_UI = _version_estaticos()


@app.middleware("http")
async def sin_cache_vieja(request, call_next):
    resp = await call_next(request)
    if "/static/" in request.url.path:
        resp.headers["Cache-Control"] = "no-cache"   # el navegador revalida: nunca queda una interfaz vieja
    return resp


@app.get("/")
def index():
    from fastapi.responses import HTMLResponse
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    html = html.replace("/seros/static/js/app.js", f"/seros/static/js/app.js?v={VERSION_UI}")
    html = html.replace("/seros/static/css/app.css", f"/seros/static/css/app.css?v={VERSION_UI}")
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@app.get("/api/version")
def version():
    return {"ui": VERSION_UI}
