"""API + interfaz. Un solo servicio (una sola réplica: el bot corre en un hilo)."""
import hashlib
import html as _html
import io
import logging
import json
import asyncio
import os
import re
import threading
import time
import traceback
import uuid
from datetime import datetime, date
from urllib.parse import quote

import pandas as pd
from fastapi.middleware.gzip import GZipMiddleware
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import arca, archivo, atencion, db, evweb_facturas, factprof, financiadores, logic, seguridad, seros_bot, smg
from . import ayuda, comprobante_pdf, factprof_nc, recepcion, tareas
from .seguridad import auditar
from .evweb_bot import ejecutar_extractor, generar_rangos_9_dias

COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "true").lower() in ("1", "true", "si", "yes")
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "40"))
HEADLESS = os.environ.get("HEADLESS", "true").lower() in ("1", "true", "si", "yes")
LINKS = {
    "SWISS": os.environ.get("LINK_SWISS", ""),
    "GALENO": os.environ.get("LINK_GALENO", "https://webapp.galeno.com.ar/prestadores-liq-web/#/login"),
    "AVALIAN": os.environ.get("LINK_AVALIAN", "https://online.avalian.com/prestador/ingreso"),
    "SANCOR": os.environ.get("LINK_SANCOR", "https://autogestionprestadores.sancorsalud.com.ar/#/login"),
}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STATIC = os.path.join(os.path.dirname(__file__), "static")

app = FastAPI(title="Facturación Obras Sociales", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=2000)      # las tablas viajan comprimidas
JOBS = {}
_bot_lock = threading.Lock()
_intentos = {}


@app.on_event("startup")
def _inicio():
    db.conn()
    seguridad.sembrar_admin()
    logic.completar_fechas_evweb()
    logic.completar_valores_lineas()
    logic.completar_clasificacion()
    seguridad.iniciar_backups()
    atencion.iniciar()
    factprof.preparar()
    factprof_nc.preparar()
    tareas.iniciar()
    ayuda.preparar()
    recepcion.preparar()
    threading.Thread(target=_fp_auto_bucle, daemon=True).start()
    _seros_iniciar()


# ───────────────────────── S.E.R.O.S. (pre-facturación desde Conexia) ─────────────────────────
# Es la aplicación «SEROS · Facturación EVWEB» completa, montada en /seros. Conserva su lógica y su base; entra con la
# sesión del Prefacturador. Si no puede arrancar (falta una variable, la base no responde), el resto sigue funcionando
# y /seros explica qué falta.
SEROS_ERROR = ""
try:
    from .seros import main as seros_app
except Exception as e:                                   # noqa: BLE001
    seros_app, SEROS_ERROR = None, f"{type(e).__name__}: {e}"
    logging.getLogger("seros").exception("S.E.R.O.S. no se pudo cargar")


def _seros_iniciar():
    global SEROS_ERROR
    if seros_app is None:
        return
    try:
        seros_app.iniciar()
    except Exception as e:                               # noqa: BLE001
        SEROS_ERROR = f"{type(e).__name__}: {e}"
        logging.getLogger("seros").exception("S.E.R.O.S. no pudo arrancar")


@app.on_event("shutdown")
def _seros_detener():
    if seros_app is not None and not SEROS_ERROR:
        seros_app.detener()


@app.middleware("http")
async def _seros_disponible(request: Request, call_next):
    if SEROS_ERROR and request.url.path.startswith("/seros"):
        msg = "S.E.R.O.S. no está disponible: " + SEROS_ERROR
        if "/api/" in request.url.path:
            return JSONResponse({"detail": msg}, status_code=503)
        return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>S.E.R.O.S.</title><p>{_html.escape(msg)}</p><p><a href=\"/\">Volver al Prefacturador</a></p>", status_code=503)
    return await call_next(request)


@app.exception_handler(ValueError)
async def _valor(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(PermissionError)
async def _no_puede(_, exc):
    return JSONResponse({"detail": str(exc) or "No tenés permiso."}, status_code=403)


@app.exception_handler(LookupError)
async def _no_esta(_, exc):
    return JSONResponse({"detail": str(exc) or "No existe."}, status_code=404)


@app.middleware("http")
async def _cabeceras(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; object-src 'none'; base-uri 'none'; "
                                               "form-action 'self'; frame-ancestors 'none'")
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    if COOKIE_SECURE:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/static/") and request.url.path.endswith((".js", ".css", ".html")):
        resp.headers["Cache-Control"] = "no-cache"      # el navegador siempre verifica si cambió
    return resp


# ───────────────────────── sesión ─────────────────────────

def _ip(request: Request):
    return request.client.host if request.client else ""


def usuario_actual(request: Request):
    ses = seguridad.sesion(request.cookies.get("sesion", ""))
    if not ses:
        raise HTTPException(401, "Sesión vencida. Volvé a ingresar.")
    # CSRF: las operaciones que modifican exigen la cabecera que solo pone la interfaz
    if request.method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "app":
        raise HTTPException(403, "Solicitud no permitida.")
    libres = ("/api/me", "/api/mi-clave", "/api/logout")
    if ses["debe_cambiar"] and request.url.path not in libres:
        raise HTTPException(403, "Tenés que cambiar tu contraseña antes de continuar.")
    # Cada usuario entra solo a los módulos que tiene habilitados (los de su rol, o los que le tildó el administrador)
    mods = modulos_de(ses["rol"], ses.get("modulos"))
    if request.url.path not in libres:
        ruta = request.url.path
        mod = next((m for m, pre in (("atencion", "/api/atencion/"), ("tareas", "/api/tareas/"), ("factprof", "/api/factprof/")) if ruta.startswith(pre)), "prefact")
        if mod not in mods and not ruta.startswith("/api/ayuda/"):       # la Ayuda es de todos; adentro se ve solo lo de sus módulos
            raise HTTPException(403, f"Tu usuario no tiene habilitado el módulo {MODULOS[mod]}.")
    return {"usuario": ses["usuario"], "nombre": ses["nombre"], "rol": ses["rol"], "ip": _ip(request),
            "debe_cambiar": bool(ses["debe_cambiar"]), "modulos": mods}


MODULOS = {"prefact": "Pre-facturación", "atencion": "Atención al socio", "factprof": "Facturación a profesionales", "tareas": "Seguimiento de tareas"}
# El operador de Atención al socio no entra a la facturación ni a los portales, se tilde lo que se tilde
MODULOS_ROL = {"admin": tuple(MODULOS), "supervisor": tuple(MODULOS), "operador": tuple(MODULOS), "atencion": ("atencion", "tareas")}


def modulos_de(rol, guardado):
    """Módulos que ve un usuario: los de su rol, recortados a los que le tildó el administrador. El administrador ve todos."""
    del_rol = MODULOS_ROL.get(rol, ())
    if rol == "admin" or guardado is None:
        return list(del_rol)
    elegidos = {m for m in str(guardado).split(",") if m}
    return [m for m in del_rol if m in elegidos]


def _modulos_txt(rol, pedido):
    """Lo que se guarda: None si quedan todos los del rol; si no, la lista elegida (dentro de lo que el rol permite)."""
    if rol == "admin" or pedido is None:
        return None
    if not isinstance(pedido, list):
        raise ValueError("Los módulos no son válidos.")
    elegidos = [m for m in MODULOS_ROL[rol] if m in pedido]
    if not elegidos:
        raise ValueError("Tildá al menos un módulo: si no debe entrar a ninguno, dejá el usuario inactivo.")
    return None if len(elegidos) == len(MODULOS_ROL[rol]) else ",".join(elegidos)


def solo_admin(u=Depends(usuario_actual)):
    if u["rol"] != "admin":
        raise HTTPException(403, "Solo un administrador puede hacer esto.")
    return u


def gestor_atencion(u=Depends(usuario_actual)):
    """Atención al socio: carga y modifica el operador de Atención al socio (y el administrador). El resto solo consulta."""
    if u["rol"] not in ("admin", "supervisor", "atencion"):
        raise HTTPException(403, "Solo el operador de Atención al socio puede cargar o modificar. Tu usuario es de consulta.")
    return u


Auth = Depends(usuario_actual)
Admin = Depends(solo_admin)
Gestor = Depends(gestor_atencion)
ROLES = ("admin", "supervisor", "operador", "atencion")   # supervisor: mando medio, gestiona los módulos y asigna tareas, sin Administración


def A(u, accion, os_key=None, entidad=None, entidad_id=None, **detalle):
    auditar(u["usuario"], u["ip"], accion, os_key, entidad, entidad_id, detalle or None)


@app.post("/api/login")
async def login(request: Request):
    datos = await request.json()
    ip, ahora = _ip(request), time.time()
    _intentos[ip] = [t for t in _intentos.get(ip, []) if ahora - t < 900]
    if len(_intentos[ip]) >= 10:
        raise HTTPException(429, "Demasiados intentos desde esta conexión. Esperá 15 minutos.")
    try:
        token, _ = seguridad.ingresar(str(datos.get("usuario", "")), str(datos.get("clave", "")), ip)
    except PermissionError as e:
        _intentos[ip].append(ahora)
        raise HTTPException(401, str(e))
    resp = JSONResponse({"ok": True})
    resp.set_cookie("sesion", token, httponly=True, secure=COOKIE_SECURE, samesite="strict",
                    max_age=int(seguridad.SESSION_HOURS * 3600), path="/")
    return resp


@app.post("/api/logout")
def logout(request: Request):
    tok = request.cookies.get("sesion", "")
    ses = seguridad.sesion(tok)
    if ses:
        auditar(ses["usuario"], _ip(request), "logout")
    seguridad.cerrar(token=tok)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("sesion", path="/")
    return resp


# Se cambia en cada entrega: se ve abajo a la derecha en la aplicación, para comprobar qué versión quedó instalada.
VERSION = "28/12/2026 · 69"


@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION}


@app.get("/api/me")
def me(u=Auth):
    base = {"usuario": u["usuario"], "nombre": u["nombre"], "rol": u["rol"], "debe_cambiar": u["debe_cambiar"], "modulos": u["modulos"],
            "inactividad_min": seguridad.IDLE_MINUTES, "atencion_gestiona": u["rol"] in ("admin", "supervisor", "atencion")}
    if "prefact" not in u["modulos"]:
        return {**base, "obras": {}, "links": {}, "resumen": {}}
    return {**base, "obras": logic.OBRAS, "links": LINKS, "resumen": {k: _resumen(k) for k in logic.OBRAS}}


@app.post("/api/mi-clave")
async def mi_clave(request: Request, u=Auth):
    d = await request.json()
    fila = db.q1("SELECT * FROM usuarios WHERE usuario=?", (u["usuario"],))
    if not seguridad.verificar_clave(str(d.get("actual", "")), fila["clave"]):
        A(u, "clave.cambio_fallido")
        raise ValueError("La contraseña actual no es correcta.")
    seguridad.validar_clave_nueva(str(d.get("nueva", "")), u["usuario"])
    with db.tx() as c:
        c.execute("UPDATE usuarios SET clave=?, debe_cambiar=0 WHERE id=?", (seguridad.hash_clave(d["nueva"]), fila["id"]))
    A(u, "clave.cambio")
    return {"ok": True}


# ───────────────────────── usuarios (solo administrador) ─────────────────────────

@app.get("/api/usuarios")
def usuarios(u=Admin):
    filas = db.q("SELECT id,usuario,nombre,rol,mail,activo,creado,ultimo_ingreso,debe_cambiar,modulos FROM usuarios ORDER BY usuario")
    for f in filas:
        f["modulos"] = modulos_de(f["rol"], f["modulos"])
    return {"filas": filas, "modulos": MODULOS, "modulos_rol": MODULOS_ROL}


@app.post("/api/usuarios")
async def usuario_alta(request: Request, u=Admin):
    d = await request.json()
    usuario = str(d.get("usuario", "")).strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,40}", usuario):
        raise ValueError("El usuario debe tener 3 a 40 caracteres: letras, números, punto o guion.")
    rol = d.get("rol") if d.get("rol") in ROLES else "operador"
    mail = str(d.get("mail", "") or "").strip()[:200]
    if mail and not atencion.mail_valido(mail):
        raise ValueError("El mail no es válido.")
    seguridad.validar_clave_nueva(str(d.get("clave", "")), usuario)
    if db.q1("SELECT 1 x FROM usuarios WHERE usuario=?", (usuario,)):
        raise ValueError("Ya existe un usuario con ese nombre.")
    with db.tx() as c:
        c.execute("INSERT INTO usuarios(usuario,nombre,rol,clave,debe_cambiar,creado,mail,modulos) VALUES (?,?,?,?,1,?,?,?)",
                  (usuario, str(d.get("nombre", "")).strip()[:80], rol, seguridad.hash_clave(d["clave"]), seguridad.ahora_txt(), mail, _modulos_txt(rol, d.get("modulos"))))
    A(u, "usuario.alta", entidad="usuario", entidad_id=usuario, rol=rol)
    return {"ok": True}


@app.put("/api/usuarios/{uid}")
async def usuario_editar(uid: int, request: Request, u=Admin):
    d = await request.json()
    fila = db.q1("SELECT * FROM usuarios WHERE id=?", (uid,))
    if not fila:
        raise HTTPException(404, "Usuario inexistente.")
    rol = d.get("rol", fila["rol"]) if d.get("rol") in ROLES else fila["rol"]
    mail = str(d.get("mail", fila.get("mail") or "") or "").strip()[:200]
    if mail and not atencion.mail_valido(mail):
        raise ValueError("El mail no es válido.")
    activo = 1 if d.get("activo", bool(fila["activo"])) else 0
    if fila["usuario"] == u["usuario"] and (not activo or rol != "admin"):
        raise ValueError("No podés quitarte a vos mismo el acceso de administrador.")
    cambios = {}
    mods = _modulos_txt(rol, d["modulos"]) if "modulos" in d else (fila.get("modulos") if rol == fila["rol"] else None)
    with db.tx() as c:
        if mods != fila.get("modulos"):
            c.execute("UPDATE usuarios SET modulos=? WHERE id=?", (mods, uid))
            cambios["modulos"] = modulos_de(rol, mods)
        if rol != fila["rol"] or activo != fila["activo"] or d.get("nombre", fila["nombre"]) != fila["nombre"] or mail != (fila.get("mail") or ""):
            c.execute("UPDATE usuarios SET rol=?, activo=?, nombre=?, mail=? WHERE id=?",
                      (rol, activo, str(d.get("nombre", fila["nombre"]) or "")[:80], mail, uid))
            cambios.update(rol=rol, activo=bool(activo))
        if d.get("clave"):
            seguridad.validar_clave_nueva(str(d["clave"]), fila["usuario"])
            c.execute("UPDATE usuarios SET clave=?, debe_cambiar=1, fallos=0, bloqueado_hasta=0 WHERE id=?",
                      (seguridad.hash_clave(d["clave"]), uid))
            cambios["clave"] = "restablecida"
    if not activo or d.get("clave") or rol != fila["rol"]:
        seguridad.cerrar(usuario=fila["usuario"])   # cierra sus sesiones abiertas; el rol nuevo rige desde el próximo ingreso
    A(u, "usuario.modificacion", entidad="usuario", entidad_id=fila["usuario"], **cambios)
    return {"ok": True}


@app.delete("/api/usuarios/{uid}")
def usuario_eliminar(uid: int, u=Admin):
    fila = db.q1("SELECT * FROM usuarios WHERE id=?", (uid,))
    if not fila:
        raise HTTPException(404, "Usuario inexistente.")
    if fila["usuario"] == u["usuario"]:
        raise ValueError("No podés eliminar tu propio usuario.")
    abiertas = db.scalar("SELECT COUNT(*) FROM ta_tareas WHERE asignado=? AND estado IN ('Nueva','En curso')", (fila["usuario"],))
    if abiertas:
        raise ValueError(f"Tiene {abiertas} tarea{'s' if abiertas != 1 else ''} en curso en Seguimiento de tareas: reasignalas o anulalas antes de eliminarlo.")
    with db.tx() as c:
        c.execute("DELETE FROM sesiones WHERE usuario=?", (fila["usuario"],))
        c.execute("DELETE FROM ta_miembros WHERE usuario=?", (fila["usuario"],))
        c.execute("DELETE FROM usuarios WHERE id=?", (uid,))
    A(u, "usuario.baja", entidad="usuario", entidad_id=fila["usuario"], nombre=fila["nombre"], rol=fila["rol"])
    return {"ok": True}


# ───────────────────────── auditoría y copias (solo administrador) ─────────────────────────

def _auditoria(q="", usuario="", accion="", desde="", hasta=""):
    sql, par = "SELECT * FROM auditoria WHERE 1=1", []
    for campo, val, op in (("usuario", usuario, "="), ("fecha", desde, ">="), ("fecha", hasta and hasta + " 23:59:59", "<=")):
        if val:
            sql += f" AND {campo} {op} ?"
            par.append(val)
    if accion:
        sql += " AND accion LIKE ?"
        par.append(accion + "%")
    filas = db.q(sql + " ORDER BY id DESC", par)
    if q:
        b = logic.norm(q)
        filas = [f for f in filas if b in logic.norm(" ".join(str(v or "") for v in f.values()))]
    return filas


@app.get("/api/auditoria")
def auditoria(q: str = "", usuario: str = "", accion: str = "", desde: str = "", hasta: str = "",
              limite: int = 500, inicio: int = 0, u=Admin):
    filas = _auditoria(q, usuario, accion, desde, hasta)
    return {"total": len(filas), "filas": filas[inicio:inicio + limite],
            "usuarios": [r["usuario"] for r in db.q("SELECT DISTINCT usuario FROM auditoria ORDER BY 1")],
            "acciones": sorted({r["accion"].split(".")[0] for r in db.q("SELECT DISTINCT accion FROM auditoria")})}


DESHACIBLES = ("lineas.procesar", "lineas.modificar_masivo", "linea.modificar", "padron.alta", "padron.baja")


def _deshacer_modificacion(reg, u):
    """Vuelve cada dato modificado a su valor anterior. Solo toca los datos que siguen como los dejó esa
    modificación: si después alguien los cambió otra vez, se respetan."""
    try:
        det = json.loads(reg["detalle"] or "{}")
    except ValueError:
        det = {}
    if reg["accion"] == "linea.modificar":
        items = [{"id": reg["entidad_id"], "cambios": det.get("cambios") or {}}]
    else:
        items = [x for x in det.get("lineas") or [] if x.get("cambios")]   # registros viejos traían cada línea repetida sin cambios
    if not items:
        raise HTTPException(400, "El registro no tiene el detalle de las líneas modificadas.")
    restauradas, omitidas = [], 0
    with db.tx() as c:
        columnas = {r[1] for r in c.execute("PRAGMA table_info(lineas)")}
        for it in items:
            try:
                lid = int(it["id"])
            except (KeyError, TypeError, ValueError):
                omitidas += 1
                continue
            lin = c.execute("SELECT * FROM lineas WHERE id=? AND os=?", (lid, reg["os"])).fetchone()
            if not lin or lin["estado"] == "template":
                omitidas += 1
                continue
            vuelve = {k: v.get("antes") for k, v in (it.get("cambios") or {}).items()
                      if k in columnas and isinstance(v, dict) and "antes" in v and lin[k] == v.get("despues")}
            if not vuelve:
                omitidas += 1
                continue
            c.execute(f"UPDATE lineas SET {','.join(k + '=?' for k in vuelve)} WHERE id=?", list(vuelve.values()) + [lid])
            restauradas.append({"id": lid, "transaccion": lin["nro_transaccion"],
                                "cambios": {k: {"antes": lin[k], "despues": v} for k, v in vuelve.items()}})
        logic.reclasificar(c, [r["id"] for r in restauradas])
    for i in range(0, len(restauradas), 500):
        A(u, "lineas.deshacer_modificacion", reg["os"], "linea", None, cantidad=len(restauradas), parte=i // 500 + 1,
          registro_deshecho=reg["id"], lineas=restauradas[i:i + 500])
    return {"tipo": "modificacion", "devueltas": len(restauradas), "omitidas": omitidas}


def _deshacer_alta_padron(reg, u):
    try:
        det = json.loads(reg["detalle"] or "{}")
    except ValueError:
        det = {}
    fila = db.q1("SELECT * FROM profesionales WHERE os=? AND cuenta=? AND cuit=? AND nombre=? ORDER BY id DESC",
                 (reg["os"], det.get("cuenta", ""), det.get("cuit", ""), det.get("nombre", "")))
    if not fila:
        return {"tipo": "padron", "devueltas": 0, "omitidas": 1}
    with db.tx() as c:
        c.execute("DELETE FROM profesionales WHERE id=?", (fila["id"],))
    fila.pop("nombre_norm", None)
    A(u, "padron.baja", reg["os"], "profesional", fila["id"], motivo=f"deshace el alta del registro {reg['id']}",
      **{k: v for k, v in fila.items() if k not in ("id", "os")})
    return {"tipo": "padron", "devueltas": 1, "omitidas": 0}


def _deshacer_baja_padron(reg, u):
    """Vuelve a cargar en el padrón al profesional que se había quitado, con los mismos datos."""
    try:
        det = json.loads(reg["detalle"] or "{}")
    except ValueError:
        det = {}
    campos = ["cuenta", "nombre", "cuit", "especialidad", "categoria", "resp_fiscal", "matricula", "efector"]
    vals = {k: str(det.get(k, "") or "").strip() for k in campos}
    if not vals["nombre"]:
        raise HTTPException(400, "El registro no tiene los datos del profesional.")
    if db.q1("SELECT id FROM profesionales WHERE os=? AND cuenta=? AND cuit=? AND nombre=?",
             (reg["os"], vals["cuenta"], vals["cuit"], vals["nombre"])):
        return {"tipo": "padron_baja", "devueltas": 0, "omitidas": 1}
    campos, vals = campos + ["codigo_iva"], {**vals, "codigo_iva": logic.codigo_iva(vals["resp_fiscal"])}
    with db.tx() as c:
        c.execute(f"INSERT INTO profesionales(os,{','.join(campos)},nombre_norm) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  [reg["os"]] + [vals[k] for k in campos] + [logic.norm(vals["nombre"])])
    A(u, "padron.alta", reg["os"], "profesional", None, motivo=f"deshace la baja del registro {reg['id']}", **vals)
    return {"tipo": "padron_baja", "devueltas": 1, "omitidas": 0}


@app.post("/api/auditoria/{aid}/deshacer")
def auditoria_deshacer(aid: int, u=Admin):
    """Deshace un procesamiento: devuelve a Pre-facturación las líneas de ese registro que sigan en Facturación."""
    reg = db.q("SELECT * FROM auditoria WHERE id=?", (aid,))
    if not reg or reg[0]["accion"] not in DESHACIBLES:
        raise HTTPException(400, "Este tipo de registro no se puede deshacer desde acá.")
    reg = reg[0]
    if reg["accion"] in ("lineas.modificar_masivo", "linea.modificar"):
        return _deshacer_modificacion(reg, u)
    if reg["accion"] == "padron.alta":
        return _deshacer_alta_padron(reg, u)
    if reg["accion"] == "padron.baja":
        return _deshacer_baja_padron(reg, u)
    try:
        ids = [int(x["id"]) for x in json.loads(reg["detalle"] or "{}").get("lineas", [])]
    except (ValueError, TypeError, KeyError):
        ids = []
    if not ids:
        raise HTTPException(400, "El registro no tiene el detalle de las líneas procesadas.")
    devueltas = []
    with db.tx() as c:
        for bloque in (ids[i:i + 500] for i in range(0, len(ids), 500)):
            marcas = ",".join("?" * len(bloque))
            filas = c.execute(f"SELECT id, nro_transaccion FROM lineas WHERE os=? AND estado='facturacion' AND id IN ({marcas})",
                              [reg["os"]] + bloque).fetchall()
            for f in filas:
                c.execute("UPDATE lineas SET estado='prefact' WHERE id=?", (f["id"],))
                devueltas.append({"id": f["id"], "transaccion": f["nro_transaccion"]})
    if devueltas:
        A(u, "lineas.rechazar", reg["os"], "linea", None, cantidad=len(devueltas), motivo=f"deshace el procesamiento del registro {aid}",
          registro_deshecho=aid, lineas=devueltas)
    return {"tipo": "procesar", "devueltas": len(devueltas), "omitidas": len(ids) - len(devueltas)}


@app.get("/api/auditoria/exportar")
def auditoria_exportar(q: str = "", usuario: str = "", accion: str = "", desde: str = "", hasta: str = "", u=Admin):
    filas = _auditoria(q, usuario, accion, desde, hasta)
    A(u, "auditoria.exportar", filas=len(filas))
    df = pd.DataFrame(filas, columns=["id", "fecha", "usuario", "ip", "accion", "os", "entidad", "entidad_id", "detalle"])
    return _descarga(logic.df_a_xlsx(df, "Auditoria"), f"Auditoria_{date.today():%Y%m%d}.xlsx")


@app.get("/api/backups")
def backups(u=Admin):
    return {"filas": seguridad.listar_backups(), "conservar": seguridad.BACKUP_KEEP, "cada_horas": seguridad.BACKUP_HOURS}


@app.post("/api/backups")
def backup_crear(u=Admin):
    r = seguridad.crear_backup()
    A(u, "backup.manual", entidad="backup", entidad_id=r["nombre"], bytes=r["bytes"])
    return r


@app.get("/api/backups/{nombre}")
def backup_descargar(nombre: str, u=Admin):
    ruta = seguridad.ruta_backup(nombre)
    if not ruta:
        raise HTTPException(404, "Copia inexistente.")
    A(u, "backup.descarga", entidad="backup", entidad_id=nombre)
    return FileResponse(ruta, media_type="application/gzip", filename=nombre, headers={"Cache-Control": "no-store"})


# ───────────────────────── utilidades ─────────────────────────

def _os(os_key):
    os_key = (os_key or "").upper()
    if os_key not in logic.OBRAS:
        raise HTTPException(400, "Obra social inválida.")
    return os_key


async def _leer(archivo: UploadFile):
    datos = await archivo.read()
    if not datos:
        raise HTTPException(400, "El archivo está vacío.")
    if len(datos) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"El archivo supera {MAX_UPLOAD_MB} MB.")
    return datos, archivo.filename or "archivo.xlsx"


def _descarga(contenido: bytes, nombre: str, extra=None):
    h = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"}
    h.update(extra or {})
    return Response(contenido, media_type=XLSX, headers=h)


def _resumen(os_key):
    r = {e: 0 for e in ("prefact", "facturacion", "template")}
    for f in db.q("SELECT estado, COUNT(*) n FROM lineas WHERE os=? GROUP BY estado", (os_key,)):
        r[f["estado"]] = f["n"]
    r["padron"] = db.scalar("SELECT COUNT(*) FROM profesionales WHERE os=?", (os_key,))
    r["valores"] = db.scalar("SELECT COUNT(*) FROM valores WHERE os=?", (os_key,))
    r["evweb"] = db.scalar("SELECT COUNT(*) FROM evweb_filas WHERE os=?", (os_key,))
    r["templates"] = db.scalar("SELECT COUNT(*) FROM templates WHERE os=?", (os_key,))
    return r


@app.get("/api/resumen")
def resumen(os: str, u=Auth):
    return _resumen(_os(os))


# ───────────────────────── padrón ─────────────────────────

@app.get("/api/padron")
def padron(os: str, q: str = "", u=Auth):
    filas = db.q("SELECT id,cuenta,nombre,cuit,especialidad,categoria,resp_fiscal,matricula,efector,codigo_iva "
                 "FROM profesionales WHERE os=? ORDER BY nombre", (_os(os),))
    if q:
        b = logic.norm(q)
        filas = [f for f in filas if b in logic.norm(" ".join(str(v or "") for v in f.values()))]
    return {"filas": filas, "arca": arca.configurado()}


ARCA_JOBS = {}      # obra social → estado de la última actualización desde ARCA


def _run_arca(os_key, quien):
    """Consulta en ARCA la condición fiscal de cada profesional del padrón y actualiza los que cambiaron."""
    job = ARCA_JOBS[os_key]
    try:
        profs = db.q("SELECT id, nombre, cuit, resp_fiscal FROM profesionales WHERE os=? ORDER BY nombre", (os_key,))
        por_cuit = {}
        for p in profs:
            c = re.sub(r"\D", "", p["cuit"] or "")
            if len(c) == 11:
                por_cuit.setdefault(c, []).append(p)
            else:
                job["sin_cuit"] += 1
        job["total"] = len(por_cuit)
        fallas_seguidas = 0
        for cuit, lista in por_cuit.items():
            try:
                r = arca.consultar(cuit)
                fallas_seguidas = 0
            except arca.ArcaError as e:
                job["errores"].append({"cuit": cuit, "profesional": lista[0]["nombre"], "motivo": str(e)})
                fallas_seguidas = 0 if e.estado == 404 else fallas_seguidas + 1
                if fallas_seguidas >= 5:      # Arcanum caído o clave mala: no tiene sentido seguir
                    raise ValueError(f"Se interrumpió: {e}")
                job["hechos"] += 1
                continue
            nueva = r["resp_fiscal"]
            if not nueva:
                job["sin_datos"].append({"cuit": cuit, "profesional": lista[0]["nombre"],
                                         "motivo": r["observacion"] or "la constancia no informa la condición frente al IVA"})
            else:
                for p in lista:
                    if logic.norm(p["resp_fiscal"]) != logic.norm(nueva):
                        with db.tx() as c:
                            c.execute("UPDATE profesionales SET resp_fiscal=?, codigo_iva=? WHERE id=?",
                                      (nueva, logic.codigo_iva(nueva), p["id"]))
                        job["cambios"].append({"cuit": cuit, "profesional": p["nombre"], "antes": p["resp_fiscal"] or "",
                                               "despues": nueva, "codigo_iva": logic.codigo_iva(nueva)})
            job["hechos"] += 1
        job["estado"] = "terminado"
    except Exception as e:
        job["estado"], job["error"] = "error", str(e)
    auditar(quien["usuario"], quien["ip"], "padron.actualizar_arca", os_key, "padron", None,
            {"estado": job["estado"], "error": job["error"], "consultados": job["hechos"], "de": job["total"],
             "modificados": len(job["cambios"]), "sin_datos": len(job["sin_datos"]), "errores": len(job["errores"]),
             "backup_previo": job["backup"], "cambios": job["cambios"][:400]})


@app.post("/api/padron/arca")
async def padron_arca(request: Request, u=Auth):
    """Arranca la actualización de la responsabilidad fiscal del padrón con los datos de ARCA."""
    os_key = _os((await request.json()).get("os"))
    if not arca.configurado():
        raise ValueError("La conexión con ARCA no está configurada. El administrador debe cargar ARCANUM_URL, "
                         "ARCANUM_API_KEY y ARCANUM_CUIT en las variables de entorno del servicio.")
    if any(j["estado"] == "corriendo" for j in ARCA_JOBS.values()):
        raise ValueError("Ya hay una actualización desde ARCA en curso. Esperá a que termine.")
    b = seguridad.crear_backup()
    ARCA_JOBS[os_key] = {"os": os_key, "estado": "corriendo", "error": None, "total": 0, "hechos": 0, "sin_cuit": 0,
                         "cambios": [], "sin_datos": [], "errores": [], "backup": b["nombre"]}
    threading.Thread(target=_run_arca, args=(os_key, u), daemon=True).start()
    return {"ok": True}


@app.get("/api/padron/arca")
def padron_arca_estado(os: str, u=Auth):
    j = ARCA_JOBS.get(_os(os))
    if not j:
        return {"job": None}
    return {"job": {**{k: j[k] for k in ("estado", "error", "total", "hechos", "sin_cuit")},
                    "cambios": j["cambios"][:300], "n_cambios": len(j["cambios"]),
                    "sin_datos": j["sin_datos"][:100], "n_sin_datos": len(j["sin_datos"]),
                    "errores": j["errores"][:100], "n_errores": len(j["errores"])}}


@app.get("/api/padron/arca/{cuit}")
def padron_arca_cuit(cuit: str, u=Auth):
    """Consulta un CUIT en ARCA (para completar la responsabilidad fiscal al editar un profesional)."""
    r = arca.consultar(cuit)
    A(u, "padron.consultar_arca", None, "profesional", None, cuit=r["cuit"], resp_fiscal=r["resp_fiscal"])
    return {**r, "codigo_iva": logic.codigo_iva(r["resp_fiscal"])}


@app.post("/api/padron/importar")
async def padron_importar(os: str = Form(...), archivo: UploadFile = File(...), u=Auth):
    datos, nombre = await _leer(archivo)
    n = logic.importar_padron(_os(os), datos, nombre)
    A(u, "padron.importar", _os(os), "padron", archivo=nombre, profesionales=n)
    return {"importados": n}


@app.put("/api/padron/{pid}")
async def padron_editar(pid: int, request: Request, u=Auth):
    d = await request.json()
    campos = ["cuenta", "nombre", "cuit", "especialidad", "categoria", "resp_fiscal", "matricula", "efector"]
    vals = {k: str(d.get(k, "") or "").strip() for k in campos}
    campos, vals = campos + ["codigo_iva"], {**vals, "codigo_iva": logic.codigo_iva(vals["resp_fiscal"])}
    if not vals["nombre"]:
        raise ValueError("El nombre es obligatorio.")
    antes = db.q1("SELECT * FROM profesionales WHERE id=?", (pid,))
    if not antes:
        raise HTTPException(404, "Profesional inexistente.")
    with db.tx() as c:
        c.execute(f"UPDATE profesionales SET {','.join(k + '=?' for k in campos)}, nombre_norm=? WHERE id=?",
                  [vals[k] for k in campos] + [logic.norm(vals["nombre"]), pid])
    A(u, "padron.modificar", antes["os"], "profesional", pid, profesional=vals["nombre"],
      cambios={k: {"antes": antes[k], "despues": vals[k]} for k in campos if str(antes[k] if antes[k] is not None else "") != str(vals[k])})
    return {"ok": True}


@app.post("/api/padron")
async def padron_alta(request: Request, u=Auth):
    d = await request.json()
    os_key = _os(d.get("os"))
    campos = ["cuenta", "nombre", "cuit", "especialidad", "categoria", "resp_fiscal", "matricula", "efector"]
    vals = {k: str(d.get(k, "") or "").strip() for k in campos}
    campos, vals = campos + ["codigo_iva"], {**vals, "codigo_iva": logic.codigo_iva(vals["resp_fiscal"])}
    if not vals["nombre"]:
        raise ValueError("El nombre es obligatorio.")
    with db.tx() as c:
        c.execute(f"INSERT INTO profesionales(os,{','.join(campos)},nombre_norm) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  [os_key] + [vals[k] for k in campos] + [logic.norm(vals["nombre"])])
    A(u, "padron.alta", os_key, "profesional", None, **vals)
    return {"ok": True}


@app.delete("/api/padron/{pid}")
def padron_baja(pid: int, u=Auth):
    antes = db.q1("SELECT * FROM profesionales WHERE id=?", (pid,))
    if not antes:
        raise HTTPException(404, "Profesional inexistente.")
    with db.tx() as c:
        c.execute("DELETE FROM profesionales WHERE id=?", (pid,))
    antes.pop("nombre_norm", None)
    A(u, "padron.baja", antes["os"], "profesional", pid, **{k: v for k, v in antes.items() if k not in ("id", "os")})
    return {"ok": True}


@app.get("/api/padron/exportar")
def padron_exportar(os: str, u=Auth):
    df = pd.DataFrame(db.q(
        "SELECT cuenta Cuenta,nombre Profesional,cuit CUIT,especialidad Especialidad,categoria Categoria,"
        "resp_fiscal 'Responsabilidad fiscal',matricula Matricula,efector Efector,codigo_iva 'Codigo de IVA' FROM profesionales WHERE os=? ORDER BY nombre",
        (_os(os),)))
    A(u, "padron.exportar", _os(os), "padron", filas=len(df))
    return _descarga(logic.df_a_xlsx(df, "Padron"), f"Padron_{_os(os)}.xlsx")


# ───────────────────────── valores ─────────────────────────

@app.get("/api/valores/meta")
def valores_meta(os: str, u=Auth):
    os_key = _os(os)
    pers = [r["periodo"] for r in db.q("SELECT DISTINCT periodo FROM valores WHERE os=?", (os_key,))]
    pers.sort(key=lambda p: (p[2:], p[:2]), reverse=True)
    esp = {p: [r["especialidad"] for r in db.q(
        "SELECT especialidad, MIN(id) m FROM valores WHERE os=? AND periodo=? GROUP BY especialidad ORDER BY m",
        (os_key, p))] for p in pers}
    return {"periodos": pers, "especialidades": esp}


def _valores(os_key, periodo, especialidad="", q="", tipo="", unidad=0):
    sql = ("SELECT v.*, u.tipo_unidad, u.valor valor_unidad FROM valores v LEFT JOIN unidades u ON u.id=v.unidad_id "
           "WHERE v.os=? AND v.periodo=?")
    par = [os_key, periodo]
    for campo, val in (("v.especialidad", especialidad), ("v.tipo_valor", tipo), ("v.unidad_id", unidad)):
        if val:
            sql += f" AND {campo}=?"
            par.append(val)
    filas = db.q(sql + " ORDER BY v.id", par)
    if q:
        b = logic.norm(q)
        filas = [f for f in filas if b in logic.norm(
            f"{f['codigo']} {f['codigo_prestador']} {f['descripcion']} {f['seccion']} {f['grupo']}")]
    return filas


def _unidades(os_key, periodo, especialidad=""):
    filas = db.q("SELECT u.*, (SELECT COUNT(*) FROM valores v WHERE v.unidad_id=u.id) prestaciones FROM unidades u "
                 "WHERE u.os=? AND u.periodo=? ORDER BY (u.origen='general'), u.id", (os_key, periodo))
    if especialidad:
        usadas = {r["unidad_id"] for r in db.q(
            "SELECT DISTINCT unidad_id FROM valores WHERE os=? AND periodo=? AND especialidad=?",
            (os_key, periodo, especialidad))}
        filas = [f for f in filas if f["id"] in usadas or f["especialidad"] == especialidad]
    return filas


@app.get("/api/valores")
def valores(os: str, periodo: str, especialidad: str = "", q: str = "", tipo: str = "", unidad: int = 0,
            limite: int = 1500, desde: int = 0, u=Auth):
    filas = _valores(_os(os), periodo, especialidad, q, tipo, unidad)
    return {"total": len(filas), "por_unidad": sum(1 for f in filas if f["tipo_valor"] == "unidad"),
            "fijas": sum(1 for f in filas if f["tipo_valor"] == "fijo"),
            "filas": filas[desde:desde + limite] if limite > 0 else filas,
            "unidades": _unidades(_os(os), periodo, especialidad)}


@app.post("/api/valores/importar")
async def valores_importar(os: str = Form(...), periodo: str = Form(""), archivo: UploadFile = File(...), u=Auth):
    datos, nombre = await _leer(archivo)
    r = logic.importar_grilla(_os(os), periodo, datos, nombre)
    logic.completar_valores_lineas()
    logic.completar_clasificacion()
    A(u, "valores.importar", _os(os), "grilla", r["periodo"], archivo=nombre, prestaciones=r["filas"],
      por_unidad=r["por_unidad"], fijas=r["fijas"], unidades=r["unidades"], solapas=r["hojas"])
    return r


@app.post("/api/valores/recalcular")
async def valores_recalcular(request: Request, u=Auth):
    """«Actualizar valores por unidades»: recalcula unidades × valor de la unidad en todo el período."""
    d = await request.json()
    os_key, periodo = _os(d.get("os")), logic.validar_periodo(d.get("periodo"))
    r = smg.recalcular_unidades(os_key, periodo)
    A(u, "valores.recalcular_unidades", os_key, "grilla", periodo, **r)
    return r


@app.post("/api/valores/copiar")
async def valores_copiar(request: Request, u=Auth):
    d = await request.json()
    os_key = _os(d.get("os"))
    origen, destino = logic.validar_periodo(d.get("origen")), logic.validar_periodo(d.get("destino"))
    r = logic.grillas.copiar_periodo(os_key, origen, destino)
    A(u, "valores.copiar_periodo", os_key, "grilla", destino, origen=origen, **r)
    return r


@app.put("/api/unidades/{uid}")
async def unidad_editar(uid: int, request: Request, u=Auth):
    d = await request.json()
    r = logic.grillas.cambiar_unidad(uid, logic.num(d.get("valor")))
    un = r.pop("unidad")
    A(u, "valores.unidad_modificar", un["os"], "unidad", uid, periodo=un["periodo"], especialidad=un["especialidad"],
      tipo_unidad=un["tipo_unidad"], **r)
    return r


@app.put("/api/valores/{vid}")
async def valor_editar(vid: int, request: Request, u=Auth):
    d = await request.json()
    v = db.q1("SELECT * FROM valores WHERE id=?", (vid,))
    if not v:
        raise HTTPException(404, "Prestación inexistente.")
    if v["tipo_valor"] == "unidad" and v["unidad_id"]:
        raise ValueError("Esta prestación se calcula por unidades: cambiá el valor de la unidad.")
    nuevo = logic.num(d.get("valor"))
    if nuevo <= 0:
        raise ValueError("El valor debe ser mayor que cero.")
    with db.tx() as c:
        c.execute("UPDATE valores SET valor=? WHERE id=?", (round(nuevo, 2), vid))
    A(u, "valores.valor_fijo_modificar", v["os"], "valor", vid, periodo=v["periodo"], codigo=v["codigo"] or v["codigo_prestador"],
      descripcion=v["descripcion"][:80], antes=v["valor"], despues=round(nuevo, 2))
    return {"ok": True}


# ── Otros: valores cargados a mano para códigos que la grilla no trae

@app.get("/api/otros")
def otros(os: str, u=Auth):
    filas = db.q("SELECT * FROM otros_valores WHERE os=? ORDER BY codigo, COALESCE(especialidad,''), substr(vigencia,3)||substr(vigencia,1,2) DESC", (_os(os),))
    return {"filas": filas}


@app.post("/api/otros")
async def otros_alta(request: Request, u=Auth):
    d = await request.json()
    r = logic.guardar_otro(_os(d.get("os")), d)
    A(u, "valores.otros_alta", r["os"], "otro_valor", r["id"], **{k: r[k] for k in ("codigo", "descripcion", "especialidad", "vigencia", "valor", "valor_r")})
    return r


@app.put("/api/otros/{oid}")
async def otros_editar(oid: int, request: Request, u=Auth):
    d = await request.json()
    antes = db.q1("SELECT * FROM otros_valores WHERE id=?", (oid,))
    if not antes:
        raise HTTPException(404, "Valor inexistente.")
    r = logic.guardar_otro(antes["os"], d, oid)
    A(u, "valores.otros_modificar", r["os"], "otro_valor", oid, codigo=r["codigo"],
      cambios={k: {"antes": antes[k], "despues": r[k]} for k in ("codigo", "descripcion", "especialidad", "vigencia", "valor", "valor_r") if antes[k] != r[k]})
    return r


@app.delete("/api/otros/{oid}")
def otros_baja(oid: int, u=Auth):
    antes = db.q1("SELECT * FROM otros_valores WHERE id=?", (oid,))
    if not antes:
        raise HTTPException(404, "Valor inexistente.")
    with db.tx() as c:
        c.execute("DELETE FROM otros_valores WHERE id=?", (oid,))
    A(u, "valores.otros_baja", antes["os"], "otro_valor", oid, **{k: v for k, v in antes.items() if k not in ("id", "os")})
    return {"ok": True}


def _borrar_en_bloque(u, tabla, accion, d):
    """Elimina las filas elegidas de una tabla de valores y deja en la auditoría lo que se borró."""
    os_key, ids = _os(d.get("os")), [int(i) for i in d.get("ids", [])]
    if not ids:
        raise ValueError("No hay filas seleccionadas.")
    borradas = []
    with db.tx() as c:
        for bloque in (ids[i:i + 500] for i in range(0, len(ids), 500)):
            marcas = ",".join("?" * len(bloque))
            borradas += [dict(r) for r in c.execute(f"SELECT * FROM {tabla} WHERE os=? AND id IN ({marcas})", [os_key] + bloque).fetchall()]
            c.execute(f"DELETE FROM {tabla} WHERE os=? AND id IN ({marcas})", [os_key] + bloque)
    campos = ("codigo", "descripcion", "especialidad", "categoria", "periodo", "vigencia", "valor", "valor_r")
    for i in range(0, len(borradas), 500):
        A(u, accion, os_key, tabla, None, cantidad=len(borradas), parte=i // 500 + 1,
          filas=[{k: f[k] for k in campos if f.get(k) not in (None, "")} for f in borradas[i:i + 500]])
    return {"eliminadas": len(borradas)}


@app.post("/api/otros/eliminar")
async def otros_eliminar(request: Request, u=Auth):
    return _borrar_en_bloque(u, "otros_valores", "valores.otros_baja_masiva", await request.json())


@app.post("/api/valores/eliminar")
async def valores_eliminar(request: Request, u=Auth):
    return _borrar_en_bloque(u, "valores", "valores.baja_masiva", await request.json())


@app.post("/api/otros/importar")
async def otros_importar(os: str = Form(...), archivo: UploadFile = File(...), u=Auth):
    datos, nombre = await _leer(archivo)
    r = logic.importar_otros(_os(os), datos, nombre)
    A(u, "valores.otros_importar", _os(os), "otro_valor", None, archivo=nombre, **r)
    return r


@app.get("/api/otros/exportar")
def otros_exportar(os: str, u=Auth):
    df = pd.DataFrame(db.q("SELECT codigo 'Código', descripcion 'Descripción', COALESCE(especialidad,'') 'Especialidad', "
                           "vigencia 'Vigencia', valor 'Valor', valor_r 'Valor R' FROM otros_valores WHERE os=? "
                           "ORDER BY codigo, 3", (_os(os),)),
                      columns=["Código", "Descripción", "Especialidad", "Vigencia", "Valor", "Valor R"])
    A(u, "valores.otros_exportar", _os(os), "otro_valor", None, filas=len(df))
    return _descarga(logic.df_a_xlsx(df, "Otros"), f"Otros_valores_{_os(os)}.xlsx")


@app.delete("/api/valores")
def valores_borrar(os: str, periodo: str, u=Auth):
    with db.tx() as c:
        n = c.execute("DELETE FROM valores WHERE os=? AND periodo=?", (_os(os), periodo)).rowcount
        c.execute("DELETE FROM unidades WHERE os=? AND periodo=?", (_os(os), periodo))
    A(u, "valores.eliminar", _os(os), "grilla", periodo, filas=n)
    return {"ok": True}


@app.get("/api/valores/exportar")
def valores_exportar(os: str, periodo: str, especialidad: str = "", q: str = "", tipo: str = "", unidad: int = 0, u=Auth):
    filas = _valores(_os(os), periodo, especialidad, q, tipo, unidad)
    df = pd.DataFrame([{
        "Código": f["codigo"], "Código prestador": f["codigo_prestador"], "Descripción": f["descripcion"],
        "Especialidad": f["especialidad"], "Categoría": f["categoria"],
        "Cantidad de unidades": f["unidades"] if f["tipo_valor"] == "unidad" else "N/A",
        "Valor": f["valor"], "Tipo de valor": "Por unidad" if f["tipo_valor"] == "unidad" else "Fijo",
        "Tipo de unidad": f["tipo_unidad"] or "", "Valor de la unidad": f["valor_unidad"],
        "Ayudantes": f["ayudantes"], "Grupo": f["grupo"], "Sección": f["seccion"],
        "Solapa": f["hoja"], "Fila": f["fila"]} for f in filas])
    un = pd.DataFrame([{"Especialidad": x["especialidad"], "Tipo de unidad": x["tipo_unidad"], "Valor": x["valor"],
                        "Período": x["periodo"], "Prestaciones que la usan": x["prestaciones"],
                        "Origen": x["origen"]} for x in _unidades(_os(os), periodo, especialidad)])
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name="Prestaciones")
        un.to_excel(w, index=False, sheet_name="Valores por unidad")
        for h in w.sheets.values():
            logic.sin_formulas(h)
    A(u, "valores.exportar", _os(os), "grilla", periodo, filas=len(filas))
    return _descarga(out.getvalue(), f"Valores_{_os(os)}_{periodo}.xlsx")


# ───────────────────────── EVWEB ─────────────────────────

def _run_bot(jid, os_key, usuario, clave, desde: date, hasta: date, quien):
    job = JOBS[jid]

    def prog(texto, pct):
        job["progreso"] = (texto, float(pct))
        job["log"].append(f"{datetime.now():%H:%M:%S} {texto}")

    try:
        with _bot_lock:   # una sola sesión de EVWEB a la vez
            rangos = generar_rangos_9_dias(desde, hasta)
            # SWISS MEDICAL tiene dos códigos: se extrae uno y después el otro, y se acumulan
            codigos = logic.codigos_evweb(os_key)
            res = {"excels": [], "avisos": [], "error": None}
            for n, cod in enumerate(codigos):
                def prog_cod(texto, pct, _n=n, _cod=cod):
                    prog((f"[{_cod}] " if len(codigos) > 1 else "") + texto, (_n + pct) / len(codigos))
                parcial = ejecutar_extractor(usuario, clave, cod, rangos, prog_cod, HEADLESS)
                for df in parcial["excels"]:
                    df["Código OS extraído"] = cod
                res["excels"] += parcial["excels"]
                res["avisos"] += [(f"[{cod}] " if len(codigos) > 1 else "") + a for a in parcial.get("avisos", [])]
                if parcial.get("error"):
                    res["error"] = (f"[{cod}] " if len(codigos) > 1 else "") + parcial["error"]
                    break
        job["avisos"] = res.get("avisos", [])
        guard = {"filas": 0, "nuevas": 0}
        if res["excels"]:
            prog("Guardando datos extraídos…", 0.92)
            guard = logic.guardar_evweb(os_key, res["excels"], "bot", f"{desde:%d/%m/%Y}", f"{hasta:%d/%m/%Y}")
        job["resultado"] = {**guard, "tramos": len(rangos) * len(codigos), "descargados": len(res["excels"]),
                            "codigos": codigos}
        auditar(quien["usuario"], quien["ip"], "evweb.extraccion_fin", os_key, "evweb", None,
                {"desde": f"{desde:%d/%m/%Y}", "hasta": f"{hasta:%d/%m/%Y}", **job["resultado"],
                 "error": res.get("error"), "avisos": job["avisos"]})
        if res.get("error"):
            job["error"] = res["error"] + (f" (se guardaron {guard['filas']} filas de los tramos ya descargados)"
                                           if guard["filas"] else "")
            job["estado"] = "error"
        else:
            job["estado"] = "listo"
            prog("Extracción finalizada", 1.0)
    except Exception as e:
        job["error"] = f"{e}"
        job["log"].append(traceback.format_exc())
        auditar(quien["usuario"], quien["ip"], "evweb.extraccion_error", os_key, "evweb", None, {"error": str(e)})
        job["estado"] = "error"


@app.post("/api/evweb/extraer")
async def evweb_extraer(request: Request, u=Auth):
    d = await request.json()
    os_key = _os(d.get("os"))
    try:
        desde = datetime.strptime(d.get("desde", ""), "%Y-%m-%d").date()
        hasta = datetime.strptime(d.get("hasta", ""), "%Y-%m-%d").date()
    except ValueError:
        raise ValueError("Indicá fecha de carga desde y hasta.")
    if hasta < desde:
        raise ValueError("La fecha 'hasta' debe ser posterior a 'desde'.")
    if (hasta - desde).days > 370:
        raise ValueError("El rango máximo es de un año.")
    if not d.get("usuario") or not d.get("clave"):
        raise ValueError("Ingresá usuario y contraseña de EVWEB.")
    if any(j["estado"] == "corriendo" for j in JOBS.values()):
        raise ValueError("Ya hay una extracción en curso. Esperá a que termine.")
    jid = uuid.uuid4().hex
    JOBS[jid] = {"id": jid, "os": os_key, "estado": "corriendo", "progreso": ("Iniciando…", 0.02), "log": [],
                 "avisos": [], "error": None, "resultado": None,
                 "tramos": generar_rangos_9_dias(desde, hasta)}
    A(u, "evweb.extraccion_inicio", os_key, "evweb", None, desde=f"{desde:%d/%m/%Y}", hasta=f"{hasta:%d/%m/%Y}",
      usuario_evweb=d["usuario"], tramos=len(JOBS[jid]["tramos"]))
    threading.Thread(target=_run_bot, args=(jid, os_key, d["usuario"], d["clave"], desde, hasta, u), daemon=True).start()
    return {"job": jid}


@app.get("/api/evweb/tramos")
def evweb_tramos(desde: str, hasta: str, u=Auth):
    try:
        a, b = datetime.strptime(desde, "%Y-%m-%d").date(), datetime.strptime(hasta, "%Y-%m-%d").date()
    except ValueError:
        return {"tramos": []}
    return {"tramos": generar_rangos_9_dias(a, b) if b >= a and (b - a).days <= 370 else []}


@app.get("/api/evweb/job")
def evweb_job(id: str = "", os: str = "", u=Auth):
    job = JOBS.get(id) if id else next((j for j in reversed(list(JOBS.values())) if j["estado"] == "corriendo"), None)
    if not job:
        return {"job": None}
    return {"job": {k: job[k] for k in ("id", "os", "estado", "progreso", "avisos", "error", "resultado", "tramos")}
            | {"log": job["log"][-40:]}}


@app.post("/api/evweb/importar")
async def evweb_importar(os: str = Form(...), archivo: UploadFile = File(...), u=Auth):
    datos, nombre = await _leer(archivo)
    df = logic.leer_tabla(datos, nombre)
    r = logic.guardar_evweb(_os(os), [df], f"archivo: {nombre}")
    A(u, "evweb.importar", _os(os), "evweb", None, archivo=nombre, filas=r["filas"], nuevas=r["nuevas"])
    return r


@app.get("/api/evweb")
def evweb(os: str, q: str = "", fdesde: str = "", fhasta: str = "", prof: str = "", nro: str = "",
          limite: int = 500, desde: int = 0, u=Auth):
    os_key = _os(os)
    regs, total = logic.evweb_filas(os_key, q, fdesde, fhasta, prof, nro, limite, desde, contar=True)
    cols = list(dict.fromkeys(k for r in regs[:300] for k in r))
    ext = db.q("SELECT * FROM evweb_extracciones WHERE os=? ORDER BY id DESC LIMIT 30", (os_key,))
    rango = db.q1("SELECT MIN(NULLIF(fecha,'')) d, MAX(fecha) h, COUNT(*) n FROM evweb_filas WHERE os=?", (os_key,))
    return {"total": total, "columnas": cols, "filas": regs,
            "extracciones": ext, "profesionales": logic.opciones_profesional("evweb_filas", os_key),
            "rango": rango, "archivar_hasta": archivo.periodo_a_archivar()}


@app.get("/api/evweb/exportar")
def evweb_exportar(os: str, q: str = "", fdesde: str = "", fhasta: str = "", prof: str = "", nro: str = "", u=Auth):
    df = logic.evweb_df(_os(os), q, fdesde, fhasta, prof, nro)
    A(u, "evweb.exportar", _os(os), "evweb", None, filas=len(df),
      filtros={k: v for k, v in (("texto", q), ("desde", fdesde), ("hasta", fhasta), ("profesional", prof), ("transaccion", nro)) if v})
    return _descarga(logic.df_a_xlsx(df, "EVWEB"), f"Datos_extraidos_evweb_{_os(os)}_{date.today():%Y%m%d}.xlsx")


# ───────────────────────── archivo mensual (solo administrador) ─────────────────────────

@app.get("/api/archivo")
def archivo_lista(u=Admin):
    per = archivo.periodo_a_archivar()
    return {"filas": archivo.listar(), "dia": archivo.DIA_ARCHIVO, "periodo": per,
            "pendiente": {k: archivo.pendiente(k, per) for k in logic.OBRAS}}


@app.post("/api/archivo")
async def archivo_ahora(request: Request, u=Admin):
    d = await request.json()
    os_key, periodo = _os(d.get("os")), logic.validar_periodo(d.get("periodo"))
    hoy = date.today()
    if (periodo[2:], periodo[:2]) >= (f"{hoy.year:04d}", f"{hoy.month:02d}"):
        raise ValueError("Solo se pueden archivar períodos anteriores al mes en curso.")
    b = seguridad.crear_backup()
    r = archivo.archivar(os_key, periodo)
    if not r:
        raise ValueError(f"No hay datos de {os_key} para archivar hasta {periodo}.")
    A(u, "archivo.manual", os_key, "archivo", r["archivo"], backup_previo=b["nombre"], **r)
    return r


@app.get("/api/archivo/{nombre}")
def archivo_descargar(nombre: str, u=Admin):
    r = archivo.ruta(nombre)
    if not r:
        raise HTTPException(404, "Archivo inexistente.")
    A(u, "archivo.descarga", nombre.split("_")[1], "archivo", nombre)
    return FileResponse(r, media_type=XLSX, filename=nombre, headers={"Cache-Control": "no-store"})


# ───────────────────────── pre-facturación / facturación ─────────────────────────

@app.post("/api/prefacturar")
async def prefacturar(os: str = Form(...), periodo: str = Form(...), solo_nuevas: str = Form(""),
                      modo: str = Form("evweb"), archivo: UploadFile = File(...), u=Auth):
    datos, nombre = await _leer(archivo)
    modo = modo if modo in ("evweb", "grilla") else "evweb"
    try:
        r = logic.prefacturar(_os(os), periodo, datos, nombre, solo_nuevas == "1", modo)
        if _os(os) == "SWISS":
            r["modo"] = modo
    except logic.ArchivoDuplicado as e:
        A(u, "prefacturacion.frenada_por_duplicados", _os(os), "prefacturacion", periodo, archivo=nombre, **e.info)
        return JSONResponse({"detail": str(e), "duplicado": e.info}, status_code=409)
    A(u, "prefacturacion.iniciar", _os(os), "prefacturacion", periodo, archivo=nombre, **r)
    return r


@app.post("/api/prefacturar/reiniciar")
async def prefacturar_reiniciar(request: Request, u=Auth):
    d = await request.json()
    os_key = _os(d.get("os"))
    b = seguridad.crear_backup()          # copia de seguridad antes de borrar
    r = logic.reiniciar_prefacturacion(os_key)
    A(u, "prefacturacion.reiniciar", os_key, "prefacturacion", None, backup_previo=b["nombre"], **r)
    return r


@app.delete("/api/evweb")
def evweb_quitar(os: str, u=Auth):
    os_key = _os(os)
    b = seguridad.crear_backup()
    r = logic.quitar_evweb(os_key)
    A(u, "evweb.quitar_datos", os_key, "evweb", None, backup_previo=b["nombre"], **r)
    return r


_LISTA_SQL = ("COALESCE(cuenta,'')<>'' AND COALESCE(profesional,'')<>'' AND COALESCE(cod_practica,'')<>'' "
              "AND COALESCE(valor_unit,0)>0")        # misma regla que logic.validar_para_procesar


def _lineas_sql(os_key, estado, periodo="", cruce="", prof="", nro="", rf="", afil="", cods="", valor="", cat="", esp="", clasif=""):
    """Condición SQL (desde «FROM lineas …») y parámetros de los filtros de líneas."""
    sql, par = " FROM lineas WHERE os=? AND estado=?", [os_key, estado]
    if clasif:      # VALIDADA / VALIDADA MANUAL
        sql += " AND COALESCE(clasif,'VALIDADA')=?"
        par.append(clasif)
    if cat:         # categoría del profesional («-» = sin dato)
        sql += " AND COALESCE(categoria,'')=?"
        par.append("" if cat == "-" else cat)
    if esp:         # especialidad del profesional
        sql += " AND COALESCE(especialidad,'')=?"
        par.append("" if esp == "-" else esp)
    if valor:       # «sin» / «con» valor unitario
        sql += " AND COALESCE(valor_unit,0)" + ("<=0" if valor == "sin" else ">0")
    if cods:        # «difieren» / «coinciden»: código propuesto contra el del archivo
        sql += " AND " + ("" if cods == "difieren" else "NOT ") + \
            "(COALESCE(cod_propuesto,'')<>'' AND LTRIM(cod_propuesto,'0')<>LTRIM(cod_practica,'0'))"
    if rf:          # condición del profesional («-» = sin dato)
        sql += " AND COALESCE(resp_fiscal,'')=?"
        par.append("" if rf == "-" else rf)
    if afil:        # condición del afiliado
        sql += " AND COALESCE(cond_afiliado,'')=?"
        par.append("" if afil == "-" else afil)
    if nro.strip():
        sql += " AND nro_transaccion LIKE ?"
        par.append(f"%{logic.limpiar_id(nro)}%")
    cond, p2 = logic.filtro_profesional(prof)
    sql, par = sql + cond, par + p2
    if periodo:
        sql += " AND periodo=?"
        par.append(periodo)
    if cruce:
        sql += " AND cruce=?"
        par.append(cruce)
    return sql, par


def _lineas(os_key, estado, periodo="", q="", cruce="", prof="", nro="", rf="", afil="", cods="", valor="", cat="", esp="", clasif=""):
    sql, par = _lineas_sql(os_key, estado, periodo, cruce, prof, nro, rf, afil, cods, valor, cat, esp, clasif)
    filas = db.q("SELECT *" + sql + " ORDER BY id", par)
    if q:
        b = logic.norm(q)
        filas = [f for f in filas if b in logic.norm(" ".join(str(f[k] or "") for k in (
            "nro_transaccion", "afiliado_numero", "afiliado_nombre", "cod_practica", "descripcion", "cuenta",
            "matricula", "profesional", "especialidad", "observacion")))]
    return filas


@app.get("/api/lineas")
def lineas(os: str, estado: str, periodo: str = "", q: str = "", cruce: str = "", prof: str = "", nro: str = "",
           rf: str = "", afil: str = "", cods: str = "", valor: str = "", cat: str = "", esp: str = "", clasif: str = "",
           limite: int = 500, desde: int = 0,
           solo_ids: int = 0, u=Auth):
    os_key = _os(os)
    if estado not in ("prefact", "facturacion", "template"):
        raise HTTPException(400, "Estado inválido.")
    if q.strip():       # el texto libre ignora tildes y mayúsculas: se filtra en memoria
        filas = _lineas(os_key, estado, periodo, q, cruce, prof, nro, rf, afil, cods, valor, cat, esp, clasif)
        if solo_ids:
            return {"ids": [f["id"] for f in filas]}
        total, importe = len(filas), round(sum(f["total"] or 0 for f in filas), 2)
        listas = sum(1 for f in filas if not logic.validar_para_procesar(f))
        tramo = filas[desde:desde + limite] if limite > 0 else filas
    else:               # sin texto libre: cuenta, suma y pagina la base de datos (rápido con muchas filas)
        sql, par = _lineas_sql(os_key, estado, periodo, cruce, prof, nro, rf, afil, cods, valor, cat, esp, clasif)
        if solo_ids:    # para «Seleccionar todas las filtradas»
            return {"ids": [r["id"] for r in db.q("SELECT id" + sql + " ORDER BY id", par)]}
        t = db.q1(f"SELECT COUNT(*) n, COALESCE(SUM(total),0) imp, COALESCE(SUM(CASE WHEN {_LISTA_SQL} THEN 1 ELSE 0 END),0) ok" + sql, par)
        total, importe, listas = t["n"], round(t["imp"], 2), t["ok"]
        tramo = db.q("SELECT *" + sql + " ORDER BY id" + (" LIMIT ? OFFSET ?" if limite > 0 else ""),
                     par + ([limite, max(0, desde)] if limite > 0 else []))
    for f in tramo:
        f["codigos"] = "Difieren cód." if logic.codigos_difieren(f) else "Coinciden códigos"
    cond = lambda campo: [r["v"] or "-" for r in db.q(  # noqa: E731
        f"SELECT DISTINCT COALESCE({campo},'') v FROM lineas WHERE os=? AND estado=? ORDER BY 1", (os_key, estado))]
    pers = [r["periodo"] for r in db.q("SELECT DISTINCT periodo FROM lineas WHERE os=? AND estado=?", (os_key, estado))]
    return {"total": total, "importe": importe, "listas": listas,
            "sin_valor": db.scalar("SELECT COUNT(*) FROM lineas WHERE os=? AND estado=? AND COALESCE(valor_unit,0)<=0", (os_key, estado)),
            "periodos": sorted(pers, key=lambda p: (p[2:], p[:2]), reverse=True), "filas": tramo,
            "profesionales": logic.opciones_profesional("lineas", os_key, "AND estado=?", (estado,)),
            "cond_prof": cond("resp_fiscal"), "cond_afil": cond("cond_afiliado"),
            "categorias": cond("categoria"), "especialidades": cond("especialidad"),
            "clasificacion": ({r["k"]: {"lineas": r["n"], "importe": round(r["imp"] or 0, 2)} for r in db.q(
                "SELECT COALESCE(clasif,'VALIDADA') k, COUNT(*) n, SUM(total) imp FROM lineas WHERE os=? AND estado=? GROUP BY 1",
                (os_key, estado))} if os_key in logic.CON_CLASIFICACION else None),
            "difieren": db.scalar("SELECT COUNT(*) FROM lineas WHERE os=? AND estado=? AND COALESCE(cod_propuesto,'')<>'' "
                                  "AND LTRIM(cod_propuesto,'0')<>LTRIM(cod_practica,'0')", (os_key, estado))}


@app.post("/api/lineas/resumen")
async def lineas_resumen(request: Request, u=Auth):
    """Para el diálogo de Procesar: cuántas de las líneas elegidas tienen código propuesto distinto del archivo."""
    d = await request.json()
    os_key, ids = _os(d.get("os")), [int(i) for i in d.get("ids", [])]
    n, ejemplos = 0, {}
    for bloque in (ids[i:i + 500] for i in range(0, len(ids), 500)):
        for f in db.q(f"SELECT cod_practica, cod_propuesto FROM lineas WHERE os=? AND id IN ({','.join('?' * len(bloque))})",
                      [os_key] + bloque):
            if logic.codigos_difieren(f):
                n += 1
                k = f"{f['cod_practica']} → {f['cod_propuesto']}"
                ejemplos[k] = ejemplos.get(k, 0) + 1
    return {"difieren": n, "cambios": sorted(ejemplos.items(), key=lambda x: -x[1])[:12]}


@app.get("/api/lineas/exportar")
def lineas_exportar(os: str, estado: str, periodo: str = "", q: str = "", cruce: str = "", prof: str = "",
                    nro: str = "", rf: str = "", afil: str = "", cods: str = "", valor: str = "", cat: str = "",
                    esp: str = "", clasif: str = "", u=Auth):
    filas = _lineas(_os(os), estado, periodo, q, cruce, prof, nro, rf, afil, cods, valor, cat, esp, clasif)
    cols = ["periodo", "nro_transaccion", "fecha_prestacion", "afiliado_numero", "afiliado_nombre", "cod_practica",
            "cod_propuesto", "codigos", "descripcion", "cantidad", "cuenta", "matricula", "profesional", "cuit", "especialidad", "categoria",
            "valor_unit", "total", "valor_archivo", "valor_grilla", "total_archivo", "total_grilla", "origen_valor",
            "cruce", "observacion", "resp_fiscal", "cond_afiliado", "iva", "coseguro"] + (
        ["clasif", "cambios_txt"] if _os(os) in logic.CON_CLASIFICACION else [])
    for f in filas:
        f["codigos"] = "Difieren cód." if logic.codigos_difieren(f) else "Coinciden códigos"
        f["total_archivo"] = round(f["valor_archivo"] * (f["cantidad"] or 1), 2) if f["valor_archivo"] else None
        f["total_grilla"] = round(f["valor_grilla"] * (f["cantidad"] or 1), 2) if f["valor_grilla"] else None
    df = pd.DataFrame([{k: f[k] for k in cols} for f in filas], columns=cols)
    nombre = {"prefact": "Prefacturacion", "facturacion": "Facturacion", "template": "Emitidas"}[estado]
    A(u, "lineas.exportar", _os(os), nombre.lower(), periodo or None, filas=len(filas))
    return _descarga(logic.df_a_xlsx(df, nombre), f"{nombre}_{_os(os)}_{periodo or 'todos'}.xlsx")


@app.post("/api/lineas")
async def linea_alta(request: Request, u=Auth):
    """Agrega una línea a mano en pre-facturación (obras sociales con clasificación: queda VALIDADA MANUAL)."""
    d = await request.json()
    r = logic.alta_manual(_os(d.get("os")), d, u["usuario"])
    A(u, "linea.alta_manual", r["os"], "linea", r["id"], **{k: r[k] for k in ("periodo", "nro_transaccion", "fecha_prestacion",
      "afiliado_numero", "afiliado_nombre", "cod_practica", "cantidad", "cuenta", "profesional", "valor_unit", "total")})
    return r


@app.post("/api/lineas/{lid}/copiar")
def linea_copiar(lid: int, u=Auth):
    """Copia una prestación para editarla (queda VALIDADA MANUAL)."""
    r = logic.copiar_linea(lid, u["usuario"])
    A(u, "linea.copiar", r["os"], "linea", r["id"], copiada_de=lid, transaccion=r["nro_transaccion"], cod=r["cod_practica"], total=r["total"])
    return r


@app.put("/api/lineas/{lid}")
async def linea_editar(lid: int, request: Request, u=Auth):
    d = await request.json()
    r = logic.editar_linea(lid, d.get("cambios", {}), bool(d.get("autocompletar")))
    A(u, "linea.modificar", r["os"], "linea", lid, transaccion=r["nro_transaccion"], etapa=r["estado"], cambios=r.pop("_cambios"))
    return r


@app.post("/api/lineas/accion")
async def lineas_accion(request: Request, u=Auth):
    d = await request.json()
    os_key, accion = _os(d.get("os")), d.get("accion")
    ids = [int(i) for i in d.get("ids", [])]
    if not ids:
        raise ValueError("No hay filas seleccionadas.")
    if accion not in ("procesar", "rechazar", "eliminar", "editar", "iva", "revalorizar"):
        raise HTTPException(400, "Acción inválida.")
    iva = d.get("iva")
    if accion == "iva" and iva not in (0, 1):
        raise ValueError("El IVA debe ser 1 (calcula IVA) o 0 (no calcula IVA).")
    fuente = d.get("fuente") if d.get("fuente") in ("archivo", "grilla") else ""
    codigo = "propuesto" if d.get("codigo") == "propuesto" else "archivo"
    con_propuesto = 0
    con_fuente = sin_fuente = 0
    hechas, omitidas, afectadas = 0, [], []
    with db.tx() as c:
        for bloque in (ids[i:i + 500] for i in range(0, len(ids), 500)):
            marcas = ",".join("?" * len(bloque))
            filas = [dict(r) for r in c.execute(
                f"SELECT * FROM lineas WHERE os=? AND id IN ({marcas})", [os_key] + bloque).fetchall()]
            for f in filas:
                if accion == "procesar" and f["estado"] == "prefact":
                    cod_antes = f["cod_practica"]
                    f, cambio_codigo = logic.aplicar_codigo(f, codigo)
                    f, aplicada = logic.aplicar_fuente(f, fuente)
                    faltan = logic.validar_para_procesar(f)
                    if faltan:
                        omitidas.append({"id": f["id"], "nro": f["nro_transaccion"], "faltan": faltan})
                        continue
                    con_fuente, sin_fuente = con_fuente + aplicada, sin_fuente + (not aplicada)
                    con_propuesto += cambio_codigo
                    c.execute("UPDATE lineas SET estado='facturacion', valor_unit=?, total=?, origen_valor=?, cod_practica=?, "
                              "descripcion=? WHERE id=?",
                              (f["valor_unit"], f["total"], f["origen_valor"], f["cod_practica"], f["descripcion"], f["id"]))
                    if cambio_codigo:
                        f["_cod_antes"] = cod_antes
                    if aplicada:      # elegir el valor del archivo o de la grilla no la convierte en manual
                        logic.origen_automatico(c, [f["id"]])
                elif accion == "rechazar" and f["estado"] == "facturacion":
                    c.execute("UPDATE lineas SET estado='prefact' WHERE id=?", (f["id"],))
                elif accion == "eliminar" and f["estado"] in ("prefact", "facturacion"):
                    c.execute("DELETE FROM lineas WHERE id=?", (f["id"],))
                elif accion == "iva" and f["estado"] in ("prefact", "facturacion"):
                    if f["iva"] == iva:
                        continue
                    c.execute("UPDATE lineas SET iva=? WHERE id=?", (iva, f["id"]))
                elif accion == "editar":   # la edición masiva se hace más abajo, con su propio registro
                    continue
                else:
                    continue
                hechas += 1
                if accion == "eliminar":   # se conserva la línea completa en la auditoría
                    afectadas.append({k: f[k] for k in f if k not in ("creado", "template_id") and f[k] not in (None, "")})
                else:
                    afectadas.append({"id": f["id"], "transaccion": f["nro_transaccion"], "cod": f["cod_practica"],
                                      **({"total": f["total"], "origen_valor": f["origen_valor"]} if accion == "procesar" else {}),
                                      **({"codigo_archivo": f["_cod_antes"]} if f.get("_cod_antes") else {}),
                                      **({"iva_antes": f["iva"]} if accion == "iva" else {})})
    if accion == "revalorizar":   # vuelve a valorizar con el padrón, la grilla y «Otros» actuales
        rv, sin_cambio = logic.Revalorizador(os_key), 0
        modo = "evweb" if d.get("modo") == "evweb" else "grilla"
        if modo == "evweb" and not db.scalar("SELECT COUNT(*) FROM evweb_filas WHERE os=?", (os_key,)):
            raise ValueError("No hay datos extraídos de EVWEB para esta obra social. Corré el bot o importá la extracción.")
        por_cruce = {}
        for bloque in (ids[i:i + 500] for i in range(0, len(ids), 500)):
            filas = db.q(f"SELECT * FROM lineas WHERE os=? AND estado IN ('prefact','facturacion') AND id IN ({','.join('?' * len(bloque))})",
                         [os_key] + bloque)
            with db.tx() as c:
                for f in filas:
                    nuevo, cambios = rv.linea(f, modo)
                    if nuevo is not None:
                        por_cruce[nuevo["cruce"]] = por_cruce.get(nuevo["cruce"], 0) + 1
                    if nuevo is None:
                        omitidas.append({"id": f["id"], "nro": f["nro_transaccion"], "faltan": [cambios]})
                        continue
                    hechas += 1
                    if not cambios:
                        sin_cambio += 1
                        continue
                    c.execute(f"UPDATE lineas SET {','.join(k + '=?' for k in cambios)} WHERE id=?",
                              [nuevo[k] for k in cambios] + [f["id"]])
                    logic.origen_automatico(c, [f["id"]], [k for k in cambios if k in logic.CAMPOS_ORIGEN or k == "cuit"] or ["valor_unit"])
                    afectadas.append({"id": f["id"], "transaccion": f["nro_transaccion"], "cambios": cambios})
        for i in range(0, len(afectadas), 500):
            A(u, "lineas.revalorizar", os_key, "linea", None, cantidad=len(afectadas), parte=i // 500 + 1, segun=modo,
              lineas=afectadas[i:i + 500])
        return {"hechas": hechas, "omitidas": omitidas[:50], "n_omitidas": len(omitidas), "cambiaron": len(afectadas),
                "modo": modo, "por_cruce": por_cruce,
                "sin_cambio": sin_cambio, "importe_antes": round(sum(a["cambios"]["total"]["antes"] or 0 for a in afectadas if "total" in a["cambios"]), 2),
                "importe_despues": round(sum(a["cambios"]["total"]["despues"] or 0 for a in afectadas if "total" in a["cambios"]), 2)}
    if accion == "editar":   # edición masiva: mismos cambios a todas las seleccionadas
        hechas, ctx = 0, {}
        for i in ids:
            try:
                r = logic.editar_linea(i, d.get("cambios", {}), True, ctx)
                hechas += 1
                afectadas.append({"id": i, "transaccion": r["nro_transaccion"], "cambios": r["_cambios"]})
            except ValueError as e:
                omitidas.append({"id": i, "nro": "", "faltan": [str(e)]})
    for i in range(0, len(afectadas), 500):   # registros de hasta 500 líneas cada uno
        A(u, {"procesar": "lineas.procesar", "rechazar": "lineas.rechazar", "eliminar": "lineas.eliminar",
              "editar": "lineas.modificar_masivo", "iva": "lineas.asignar_iva"}[accion], os_key, "linea", None,
          cantidad=len(afectadas), **({"iva": iva} if accion == "iva" else {}), parte=i // 500 + 1, **({"valor_tomado_de": fuente} if accion == "procesar" and fuente else {}),
          **({"codigo_tomado": codigo} if accion == "procesar" else {}),
          lineas=afectadas[i:i + 500])
    return {"hechas": hechas, "omitidas": omitidas[:50], "n_omitidas": len(omitidas),
            "fuente": fuente, "con_fuente": con_fuente, "sin_fuente": sin_fuente,
            "codigo": codigo, "con_propuesto": con_propuesto}


# ───────────────────────── templates ─────────────────────────

@app.post("/api/templates")
async def template_generar(request: Request, u=Auth):
    d = await request.json()
    r = logic.generar_template(_os(d.get("os")), [int(i) for i in d.get("ids", [])])
    A(u, "template.generar", _os(d.get("os")), "template", r["id"], **r)
    return r


@app.get("/api/templates")
def templates(os: str, u=Auth):
    return {"filas": db.q("SELECT id,os,periodo,nn,nombre,fecha,filas,total,clasif FROM templates WHERE os=? ORDER BY id DESC",
                          (_os(os),))}


@app.get("/api/templates/{tid}/descargar")
def template_descargar(tid: int, u=Auth):
    t = db.q1("SELECT os, nombre, contenido FROM templates WHERE id=?", (tid,))
    if not t:
        raise HTTPException(404, "Template inexistente.")
    A(u, "template.descargar", t["os"], "template", tid, nombre=t["nombre"])
    return _descarga(t["contenido"], t["nombre"] + ".xlsx")


@app.delete("/api/templates/{tid}")
def template_deshacer(tid: int, u=Auth):
    """DESHACER: las líneas vuelven a Facturación y el template se elimina."""
    t = db.q1("SELECT os, nombre, filas, total FROM templates WHERE id=?", (tid,))
    if not t:
        raise HTTPException(404, "Template inexistente.")
    if not db.scalar("SELECT COUNT(*) FROM lineas WHERE template_id=?", (tid,)):
        raise ValueError("Las líneas de este template ya fueron archivadas: no se puede deshacer.")
    with db.tx() as c:
        c.execute("UPDATE lineas SET estado='facturacion', template_id=NULL WHERE template_id=?", (tid,))
        c.execute("DELETE FROM templates WHERE id=?", (tid,))
    A(u, "template.deshacer", t["os"], "template", tid, **{k: t[k] for k in ("nombre", "filas", "total")})
    return {"ok": True}


# ───────────────────────── presentaciones ─────────────────────────

@app.post("/api/presentaciones/{os}")
async def presentacion(os: str, periodo: str = Form(...), factura: str = Form(""), tipo: str = Form(""),
                       archivo: UploadFile = File(...), validado: UploadFile | None = File(None), u=Auth):
    os_key = _os(os)
    periodo = logic.validar_periodo(periodo)
    datos, nombre = await _leer(archivo)
    if os_key == "GALENO":
        val = await _leer(validado) if validado is not None and validado.filename else None
        salida, info = logic.convertir_galeno(datos, nombre, factura, val)
        archivo_out = f"Anexo de prestaciones_{periodo}.xlsx"
    elif os_key == "SANCOR":
        salida, info = logic.convertir_sancor(datos, nombre, factura)
        archivo_out = f"PrestacionesExport_SANCOR_{periodo}.xlsx"
    elif os_key == "SWISS" and tipo == "manual":      # prestaciones manuales: sin coseguro, suma todos los conceptos
        salida, info = logic.convertir_swiss_manual(datos, nombre, factura)
        archivo_out = f"PrestacionesExport_SWISS_manuales_{periodo}.xlsx"
    elif os_key == "SWISS":
        val = await _leer(validado) if validado is not None and validado.filename else None
        salida, info = logic.convertir_swiss(datos, nombre, factura, val)
        archivo_out = f"PrestacionesExport_SWISS_{periodo}.xlsx"
    else:
        raise HTTPException(400, "AVALIAN no requiere conversión.")
    A(u, "presentacion.convertir", os_key, "presentacion", periodo, archivo=nombre, salida=archivo_out,
      **({"tipo": "prestaciones manuales", "conceptos": info["conceptos"]} if "conceptos" in info else {}),
      factura=factura, filas=info["filas"], cuentas_sin_mp=info["sin_mp"],
      **{k: info[k] for k in ("coseguro_total", "coseguro_filas", "sin_cruce", "coseguro_excedido", "honorarios", "total", "con_iva", "iva_total", "gravado", "exento", "facturado") if k in info})
    return _descarga(salida, archivo_out, {"X-Filas": str(info["filas"]),
                                           "X-Sin-MP": quote(", ".join(info["sin_mp"][:60])),
                                           "X-Sin-MP-N": str(len(info["sin_mp"])),
                                           "X-Sin-Esp": quote(", ".join(info.get("sin_especialidad", [])[:60])),
                                           "X-Sin-Esp-N": str(len(info.get("sin_especialidad", []))),
                                           "X-Honorarios": str(info.get("honorarios", "")), "X-Total": str(info.get("total", "")),
                                           "X-Con-Iva": str(info.get("con_iva", "")), "X-Iva-Total": str(info.get("iva_total", "")),
                                           "X-Conceptos": quote(json.dumps(info.get("conceptos", {}))),
                                           "X-Gravado": str(info.get("gravado", "")), "X-Exento": str(info.get("exento", "")),
                                           "X-Facturado": str(info.get("facturado", "")), "X-Excedidos-N": str(len(info.get("coseguro_excedido", []))),
                                           "X-Coseguro-Total": str(info.get("coseguro_total", "")),
                                           "X-Coseguro-Filas": str(info.get("coseguro_filas", "")),
                                           "X-Sin-Cruce-N": str(info.get("sin_cruce", "")),
                                           "X-Sin-Cruce": quote(", ".join(info.get("sin_cruce_ej", []))),
                                           "X-Excedidos": quote(", ".join(info.get("coseguro_excedido", [])))})


# ───────────────────────── portal de financiadores ─────────────────────────

@app.get("/api/financiadores")
def fin_listar(u=Auth):
    return {"filas": financiadores.listar(), "modalidades": financiadores.MODALIDADES, "cc": financiadores.copias()}


@app.put("/api/financiadores/copias")
async def fin_copias(request: Request, u=Auth):
    """Direcciones que van siempre en copia en los mails de presentación."""
    antes = financiadores.copias()
    cc = financiadores.guardar_copias((await request.json()).get("cc", ""))
    A(u, "financiadores.copias", None, "ajuste", None, antes=antes, despues=cc)
    return {"cc": cc}


@app.delete("/api/financiadores/entregas")
def fin_entregas_borrar(id: int = 0, u=Admin):
    """Elimina una presentación registrada (o todas si no se indica cuál). Solo administradores."""
    filas = financiadores.borrar_entregas(id or None)
    if id and not filas:
        raise HTTPException(404, "Presentación inexistente.")
    A(u, "financiadores.borrar_presentaciones", None, "presentacion", id or None, cantidad=len(filas),
      presentaciones=[{k: f[k] for k in ("numero", "nombre", "periodo", "factura", "importe", "via", "fecha", "usuario")} for f in filas[:300]])
    return {"eliminadas": len(filas)}


@app.post("/api/financiadores/importar")
async def fin_importar(archivo: UploadFile = File(...), u=Auth):
    datos, nombre = await _leer(archivo)
    r = financiadores.importar(datos)
    A(u, "financiadores.importar", None, "financiador", None, archivo=nombre, **r)      # sin credenciales en el registro
    return r


@app.post("/api/financiadores")
async def fin_alta(request: Request, u=Auth):
    f = financiadores.guardar(await request.json())
    A(u, "financiadores.alta", None, "financiador", f["id"], **{k: f[k] for k in financiadores.CAMPOS}, con_clave=bool(f["clave"]))
    return financiadores.publico(f)


@app.put("/api/financiadores/{fid}")
async def fin_editar(fid: int, request: Request, u=Auth):
    antes = db.q1("SELECT * FROM financiadores WHERE id=?", (fid,))
    if not antes:
        raise HTTPException(404, "Financiador inexistente.")
    f = financiadores.guardar(await request.json(), fid)
    cambios = {k: {"antes": antes[k], "despues": f[k]} for k in financiadores.CAMPOS if (antes[k] or "") != (f[k] or "")}
    if antes["clave"] != f["clave"]:
        cambios["clave"] = "modificada"          # nunca se registra el valor
    A(u, "financiadores.modificar", None, "financiador", fid, financiador=f["nombre"], cambios=cambios)
    return financiadores.publico(f)


@app.delete("/api/financiadores/{fid}")
def fin_baja(fid: int, u=Auth):
    antes = db.q1("SELECT * FROM financiadores WHERE id=?", (fid,))
    if not antes:
        raise HTTPException(404, "Financiador inexistente.")
    with db.tx() as c:
        c.execute("DELETE FROM financiadores WHERE id=?", (fid,))
    A(u, "financiadores.baja", None, "financiador", fid, **{k: antes[k] for k in financiadores.CAMPOS})
    return {"ok": True}


@app.post("/api/financiadores/{fid}/presentar")
async def fin_presentar(fid: int, request: Request, u=Auth):
    """Prepara la presentación (vista previa) o, con «confirmar», genera el número y la deja registrada.
    Se confirma cuando el usuario abre el correo o el portal."""
    d = await request.json()
    confirmar = bool(d.get("confirmar"))
    r = financiadores.presentar(fid, d, u["usuario"], registrar=confirmar)
    A(u, "financiadores.presentar" if confirmar else "financiadores.preparar_presentacion", None, "financiador", fid,
      financiador=r["nombre"], via=r["via"], periodo=r["periodo"],
      factura=r["factura"], importe=r["importe"], link=r["link"], numero=r["numero"],
      **({"credenciales_mostradas": True} if r["via"] == "portal" else {"para": r["para"], "cc": r["cc"]}))
    return r


@app.get("/api/financiadores/entregas")
def fin_entregas(fid: int = 0, u=Auth):
    sql, par = "SELECT * FROM entregas", []
    if fid:
        sql, par = sql + " WHERE financiador_id=?", [fid]
    return {"filas": db.q(sql + " ORDER BY id DESC LIMIT 500", par)}


@app.get("/api/financiadores/exportar")
def fin_exportar(u=Auth):
    """Listado de financiadores y de presentaciones. No incluye las contraseñas de los portales."""
    cols = {"nombre": "Obra Social", "ref_principal": "Referente principal", "ref_suplente": "Referente suplente",
            "ref_os": "Referente OS", "ref_os2": "Referente OS 2", "plazo": "Plazo Max Vto", "mails": "Mails",
            "telefono": "Telefono", "url_portal": "URL Portal", "usuario": "Usuario", "modalidad": "Modalidad", "notas": "Notas"}
    df = pd.DataFrame([{t: f[k] for k, t in cols.items()} for f in financiadores.listar()], columns=list(cols.values()))
    A(u, "financiadores.exportar", None, "financiador", None, filas=len(df))
    return _descarga(logic.df_a_xlsx(df, "Financiadores"), "Portal_de_financiadores.xlsx")


# ───────────────────────── Atención al socio ─────────────────────────
# Consultan todos los usuarios; cargan y modifican el operador de Atención al socio y el administrador.

def _base_url(request: Request):
    return os.environ.get("APP_URL", "").strip() or str(request.base_url)


async def _excel(archivo: UploadFile):
    contenido = await archivo.read()
    if len(contenido) > MAX_UPLOAD_MB * 1024 * 1024:
        raise ValueError(f"El archivo supera los {MAX_UPLOAD_MB} MB.")
    return contenido


@app.get("/api/atencion/bases")
def as_bases(u=Auth):
    return atencion.bases()


@app.get("/api/atencion/panel")
def as_panel(desde: str = "", hasta: str = "", u=Auth):
    return atencion.panel(desde, hasta)


@app.get("/api/atencion/tickets")
def as_tickets(tipo: str = "", estatus: str = "", area: str = "", desde: str = "", hasta: str = "", q: str = "", u=Auth):
    return {"filas": atencion.listar_tickets({"tipo": tipo, "estatus": estatus, "area": area, "desde": desde, "hasta": hasta, "q": q})}


@app.get("/api/atencion/tickets/exportar")
def as_tickets_exportar(tipo: str = "", estatus: str = "", area: str = "", desde: str = "", hasta: str = "", q: str = "", u=Auth):
    filas = atencion.listar_tickets({"tipo": tipo, "estatus": estatus, "area": area, "desde": desde, "hasta": hasta, "q": q})
    cols = {"numero": "Ticket", "tipo": "Tipo", "estatus": "Estatus", "cuenta": "Cuenta", "profesional": "Profesional", "especialidad": "Especialidad",
            "os": "Obra social", "ref_os": "Referente obra social", "origen": "Origen", "categoria": "Categoría", "area": "Área referente",
            "deriv_area": "Derivado a (área)", "deriv_persona": "Derivado a (persona)", "descripcion": "Descripción", "inicio": "Fecha inicio",
            "fin": "Fecha fin", "veces": "Veces", "respuesta": "Respuesta", "fb_nota": "Satisfacción", "fb_comentario": "Comentario"}
    df = pd.DataFrame([{**{t: f[k] for k, t in cols.items()}, "Tardanza (días)": round(f["tardanza_seg"] / 86400, 2),
                        "Vencido": "Sí" if f["vencido"] else ""} for f in filas], columns=list(cols.values()) + ["Tardanza (días)", "Vencido"])
    A(u, "atencion.tickets.exportar", None, "ticket", None, filas=len(df))
    return _descarga(logic.df_a_xlsx(df, "Tickets"), "Atencion_al_socio_tickets.xlsx")


@app.get("/api/atencion/tickets/{tid}")
def as_ticket(tid: int, u=Auth):
    return atencion.detalle_ticket(tid)


@app.post("/api/atencion/tickets")
async def as_ticket_alta(request: Request, u=Gestor):
    d, archivos = await _campos_y_archivos(request)
    r = atencion.crear_ticket(d, u["usuario"], archivos)
    A(u, "atencion.ticket.reiteracion" if r["reiteracion"] else "atencion.ticket.alta", None, "ticket", r["numero"],
      tipo=d.get("tipo"), cuenta=d.get("cuenta"), categoria=d.get("categoria"), origen=d.get("origen"), adjuntos=r["adjuntos"])
    return r


@app.put("/api/atencion/tickets/{tid}")
async def as_ticket_modificar(tid: int, request: Request, u=Gestor):
    r = atencion.modificar_ticket(tid, await request.json(), u["usuario"])
    A(u, "atencion.ticket.modificar", None, "ticket", r["numero"], cambios=r["cambios"])
    return r


@app.post("/api/atencion/tickets/{tid}/derivar")
async def as_ticket_derivar(tid: int, request: Request, u=Gestor):
    r = atencion.derivar(tid, await request.json(), u["usuario"], _base_url(request))
    if "area" in r:       # la derivación a una persona es una tarea suya en Seguimiento de tareas
        r["tarea"] = tareas.por_derivacion(db.q1("SELECT * FROM as_tickets WHERE id=?", (tid,)), r["area"], r["persona"], u["usuario"], r["aviso"] == "enviado")
        r["sin_usuario"] = bool(r["persona"]) and not r["tarea"]
    A(u, "atencion.ticket.derivar", None, "ticket", r["numero"], **{k: v for k, v in r.items() if k != "numero"})
    return r


@app.post("/api/atencion/tickets/{tid}/acciones")
async def as_ticket_accion(tid: int, request: Request, u=Gestor):
    texto, archivos = await _texto_y_archivos(request)
    r = atencion.registrar_accion(tid, texto, u["usuario"], archivos)
    A(u, "atencion.ticket.accion", None, "ticket", r["numero"], texto=str(texto or "")[:300], adjuntos=r["adjuntos"])
    return r


async def _texto_y_archivos(request: Request):
    d, archivos = await _campos_y_archivos(request)
    return d.get("texto"), archivos


async def _campos_y_archivos(request: Request):
    """Lee un envío que puede traer archivos: JSON (solo datos) o formulario. Corta antes de leer si el envío es demasiado grande."""
    if "application/json" in request.headers.get("content-type", ""):
        d = await request.json()
        if not isinstance(d, dict):
            raise HTTPException(400, "Datos inválidos.")
        return d, []
    tope = atencion.ADJ_MAX_POR_ACCION * atencion.MAX_EVIDENCIA + 1024 * 1024
    try:
        largo = int(request.headers.get("content-length", ""))
    except ValueError:
        raise HTTPException(411, "Falta el tamaño del envío.") from None
    if largo > tope:
        raise HTTPException(413, "Los archivos superan el tamaño permitido (5 MB cada uno).")
    form = await request.form(max_files=atencion.ADJ_MAX_POR_ACCION + 1, max_fields=12)
    archivos = []
    for a in form.getlist("archivos"):
        if hasattr(a, "filename") and a.filename:
            archivos.append((a.filename, await a.read(atencion.MAX_EVIDENCIA + 1)))
    return {k: v for k, v in form.items() if isinstance(v, str)}, archivos


@app.get("/api/atencion/adjuntos/{aid}")
def as_adjunto(aid: int, u=Auth):
    r = atencion.ruta_adjunto(aid)
    if not r:
        raise HTTPException(404, "Ese archivo no existe.")
    ruta, nombre, numero = r
    A(u, "atencion.adjunto.descargar", None, "ticket", numero, archivo=nombre)
    return FileResponse(ruta, media_type="application/octet-stream", filename=nombre,
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.put("/api/atencion/acciones/{aid}")
async def as_accion_editar(aid: int, request: Request, u=Gestor):
    d = await request.json()
    r = atencion.editar_accion(aid, d.get("texto"), u["usuario"])
    A(u, "atencion.ticket.accion_modificada", None, "ticket", r["numero"], antes=r["antes"][:300], ahora=str(d.get("texto", ""))[:300])
    return r


@app.post("/api/atencion/tickets/{tid}/cerrar")
async def as_ticket_cerrar(tid: int, request: Request, respuesta: str = Form(""), confirmado: str = Form(""),
                           evidencia: UploadFile = File(None), enviar: str = Form(""), enviar_evidencia: str = Form(""), u=Gestor):
    if not re.fullmatch(r"(\d{1,9}(,\d{1,9}){0,19})?", enviar):
        raise HTTPException(400, "Selección de archivos inválida.")
    contenido = b""
    if evidencia is not None:
        contenido = await evidencia.read(atencion.MAX_EVIDENCIA + 1)
    r = atencion.cerrar_ticket(tid, respuesta, confirmado == "si", evidencia.filename if evidencia is not None else "", contenido,
                               u["usuario"], _base_url(request), [int(x) for x in enviar.split(",") if x], enviar_evidencia == "si")
    tareas.ticket_cerrado(tid, u["usuario"])
    A(u, "atencion.ticket.cerrar", None, "ticket", r["numero"], evidencia=(evidencia.filename or "")[:120] if evidencia is not None else "", mail_al_profesional=r["mail"],
      archivos_al_profesional=r["enviados"])
    return r


@app.get("/api/atencion/tickets/{tid}/evidencia")
def as_ticket_evidencia(tid: int, u=Auth):
    r = atencion.ruta_evidencia(tid)
    if not r:
        raise HTTPException(404, "Ese ticket no tiene evidencia.")
    ruta, nombre, numero = r
    A(u, "atencion.evidencia.descargar", None, "ticket", numero)
    return FileResponse(ruta, media_type="application/octet-stream", filename=nombre,
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/api/atencion/avisos")
def as_avisos(u=Auth):
    return {"filas": atencion.listar_avisos()}


@app.post("/api/atencion/avisos")
async def as_aviso_alta(request: Request, u=Gestor):
    r = atencion.crear_aviso(await request.json(), u["usuario"])
    A(u, "atencion.aviso.alta", None, "aviso", r["numero"], **{k: v for k, v in r.items() if k != "numero"})
    return r


@app.post("/api/atencion/avisos/{aid}/finalizar")
def as_aviso_fin(aid: int, u=Gestor):
    r = atencion.finalizar_aviso(aid, u["usuario"])
    A(u, "atencion.aviso.finalizar", None, "aviso", r["numero"], tipo=r["tipo"])
    return r


@app.post("/api/atencion/avisos/{aid}/notificar")
async def as_aviso_notif(aid: int, request: Request, u=Gestor):
    r = atencion.notificar("aviso", aid, (await request.json()).get("mail"), u["usuario"])
    A(u, "atencion.aviso.notificar", None, "aviso", r["numero"], mail=r["mail"])
    return r


@app.post("/api/atencion/devoluciones/{did}/notificar")
async def as_dev_notif(did: int, request: Request, u=Gestor):
    r = atencion.notificar("devolucion", did, (await request.json()).get("mail"), u["usuario"])
    A(u, "atencion.devolucion.notificar", None, "devolucion", r["numero"], mail=r["mail"])
    return r


@app.get("/api/atencion/devoluciones")
def as_devoluciones(u=Auth):
    return {"filas": atencion.listar_devoluciones()}


@app.post("/api/atencion/devoluciones")
async def as_dev_alta(request: Request, u=Gestor):
    r = atencion.crear_devolucion(await request.json(), u["usuario"])
    A(u, "atencion.devolucion.alta", None, "devolucion", r["numero"], **{k: v for k, v in r.items() if k != "numero"})
    return r


@app.post("/api/atencion/devoluciones/{did}/gestiones")
async def as_dev_gestion(did: int, request: Request, u=Gestor):
    d = await request.json()
    r = atencion.agregar_gestion(did, d.get("texto"), u["usuario"])
    A(u, "atencion.devolucion.gestion", None, "devolucion", r["numero"], texto=str(d.get("texto", ""))[:300])
    return r


@app.post("/api/atencion/devoluciones/retiro")
async def as_dev_retiro(request: Request, u=Gestor):
    d = await request.json()
    ids = d.get("ids")
    if not isinstance(ids, list):
        raise HTTPException(400, "Selección de devoluciones inválida.")
    r = atencion.registrar_retiro(ids, d.get("fecha"), d.get("nombre"), d.get("mail"), u["usuario"])
    for numero in r["numeros"]:
        A(u, "atencion.devolucion.cerrar", None, "devolucion", numero, retiro=r["retiro"], retira=r["retira_nombre"], mail=r["retira_mail"],
          junto_con=len(r["numeros"]) - 1)
    return r


@app.get("/api/atencion/config")
def as_config(u=Gestor):
    return atencion.config()


@app.post("/api/atencion/config/{que}")
async def as_config_guardar(que: str, request: Request, u=Gestor):
    d = await request.json()
    if que == "persona":
        r = atencion.guardar_persona(d)
    elif que == "categoria":
        r = atencion.guardar_categoria(d)
    elif que == "area":
        r = atencion.guardar_area(d.get("nombre"))
    elif que == "feriado":
        r = atencion.guardar_feriado(d.get("fecha"), d.get("nombre"), bool(d.get("quitar")))
    elif que == "jefatura":
        r = atencion.guardar_jefatura(d.get("mail"))
    else:
        raise HTTPException(404, "Configuración inexistente.")
    A(u, "atencion.config." + que, None, "config", None, **r)
    return r


@app.post("/api/atencion/importar/{que}")
async def as_importar(que: str, archivo: UploadFile = File(...), u=Gestor):
    contenido = await _excel(archivo)
    if que == "profesionales":
        r = atencion.importar_profesionales(contenido)
    elif que == "personas":
        r = atencion.importar_personas(contenido)
    else:
        raise HTTPException(404, "Importación inexistente.")
    A(u, "atencion.importar." + que, None, "config", None, archivo=(archivo.filename or "")[:120],
      **{k: (len(v) if isinstance(v, list) else v) for k, v in r.items()})
    return r


@app.post("/api/atencion/mail-prueba")
async def as_mail_prueba(request: Request, u=Gestor):
    d = await request.json()
    r = await asyncio.to_thread(atencion.mail_de_prueba, d.get("para"))
    A(u, "atencion.mail.prueba", None, "config", None, para=r["para"], enviado=r["enviado"])
    return r


@app.post("/api/atencion/tickets/{tid}/reenviar")
def as_ticket_reenviar(tid: int, request: Request, u=Gestor):
    r = atencion.reenviar_cierre(tid, u["usuario"], _base_url(request))
    A(u, "atencion.ticket.reenviar_mail", None, "ticket", r["numero"])
    return r


@app.get("/api/atencion/mails")
def as_mails(u=Admin):
    return {"filas": atencion.listar_mails()}


# Padrón de profesionales de Atención al socio
@app.get("/api/atencion/profesionales")
def as_profesionales(q: str = "", u=Auth):
    return {"filas": atencion.listar_profesionales(q), "arca": arca.configurado()}


@app.get("/api/atencion/profesionales/exportar")
def as_profesionales_exportar(u=Auth):
    cols = {"cuenta": "Cuenta", "nombre": "Nombre", "perfil": "Perfil", "mail": "Email", "telefono": "Telefono", "cuit": "CUIT",
            "resp_fiscal": "Responsabilidad Fiscal", "cat_monotributo": "Categoría monotributo", "arca_estado": "Estado en ARCA",
            "arca_fecha": "Consultado en ARCA", "especialidad": "Especialidad", "arancel": "Arancel"}
    df = pd.DataFrame([{t: f[k] for k, t in cols.items()} for f in atencion.listar_profesionales()], columns=list(cols.values()))
    A(u, "atencion.padron.exportar", None, "profesional", None, filas=len(df))
    return _descarga(logic.df_a_xlsx(df, "Profesionales"), "Padron_de_profesionales.xlsx")


@app.post("/api/atencion/profesionales")
async def as_profesional_alta(request: Request, u=Gestor):
    r = atencion.guardar_profesional(None, await request.json())
    A(u, "atencion.padron.alta", None, "profesional", r["cuenta"], nombre=r["nombre"])
    return r


@app.put("/api/atencion/profesionales/{pid}")
async def as_profesional_modificar(pid: int, request: Request, u=Gestor):
    r = atencion.guardar_profesional(pid, await request.json())
    A(u, "atencion.padron.modificar", None, "profesional", r["cuenta"], nombre=r["nombre"], cambios=r["cambios"])
    return r


def _run_arca_atencion(quien):
    """Consulta en ARCA a cada profesional con CUIT y guarda responsabilidad fiscal, categoría de monotributo y estado de la clave."""
    job = ARCA_JOBS["ATENCION"]
    try:
        profs = [p for p in atencion.listar_profesionales()]
        con_cuit = [p for p in profs if len(re.sub(r"\D", "", p["cuit"] or "")) == 11]
        job["sin_cuit"], job["total"] = len(profs) - len(con_cuit), len(con_cuit)
        fallas_seguidas = 0
        for p in con_cuit:
            try:
                r = arca.consultar(p["cuit"])
                fallas_seguidas = 0
            except arca.ArcaError as e:
                job["errores"].append({"cuit": p["cuit"], "profesional": p["nombre"], "motivo": str(e)})
                fallas_seguidas = 0 if e.estado == 404 else fallas_seguidas + 1
                if fallas_seguidas >= 5:      # Arcanum caído o clave mala: no tiene sentido seguir
                    raise ValueError(f"Se interrumpió: {e}")
                job["hechos"] += 1
                continue
            if not r["resp_fiscal"]:
                job["sin_datos"].append({"cuit": p["cuit"], "profesional": p["nombre"],
                                         "motivo": r["observacion"] or "la constancia no informa la condición frente al IVA"})
            cambio = atencion.aplicar_arca(p["id"], r)
            if cambio:
                job["cambios"].append({"cuit": p["cuit"], **cambio})
            job["hechos"] += 1
        job["estado"] = "terminado"
    except Exception as e:
        job["estado"], job["error"] = "error", str(e)
    auditar(quien["usuario"], quien["ip"], "atencion.padron.actualizar_arca", None, "padron", None,
            {"estado": job["estado"], "error": job["error"], "consultados": job["hechos"], "de": job["total"],
             "modificados": len(job["cambios"]), "sin_datos": len(job["sin_datos"]), "errores": len(job["errores"]),
             "backup_previo": job["backup"], "cambios": job["cambios"][:400]})


@app.post("/api/atencion/profesionales/arca")
def as_profesionales_arca(u=Gestor):
    if not arca.configurado():
        raise ValueError("La conexión con ARCA no está configurada. El administrador debe cargar ARCANUM_URL, "
                         "ARCANUM_API_KEY y ARCANUM_CUIT en las variables de entorno del servicio.")
    if any(j["estado"] == "corriendo" for j in ARCA_JOBS.values()):
        raise ValueError("Ya hay una actualización desde ARCA en curso. Esperá a que termine.")
    b = seguridad.crear_backup()
    ARCA_JOBS["ATENCION"] = {"os": "ATENCION", "estado": "corriendo", "error": None, "total": 0, "hechos": 0, "sin_cuit": 0,
                             "cambios": [], "sin_datos": [], "errores": [], "backup": b["nombre"]}
    threading.Thread(target=_run_arca_atencion, args=(u,), daemon=True).start()
    return {"ok": True}


@app.get("/api/atencion/profesionales/arca")
def as_profesionales_arca_estado(u=Auth):
    j = ARCA_JOBS.get("ATENCION")
    if not j:
        return {"job": None}
    return {"job": {**{k: j[k] for k in ("estado", "error", "total", "hechos", "sin_cuit")},
                    "cambios": j["cambios"][:300], "n_cambios": len(j["cambios"]),
                    "sin_datos": j["sin_datos"][:100], "n_sin_datos": len(j["sin_datos"]),
                    "errores": j["errores"][:100], "n_errores": len(j["errores"])}}


@app.post("/api/atencion/profesionales/{pid}/arca")
def as_profesional_arca(pid: int, u=Gestor):
    """Consulta a un solo profesional en ARCA y guarda sus datos fiscales."""
    p = db.q1("SELECT cuenta, cuit FROM as_profesionales WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404, "Profesional inexistente.")
    r = arca.consultar(p["cuit"])
    cambio = atencion.aplicar_arca(pid, r)
    A(u, "atencion.padron.consultar_arca", None, "profesional", p["cuenta"], resp_fiscal=r["resp_fiscal"], estado=r["estado"], cambio=cambio)
    return {**r, "cambio": cambio}


@app.post("/api/atencion/tickets/{tid}/novedades/leer")
def as_novedades_leer(tid: int, u=Gestor):
    return atencion.novedades_leidas(tid, u["usuario"])


# ───────────────────────── Facturación a profesionales ─────────────────────────
# La usan el administrador y los operadores de facturación (el operador de Atención al socio no entra: lo corta usuario_actual).

@app.get("/api/factprof/config")
def fp_config(u=Auth):
    return factprof.config()


@app.put("/api/factprof/config")
async def fp_config_guardar(request: Request, u=Auth):
    r = factprof.guardar_config(await request.json())
    A(u, "factprof.config", None, "config", None, **r)
    return factprof.config()


@app.get("/api/factprof/resumen")
def fp_resumen(u=Auth):
    return factprof.resumen()



# ───────────── Seguimiento de tareas ─────────────

@app.get("/api/tareas/yo")
def ta_yo(u=Auth):
    return tareas.yo(u)


@app.get("/api/tareas/panel")
def ta_panel(area: str = "", mes: str = "", u=Auth):
    return tareas.panel(u, area, mes)


@app.get("/api/tareas/mias")
def ta_mias(estado: str = "pendientes", u=Auth):
    return tareas.mias(u, estado)


@app.get("/api/tareas/gestion")
def ta_gestion(area: str = "", mes: str = "", u=Auth):
    return tareas.gestion(u, area, mes)


@app.get("/api/tareas/persona")
def ta_persona(usuario: str, estado: str = "pendientes", u=Auth):
    return tareas.de_persona(u, usuario, estado)


@app.post("/api/tareas/tarea")
async def ta_alta(request: Request, u=Auth):
    r = tareas.crear(await request.json(), u)
    A(u, "tareas.alta", None, "tarea", r["numero"], asignado=r["asignado"], tope=r["tope"])
    tareas.avisar()
    return r


@app.get("/api/tareas/tarea/{tid}")
def ta_detalle(tid: int, u=Auth):
    return tareas.detalle(tid, u)


@app.post("/api/tareas/tarea/{tid}/avance")
async def ta_avance(tid: int, request: Request, u=Auth):
    r = tareas.avance(tid, await request.json(), u)
    A(u, "tareas.finalizar" if r.get("finalizada") else "tareas.avance", None, "tarea", r["numero"], **{k: v for k, v in r.items() if k in ("paso", "desvio", "estrellas")})
    return r


@app.post("/api/tareas/tarea/{tid}/finalizar")
async def ta_finalizar(tid: int, request: Request, u=Auth):
    r = tareas.finalizar(tid, await request.json(), u)
    A(u, "tareas.finalizar", None, "tarea", r["numero"], desvio=r["desvio"], estrellas=r["estrellas"])
    if r.get("ticket_id"):
        r["ticket"] = atencion.respuesta_de_tarea(r.pop("ticket_id"), r.pop("persona"), r.pop("respuesta"))
    return r


@app.post("/api/tareas/tarea/{tid}/solicitar")
async def ta_solicitar(tid: int, request: Request, u=Auth):
    r = tareas.solicitar(tid, await request.json(), u)
    A(u, "tareas.solicitud", None, "tarea", r["numero"], tipo=r["tipo"])
    return r


@app.post("/api/tareas/solicitud/{sid}/resolver")
async def ta_resolver(sid: int, request: Request, u=Auth):
    r = tareas.resolver(sid, await request.json(), u)
    A(u, "tareas.solicitud.respuesta", None, "tarea", r["numero"], **{k: v for k, v in r.items() if k not in ("id", "numero")})
    tareas.avisar()
    return r


@app.post("/api/tareas/tarea/{tid}/jefe")
async def ta_jefe(tid: int, request: Request, u=Auth):
    r = tareas.accion_jefe(tid, await request.json(), u)
    A(u, "tareas." + r["accion"], None, "tarea", r["numero"], **{k: v for k, v in r.items() if k not in ("id", "numero", "accion")})
    tareas.avisar()
    return r


# ───────────────────────── Atención al socio · Recepción de facturación mensual ─────────────────────────
@app.get("/api/atencion/recepcion")
def rec_periodos(u=Auth):
    return recepcion.periodos()


@app.post("/api/atencion/recepcion/periodos")
async def rec_abrir(request: Request, u=Gestor):
    r = recepcion.abrir(await request.json(), u["usuario"])
    A(u, "atencion.recepcion.periodo", None, "periodo", r["nombre"], limite=r["limite"])
    return r


@app.get("/api/atencion/recepcion/periodos/{pid}")
def rec_ver(pid: int, u=Auth):
    return recepcion.ver(pid)


@app.put("/api/atencion/recepcion/periodos/{pid}")
async def rec_modificar(pid: int, request: Request, u=Gestor):
    r = recepcion.modificar(pid, await request.json(), u["usuario"])
    A(u, "atencion.recepcion.periodo_modificar", None, "periodo", r["nombre"], limite=r["limite"], cerrado=r["cerrado"])
    return r


@app.post("/api/atencion/recepcion/periodos/{pid}/entregas")
async def rec_registrar(pid: int, request: Request, u=Gestor):
    r = recepcion.registrar(pid, await request.json(), u["usuario"])
    A(u, "atencion.recepcion.entrega", None, "periodo", r["periodo"], profesionales=r["profesionales"], obras=r["obras"], por_tercero=bool(r["tercero"]), fuera_de_termino=r["fuera_de_termino"])
    return r


@app.post("/api/atencion/recepcion/entregas/{eid}/anular")
async def rec_anular(eid: int, request: Request, u=Gestor):
    r = recepcion.anular(eid, await request.json(), u["usuario"])
    A(u, "atencion.recepcion.anular", None, "entrega", eid, profesional=r["profesional"])
    return r


# ───────────────────────── Ayuda ─────────────────────────
@app.get("/api/ayuda/todo")
def ay_todo(u=Auth):
    return ayuda.ver(u)


@app.post("/api/ayuda/voto")
async def ay_voto(request: Request, u=Auth):
    d = await request.json()
    return ayuda.votar(u, int(d.get("faq_id") or 0), bool(d.get("util")))


@app.post("/api/ayuda/consulta")
async def ay_consulta(request: Request, u=Auth):
    r = ayuda.consultar(u, await request.json())
    A(u, "ayuda.consulta", None, "consulta", r["id"], seccion=r["seccion"])
    return r


@app.get("/api/ayuda/video/{vid}")
def ay_video(vid: int, u=Auth):
    return FileResponse(ayuda.ruta_video(vid, u), media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/ayuda/admin")
def ay_admin(u=Admin):
    return ayuda.administrar()


@app.post("/api/ayuda/admin/faq")
async def ay_faq_alta(request: Request, u=Admin):
    r = ayuda.guardar_faq(await request.json(), u)
    A(u, "ayuda.faq_alta", None, "faq", r["id"], seccion=r["seccion"])
    return r


@app.put("/api/ayuda/admin/faq/{fid}")
async def ay_faq_editar(fid: int, request: Request, u=Admin):
    r = ayuda.guardar_faq(await request.json(), u, fid)
    A(u, "ayuda.faq_editar", None, "faq", fid)
    return r


@app.delete("/api/ayuda/admin/faq/{fid}")
def ay_faq_baja(fid: int, u=Admin):
    r = ayuda.borrar_faq(fid)
    A(u, "ayuda.faq_baja", None, "faq", fid)
    return r


@app.post("/api/ayuda/admin/consulta/{cid}/responder")
async def ay_responder(cid: int, request: Request, u=Admin):
    r = ayuda.responder(cid, await request.json(), u)
    A(u, "ayuda.responder", None, "consulta", cid, para=r["usuario"], publicada=bool(r["faq_id"]))
    return r


@app.post("/api/ayuda/admin/video")
async def ay_video_alta(request: Request, u=Admin):
    try:
        largo = int(request.headers.get("content-length", ""))
    except ValueError:
        raise HTTPException(411, "Falta el tamaño del envío.") from None
    tope = f"El video supera los {ayuda.MAX_VIDEO // 1048576} MB. Grabalo en 1280×720 o dividilo en dos."
    if largo > ayuda.MAX_VIDEO + 1024 * 1024:        # se corta antes de recibir el archivo
        raise HTTPException(413, tope)
    form = await request.form(max_files=1, max_fields=6)
    archivo = form.get("archivo")
    if not hasattr(archivo, "filename") or not archivo.filename:
        raise ValueError("Elegí el archivo del video.")
    nombre, ruta = ayuda.nuevo_archivo()
    tam = 0
    try:
        with open(ruta, "wb") as f:
            while True:
                parte = await archivo.read(1024 * 1024)
                if not parte:
                    break
                if not tam and parte[4:8] != b"ftyp":           # firma de un MP4
                    raise ValueError("El archivo no es un video MP4. Exportalo en MP4 y volvé a subirlo.")
                tam += len(parte)
                if tam > ayuda.MAX_VIDEO:
                    raise ValueError(tope)
                f.write(parte)
        if not tam:
            raise ValueError("El archivo está vacío.")
    except Exception:
        ayuda.descartar(nombre)
        raise
    r = ayuda.alta_video({k: v for k, v in form.items() if isinstance(v, str)}, nombre, tam, u)
    A(u, "ayuda.video_alta", None, "video", r["id"], titulo=r["titulo"], seccion=r["seccion"], mb=r["mb"])
    return r


@app.put("/api/ayuda/admin/video/{vid}")
async def ay_video_editar(vid: int, request: Request, u=Admin):
    r = ayuda.editar_video(vid, await request.json())
    A(u, "ayuda.video_editar", None, "video", vid)
    return r


@app.delete("/api/ayuda/admin/video/{vid}")
def ay_video_baja(vid: int, u=Admin):
    r = ayuda.borrar_video(vid)
    A(u, "ayuda.video_baja", None, "video", vid, titulo=r["titulo"])
    return r


@app.post("/api/tareas/prioridades")
async def ta_prioridades(request: Request, u=Auth):
    d = await request.json()
    r = tareas.ordenar(u, str(d.get("usuario") or ""), d.get("orden"))
    if r["cambio"]:
        A(u, "tareas.prioridades", None, "usuario", r["usuario"], tareas=r["tareas"])
    return r


@app.get("/api/tareas/esquema")
def ta_esquema(u=Auth):
    tareas._puede_esquema(u)
    return tareas.esquema()


@app.post("/api/tareas/esquema/{fid}")
async def ta_esquema_guardar(fid: int, request: Request, u=Auth):
    r = tareas.guardar_esquema(fid, await request.json(), u)
    A(u, "tareas.esquema", None, "financiador", fid, **{k: v for k, v in r.items() if k != "id"})
    return r


@app.get("/api/tareas/config")
def ta_config(u=Admin):
    return tareas.config()


@app.post("/api/tareas/config/miembro")
async def ta_miembro(request: Request, u=Admin):
    r = tareas.guardar_miembro(await request.json())
    A(u, "tareas.miembro", None, "usuario", r["usuario"], **{k: v for k, v in r.items() if k != "usuario"})
    return r


@app.get("/api/factprof/panel")
def fp_panel(dias: int = 1, seccion: str = "", u=Auth):
    return factprof.panel(dias, seccion)


@app.get("/api/factprof/facturas")
def fp_facturas(seccion: str, u=Auth):
    return {"filas": factprof.listar_facturas(seccion)}


@app.post("/api/factprof/facturas")
async def fp_factura_alta(request: Request, u=Auth):
    d = await request.json()
    r = factprof.guardar_factura(d.get("seccion"), d, factprof.leer_composicion(d.get("composicion")), u["usuario"])
    if r["duplicada"]:
        raise ValueError(f"La factura {r['numero']} ya está cargada en esa sección.")
    A(u, "factprof.factura.alta", None, "factura", r["numero"], seccion=str(d.get("seccion")), filas=r["filas"], total=r["total_cobrar"], cuadra=r["cuadra"])
    return r


@app.get("/api/factprof/facturas/{fid}")
def fp_factura(fid: int, u=Auth):
    d = factprof.detalle_factura(fid)
    en_nc = {r["item_id"]: r["estado"] for r in db.q("SELECT item_id, estado FROM fp_nc WHERE factura_id=?", (fid,))}
    medife = d["factura"]["seccion"] == "MEDIFE"
    sugerido = factprof.vto_fce() if medife else ""
    for i in d["items"]:
        i["nc"] = en_nc.get(i["id"], "")
        i["pide_vto"], i["vto_sugerido"] = medife, (i.get("vto_fce") or sugerido) if medife else ""
    return d


@app.delete("/api/factprof/facturas/{fid}")
def fp_factura_baja(fid: int, u=Auth):
    r = factprof.eliminar_factura(fid, u["usuario"])
    A(u, "factprof.factura.eliminar", None, "factura", r["numero"], seccion=r["seccion"])
    return r


def _run_relevar(jid, seccion, usuario, clave, quien, mes="", automatica=False):
    job = JOBS[jid]
    mes = mes or f"{datetime.now():%Y-%m}"

    def prog(texto, pct):
        job["progreso"] = (texto, float(pct))
        job["log"].append(f"{datetime.now():%H:%M:%S} {texto}")

    try:
        with _bot_lock:   # una sola sesión de EVWEB a la vez
            rehacer = factprof.para_rehacer(seccion)
            ya = ({f["numero"] for f in factprof.listar_facturas(seccion)} - set(rehacer)) | factprof.descartadas(seccion)
            res = evweb_facturas.relevar(usuario, clave, factprof.SECCIONES[seccion]["claves"], ya, prog, factprof.DIR_DIAG, HEADLESS,
                                         codigo=factprof.SECCIONES[seccion]["codigo"], mes=mes, exige=factprof.SECCIONES[seccion].get("exige", ()),
                                         cancelado=lambda: bool(job.get("cancelar")))
        nuevas, no_cuadran = [], []
        for f in res["facturas"]:
            filas = [{"profesional": x["profesional"][:160], "matricula": x["matricula"].upper()[:20], "resp_fiscal": x["resp_fiscal"][:80],
                      **{k: factprof.importe(x[k]) for k in ("exento", "gravado", "iva", "debitado", "total")}} for x in f["filas"]]
            try:
                if f["numero"] in rehacer:      # estaba incompleta: se reemplaza por la lectura nueva
                    if abs(sum(x["total"] for x in filas) - factprof.importe(f["total_cobrar"])) >= 0.05 and len(filas) <= 10:
                        continue                # la lectura nueva tampoco está completa: se deja la que estaba
                    factprof.eliminar_factura(rehacer[f["numero"]], quien["usuario"], descartar=False)
                g = factprof.guardar_factura(seccion, f, filas, quien["usuario"], "bot")
            except ValueError as e:      # una factura que no se puede guardar no frena a las demás
                res["avisos"].append(f"Factura {f.get('numero')}: {e}")
                continue
            if not g["duplicada"]:
                nuevas.append(g["numero"])
                if not g["cuadra"]:
                    no_cuadran.append(g["numero"])
        job["avisos"] = res["avisos"] + ([f"La suma de la composición no coincide con el total a cobrar en: {', '.join(no_cuadran)}"] if no_cuadran else [])
        job["resultado"] = {"nuevas": nuevas, "diagnostico": res["diagnostico"]}
        auditar(quien["usuario"], quien["ip"], "factprof.relevar_fin", None, "seccion", seccion,
                {"nuevas": nuevas, "error": res["error"], "avisos": job["avisos"], "diagnostico": res["diagnostico"]})
        if res["error"]:
            job["error"], job["estado"] = res["error"], "error"
        else:
            job["estado"] = "listo"
            prog("Relevamiento detenido" if res.get("detenido") else "Relevamiento finalizado", 1.0)
        factprof.registrar_auto(seccion, ("No terminó: " + res["error"]) if res["error"] else
                                (f"Facturas nuevas: {', '.join(nuevas)}" if nuevas else "Sin facturas nuevas"), automatica, job["avisos"], res["diagnostico"])
        if automatica and res["error"] and "Login fallido" in res["error"]:      # no insiste con una contraseña que EVWEB rechaza
            factprof.pausar_auto("EVWEB rechazó el usuario o la contraseña guardados. Volvé a cargarlos en Configuración.")
    except Exception as e:
        factprof.registrar_auto(seccion, f"No terminó: {e}", automatica)
        job["error"] = f"{e}"
        job["log"].append(traceback.format_exc())
        auditar(quien["usuario"], quien["ip"], "factprof.relevar_error", None, "seccion", seccion, {"error": str(e)})
        job["estado"] = "error"


def _run_seros(jid, usuario, clave, quien, desde="", automatica=False):
    job = JOBS[jid]
    desde = desde or f"{datetime.now():%Y-%m}"

    def prog(texto, pct):
        job["progreso"] = (texto, float(pct))
        job["log"].append(f"{datetime.now():%H:%M:%S} {texto}")

    parcial = []
    try:
        with _bot_lock:   # un solo navegador automático a la vez
            res = seros_bot.relevar(usuario, clave, desde, prog, factprof.DIR_DIAG, HEADLESS, cancelado=lambda: bool(job.get("cancelar")),
                                    al_encontrar=lambda filas: parcial.extend(factprof.agregar_seros(filas, quien["usuario"])["nuevas"]))
        g = factprof.agregar_seros(res["filas"], quien["usuario"])       # lo que llegó a leer se guarda aunque se haya cortado
        job["avisos"] = res["avisos"] + [f"Pagos sin comprobante desde {desde[5:]}/{desde[:4]}: {len(res['filas'])}"] + \
            ([f"{g['sin_padron']} profesional(es) no están en el Padrón por CUIT: no van a tener mail para la solicitud."] if g["sin_padron"] else [])
        g["nuevas"] = sorted({x.split(" (")[0] for x in parcial + g["nuevas"]})
        job["resultado"] = {"nuevas": g["nuevas"], "diagnostico": res["diagnostico"]}
        auditar(quien["usuario"], quien["ip"], "factprof.relevar_fin", None, "seccion", "SEROS",
                {"nuevas": g["nuevas"], "error": res["error"], "avisos": job["avisos"], "diagnostico": res["diagnostico"]})
        factprof.registrar_auto("SEROS", ("No terminó: " + res["error"]) if res["error"] else
                                (f"Agregados: {', '.join(g['nuevas'])}" if g["nuevas"] else "Sin pagos nuevos sin comprobante"), automatica, job["avisos"], res["diagnostico"])
        if res["error"]:
            job["error"], job["estado"] = res["error"], "error"
            if automatica and "Login fallido" in res["error"]:
                factprof.pausar_auto("La extranet de SEROS rechazó el usuario o la contraseña guardados. Volvé a cargarlos en Configuración.", "seros")
        else:
            job["estado"] = "listo"
            prog("Relevamiento detenido" if res.get("detenido") else "Relevamiento finalizado", 1.0)
    except Exception as e:
        factprof.registrar_auto("SEROS", f"No terminó: {e}", automatica)
        job["error"] = f"{e}"
        job["log"].append(traceback.format_exc())
        auditar(quien["usuario"], quien["ip"], "factprof.relevar_error", None, "seccion", "SEROS", {"error": str(e)})
        job["estado"] = "error"


@app.post("/api/factprof/relevar")
async def fp_relevar(request: Request, u=Auth):
    d = await request.json()
    seccion = factprof._sec(d.get("seccion"))
    sistema = "seros" if seccion == "SEROS" else "evweb"
    mes = str(d.get("mes") or "")
    if mes and not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", mes):
        raise ValueError("El mes no es válido.")
    if not d.get("usuario") and not d.get("clave"):
        guardadas = factprof.credenciales_evweb(sistema)
        if guardadas:
            d["usuario"], d["clave"] = guardadas
    if not d.get("usuario") or not d.get("clave"):
        raise ValueError(f"Ingresá usuario y contraseña de {factprof.SISTEMAS[sistema]}.")
    if any(j["estado"] == "corriendo" for j in JOBS.values()):
        raise ValueError("Ya hay una extracción o un relevamiento en curso. Esperá a que termine.")
    jid = uuid.uuid4().hex
    JOBS[jid] = {"id": jid, "os": "FP:" + seccion, "estado": "corriendo", "progreso": ("Iniciando…", 0.02), "log": [], "avisos": [], "error": None,
                 "resultado": None, "tramos": []}
    A(u, "factprof.relevar_inicio", None, "seccion", seccion, sitio="extranet del ISSyS" if seccion == "SEROS" else "EVWEB", usuario=str(d["usuario"])[:60])
    if seccion == "SEROS":
        threading.Thread(target=_run_seros, args=(jid, str(d["usuario"]), str(d["clave"]), u, mes), daemon=True).start()
        return {"job": jid}
    threading.Thread(target=_run_relevar, args=(jid, seccion, str(d["usuario"]), str(d["clave"]), u, mes), daemon=True).start()
    return {"job": jid}


@app.post("/api/factprof/vaciar")
async def fp_vaciar(request: Request, u=Admin):
    d = await request.json()
    seccion = factprof._sec(d.get("seccion"))
    if str(d.get("confirmacion") or "").strip().upper() != "ELIMINAR":
        raise HTTPException(400, "Escribí ELIMINAR para confirmar.")
    if any(j.get("estado") == "corriendo" and str(j.get("os", "")).startswith("FP:") for j in JOBS.values()):
        raise HTTPException(400, "Hay un relevamiento en curso: esperá a que termine o detenelo antes de eliminar.")
    r = factprof.vaciar(seccion, u["usuario"])
    A(u, "factprof.vaciar", None, "seccion", seccion, **r)
    return r


@app.post("/api/factprof/descartadas/restaurar")
async def fp_descartadas_restaurar(request: Request, u=Auth):
    seccion = factprof._sec((await request.json()).get("seccion"))
    r = factprof.restaurar_descartadas(seccion)
    A(u, "factprof.descartadas.restaurar", None, "seccion", seccion, **r)
    return r


def _fp_sistema(d):
    s = str((d or {}).get("sistema") or "evweb")
    if s not in factprof.SISTEMAS:
        raise ValueError("Sistema inválido.")
    return s


@app.put("/api/factprof/evweb")
async def fp_evweb_guardar(request: Request, u=Admin):
    d = await request.json()
    sistema = _fp_sistema(d)
    r = factprof.guardar_evweb(d.get("usuario"), d.get("clave"), sistema)
    A(u, "factprof.acceso.guardar", None, "config", sistema, usuario=r["usuario"])      # la contraseña no va a la auditoría
    return factprof.config()


@app.delete("/api/factprof/evweb")
def fp_evweb_borrar(sistema: str = "evweb", u=Admin):
    sistema = _fp_sistema({"sistema": sistema})
    factprof.borrar_evweb(sistema)
    A(u, "factprof.acceso.borrar", None, "config", sistema)
    return factprof.config()


FP_AUTO_HORA = int(os.environ.get("FP_AUTO_HORA", "7"))
FP_AUTO_CADA = int(os.environ.get("FP_AUTO_CADA", "300"))


def _fp_auto_una_vez():
    """Releva las tres obras sociales con el usuario guardado. Devuelve False si no correspondía o no pudo empezar."""
    cred = factprof.credenciales_evweb()
    if not cred or factprof.config()["evweb"]["pausa"] or factprof.auto_hecha_hoy():
        return False
    if any(j["estado"] == "corriendo" for j in JOBS.values()):
        return False                 # hay otra extracción: se reintenta en la próxima vuelta
    factprof.marcar_auto_hoy()
    quien = {"usuario": "automático", "ip": ""}
    for seccion in factprof.AUTOMATICAS:
        if factprof.config()["evweb"]["pausa"]:
            break
        jid = uuid.uuid4().hex
        JOBS[jid] = {"id": jid, "os": "FP:" + seccion, "estado": "corriendo", "progreso": ("Iniciando…", 0.02), "log": [], "avisos": [], "error": None,
                     "resultado": None, "tramos": []}
        auditar("automático", "", "factprof.relevar_inicio", None, "seccion", seccion, {"automatica": True})
        _run_relevar(jid, seccion, cred[0], cred[1], quien, "", True)
    return True


def _fp_auto_seros():
    cred = factprof.credenciales_evweb("seros")
    if not cred or factprof.config()["seros"]["pausa"] or factprof.auto_hecha_hoy("seros"):
        return False
    if any(j["estado"] == "corriendo" for j in JOBS.values()):
        return False
    factprof.marcar_auto_hoy("seros")
    jid = uuid.uuid4().hex
    JOBS[jid] = {"id": jid, "os": "FP:SEROS", "estado": "corriendo", "progreso": ("Iniciando…", 0.02), "log": [], "avisos": [], "error": None,
                 "resultado": None, "tramos": []}
    auditar("automático", "", "factprof.relevar_inicio", None, "seccion", "SEROS", {"automatica": True})
    _run_seros(jid, cred[0], cred[1], {"usuario": "automático", "ip": ""}, "", True)
    return True


def _fp_auto_bucle():
    while True:
        time.sleep(FP_AUTO_CADA)
        try:
            if datetime.now().hour >= FP_AUTO_HORA:
                _fp_auto_una_vez()
                # SEROS no se releva solo: se hace a mano con «Iniciar relevamiento», para revisar qué entra
        except Exception:
            traceback.print_exc()


@app.get("/api/factprof/job")
def fp_job(id: str = "", u=Auth):
    """Sin id: el relevamiento que está corriendo (sigue en el servidor aunque se salga de la pantalla)."""
    job = JOBS.get(id) if id else next((j for j in JOBS.values() if j["os"].startswith("FP:") and j["estado"] == "corriendo"), None)
    if not job or not job["os"].startswith("FP:"):
        return {"job": None}
    return {"job": {**{k: job[k] for k in ("id", "estado", "progreso", "avisos", "error", "resultado")}, "seccion": job["os"][3:], "deteniendo": bool(job.get("cancelar"))}}


@app.post("/api/factprof/job/detener")
async def fp_job_detener(request: Request, u=Auth):
    job = JOBS.get(str((await request.json()).get("id") or ""))
    if not job or not job["os"].startswith("FP:") or job["estado"] != "corriendo":
        raise ValueError("Ese relevamiento ya no está corriendo.")
    job["cancelar"] = True
    A(u, "factprof.relevar_detener", None, "seccion", job["os"][3:])
    return {"ok": True}


@app.get("/api/factprof/diagnosticos")
def fp_diagnosticos(u=Admin):
    return {"filas": factprof.diagnosticos()}


@app.get("/api/factprof/diagnostico/{nombre}")
def fp_diagnostico(nombre: str, u=Admin):
    """Lo que encontró el relevamiento cuando la pantalla de EVWEB no era la esperada. Solo el administrador: trae datos de la pantalla."""
    if not re.fullmatch(r"[a-z-]+-\d{8}-\d{6}\.html", nombre):
        raise HTTPException(404, "Archivo inexistente.")
    ruta = os.path.join(factprof.DIR_DIAG, nombre)
    if not os.path.isfile(ruta):
        raise HTTPException(404, "Archivo inexistente.")
    A(u, "factprof.diagnostico.descargar", None, "archivo", nombre)
    return FileResponse(ruta, media_type="application/octet-stream", filename=nombre, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/api/factprof/items/{iid}")
def fp_item(iid: int, u=Auth):
    return factprof.trazabilidad(iid)


@app.post("/api/factprof/solicitar")
async def fp_solicitar(request: Request, u=Auth):
    d = await request.json()
    r = factprof.solicitar(d.get("ids"), str(d.get("tipo") or ""), u["usuario"], os.environ.get("APP_URL") or str(request.base_url))
    A(u, "factprof.solicitar", None, "items", None, solicitadas=r["solicitadas"], sin_mail=len(r["sin_mail"]), tipo=str(d.get("tipo") or "automático"))
    return r


async def _un_comprobante(request: Request):
    try:
        largo = int(request.headers.get("content-length", ""))
    except ValueError:
        raise HTTPException(411, "Falta el tamaño del envío.") from None
    if largo > factprof.MAX_COMP + 1024 * 1024:
        raise HTTPException(413, "El archivo supera los 5 MB.")
    form = await request.form(max_files=2, max_fields=8)
    a = form.get("archivo")
    if not hasattr(a, "filename") or not a.filename:
        raise ValueError("Adjuntá la factura: es obligatoria.")
    request.state.campos = {k: str(v)[:80] for k, v in form.items() if isinstance(v, str)}
    return a.filename, await a.read(factprof.MAX_COMP + 1)


@app.post("/api/factprof/items/{iid}/comprobante")
async def fp_comprobante(iid: int, request: Request, u=Auth):
    nombre, contenido = await _un_comprobante(request)
    r = factprof.adjuntar_analista(iid, nombre, contenido, u["usuario"], request.state.campos)
    A(u, "factprof.comprobante.cargar", None, "item", f"{r['numero']} · {r['matricula']}", archivo=r["archivo"])
    return r


@app.post("/api/factprof/comprobante/leer")
async def fp_comprobante_leer(request: Request, u=Auth):
    """Lee los datos del archivo elegido para proponerlos en el formulario. No guarda nada."""
    nombre, contenido = await _un_comprobante(request)
    ext, _ = factprof._validar(nombre, contenido)
    return comprobante_pdf.leer(contenido, ext)


@app.get("/api/factprof/archivos/{aid}")
def fp_archivo(aid: int, u=Auth):
    ruta, nombre, matricula = factprof.ruta_archivo(aid)
    A(u, "factprof.comprobante.descargar", None, "archivo", str(aid), nombre=nombre, matricula=matricula)
    return FileResponse(ruta, media_type="application/octet-stream", filename=nombre, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


# ── Análisis de notas de crédito (MEDIFE) ──
@app.get("/api/factprof/nc")
def fp_nc_lista(u=Auth):
    return factprof_nc.listar()


@app.post("/api/factprof/nc")
async def fp_nc_agregar(request: Request, u=Auth):
    r = factprof_nc.agregar((await request.json()).get("ids"), u["usuario"])
    A(u, "factprof.nc.agregar", "MEDIFE", "items", None, **r)
    return r


@app.get("/api/factprof/nc/factura/{fid}")
def fp_nc_factura(fid: int, u=Auth):
    return factprof_nc.detalle(fid)


@app.get("/api/factprof/nc/archivos/{aid}")
def fp_nc_archivo(aid: int, u=Auth):
    ruta, nombre = factprof_nc.ruta_archivo(aid)
    A(u, "factprof.nc.descargar", "MEDIFE", "archivo", str(aid), nombre=nombre)
    return FileResponse(ruta, media_type="application/octet-stream", filename=nombre, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/api/factprof/nc/{nid}")
def fp_nc_ver(nid: int, u=Auth):
    return factprof_nc.ver(nid)


@app.delete("/api/factprof/nc/{nid}")
def fp_nc_quitar(nid: int, u=Auth):
    r = factprof_nc.quitar(nid, u["usuario"])
    A(u, "factprof.nc.quitar", "MEDIFE", "nc", str(nid))
    return r


@app.put("/api/factprof/nc/{nid}/analisis")
async def fp_nc_analizar(nid: int, request: Request, u=Auth):
    d = await request.json()
    r = factprof_nc.analizar(nid, d, u["usuario"])
    A(u, "factprof.nc.analizar", "MEDIFE", "nc", str(nid), corresponde=str(d.get("corresponde")))
    return r


@app.post("/api/factprof/nc/{nid}/archivo")
async def fp_nc_adjuntar(nid: int, request: Request, clase: str = "", u=Auth):
    nombre, contenido = await _un_comprobante(request)
    r = factprof_nc.adjuntar(nid, clase, nombre, contenido, u["usuario"])
    A(u, "factprof.nc.adjuntar", "MEDIFE", "nc", str(nid), **r)
    return r


@app.post("/api/factprof/nc/{nid}/reclamar")
async def fp_nc_reclamar(nid: int, request: Request, u=Auth):
    r = factprof_nc.reclamar(nid, (await request.json()).get("destinos"), u["usuario"])
    A(u, "factprof.nc.reclamar", "MEDIFE", "nc", str(nid), destinos=r["destinos"])
    return r


@app.post("/api/factprof/nc/{nid}/reclamo")
async def fp_nc_reclamo(nid: int, request: Request, u=Auth):
    res = str((await request.json()).get("resultado") or "")
    r = factprof_nc.resolver_reclamo(nid, res, u["usuario"])
    A(u, "factprof.nc.reclamo", "MEDIFE", "nc", str(nid), resultado=res)
    return r


@app.post("/api/factprof/nc/{nid}/solicitar")
async def fp_nc_solicitar(nid: int, request: Request, u=Auth):
    r = factprof_nc.solicitar_nc(nid, str((await request.json()).get("tipo") or ""), u["usuario"], os.environ.get("APP_URL") or str(request.base_url))
    A(u, "factprof.nc.solicitar", "MEDIFE", "nc", str(nid), tipo=r["tipo"])
    return r


@app.post("/api/factprof/nc/{nid}/enviada")
def fp_nc_enviada(nid: int, u=Auth):
    r = factprof_nc.enviada(nid, u["usuario"])
    A(u, "factprof.nc.enviada", "MEDIFE", "nc", str(nid))
    return r


@app.put("/api/factprof/archivos/{aid}/datos")
async def fp_archivo_datos(aid: int, request: Request, u=Auth):
    r = factprof.corregir_comprobante(aid, await request.json(), u["usuario"])
    A(u, "factprof.comprobante.datos", None, "archivo", str(aid))
    return r


@app.post("/api/factprof/zip")
async def fp_zip(request: Request, u=Auth):
    ids = (await request.json()).get("ids") or []
    contenido = factprof.zip_de(ids)
    A(u, "factprof.zip.descargar", None, "items", None, cantidad=len(ids))
    return Response(contenido, media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="comprobantes.zip"', "Cache-Control": "no-store"})


@app.post("/api/factprof/presentar/mail")
async def fp_presentar_mail(request: Request, u=Auth):
    d = await request.json()
    r = factprof.presentar_mail(d.get("ids"), d.get("destinos"), u["usuario"], os.environ.get("APP_URL") or str(request.base_url))
    A(u, "factprof.presentar", None, "presentacion", r["codigo"], seccion=r["seccion"], cantidad=r["cantidad"], destinos=r["destinos"])
    return r


@app.post("/api/factprof/presentar/lote")
async def fp_presentar_lote(request: Request, u=Auth):
    d = await request.json()
    r = factprof.presentar_lote(d.get("ids"), d.get("lote"), u["usuario"])
    A(u, "factprof.presentar", None, "presentacion", r["codigo"], seccion=r["seccion"], cantidad=r["cantidad"], lote=r["lote"])
    return r


@app.get("/api/factprof/presentaciones")
def fp_presentaciones(u=Auth):
    return {"filas": factprof.listar_presentaciones()}


# Respuesta del profesional con su factura: pública, con el enlace del mail de solicitud. No usa sesión.
@app.get("/api/factura/{token}")
def factura_ver(token: str, request: Request):
    _freno_encuesta(request)
    r = factprof.respuesta_info(token) or factprof_nc.respuesta_info(token)
    if not r:
        raise HTTPException(404, "El enlace no es válido.")
    return r


@app.post("/api/factura/{token}")
async def factura_enviar(token: str, request: Request):
    _freno_encuesta(request)
    if request.headers.get("x-requested-with") != "app":
        raise HTTPException(403, "Solicitud no permitida.")
    es_nc = not factprof.respuesta_info(token)
    if es_nc and not factprof_nc.respuesta_info(token):      # sin un enlace válido no se reciben archivos
        raise HTTPException(404, "El enlace no es válido.")
    nombre, contenido = await _un_comprobante(request)
    r = (factprof_nc if es_nc else factprof).respuesta_registrar(token, nombre, contenido)
    auditar(r["profesional"], _ip(request), "factprof.comprobante.recibido", entidad="item", entidad_id=f"{r['numero']} · {r['matricula']}", detalle={"archivo": r["archivo"]})
    return {"ok": True}


# Presentación a la obra social: pública, con el enlace del mail. Lista los comprobantes de esa presentación para descargarlos.
@app.get("/api/presentacion/{token}")
def presentacion_ver(token: str, request: Request):
    _freno_encuesta(request)
    r = factprof.presentacion_publica(token)
    if not r:
        raise HTTPException(404, "El enlace no es válido o venció.")
    return r


@app.get("/api/presentacion/{token}/archivo/{aid}")
def presentacion_archivo(token: str, aid: int, request: Request):
    r = factprof.presentacion_archivo(token, aid)
    if not r:
        _freno_encuesta(request)             # solo los pedidos inválidos cuentan para el freno: una presentación puede tener cientos de archivos
        raise HTTPException(404, "El archivo no está disponible.")
    ruta, nombre, codigo, matricula = r
    auditar("obra social", _ip(request), "factprof.presentacion.descarga", entidad="presentacion", entidad_id=codigo, detalle={"archivo": nombre, "matricula": matricula})
    return FileResponse(ruta, media_type="application/octet-stream", filename=nombre, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/presentacion/{token}")
def presentacion_pagina(token: str):
    with open(os.path.join(STATIC, "presentacion.html"), "rb") as f:
        return Response(f.read(), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/factura/{token}")
def factura_pagina(token: str):
    with open(os.path.join(STATIC, "factura.html"), "rb") as f:
        return Response(f.read(), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})


# Respuesta del área derivada: pública, con el enlace del mail de derivación. No usa sesión.
@app.get("/api/responder/{token}")
def responder_ver(token: str, request: Request):
    _freno_encuesta(request)
    r = atencion.respuesta_info(token)
    if not r:
        raise HTTPException(404, "El enlace no es válido.")
    return r


@app.post("/api/responder/{token}")
async def responder_enviar(token: str, request: Request):
    _freno_encuesta(request)
    if request.headers.get("x-requested-with") != "app":
        raise HTTPException(403, "Solicitud no permitida.")
    if not atencion.respuesta_info(token):      # antes de leer nada: sin un enlace válido no se reciben archivos
        raise HTTPException(404, "El enlace no es válido.")
    texto, archivos = await _texto_y_archivos(request)
    r = atencion.respuesta_registrar(token, texto, archivos)
    tareas.ticket_respondido(db.scalar("SELECT id FROM as_tickets WHERE numero=?", (r["numero"],)))
    auditar(r["persona"], _ip(request), "atencion.ticket.respuesta_area", entidad="ticket", entidad_id=r["numero"],
            detalle={"texto": str(texto or "")[:300], "adjuntos": r["adjuntos"]})
    return {"ok": True}


@app.get("/responder/{token}")
def responder_pagina(token: str):
    with open(os.path.join(STATIC, "responder.html"), "rb") as f:
        return Response(f.read(), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})


# Encuesta de satisfacción: pública, con el enlace de un solo uso que llega por mail. No usa sesión.
_enc_intentos = {}


def _freno_encuesta(request: Request):
    ip, ahora = _ip(request), time.time()
    _enc_intentos[ip] = [t for t in _enc_intentos.get(ip, []) if ahora - t < 600]
    if len(_enc_intentos[ip]) >= 30:
        raise HTTPException(429, "Demasiados intentos. Probá de nuevo en unos minutos.")
    _enc_intentos[ip].append(ahora)
    if len(_enc_intentos) > 5000:
        _enc_intentos.clear()


@app.get("/api/encuesta/{token}")
def encuesta_ver(token: str, request: Request):
    _freno_encuesta(request)
    r = atencion.encuesta_info(token)
    if not r:
        raise HTTPException(404, "El enlace no es válido.")
    return r


@app.post("/api/encuesta/{token}")
async def encuesta_enviar(token: str, request: Request):
    _freno_encuesta(request)
    if request.headers.get("x-requested-with") != "app":
        raise HTTPException(403, "Solicitud no permitida.")
    d = await request.json()
    r = atencion.encuesta_responder(token, d.get("nota"), d.get("comentario"))
    auditar("profesional", _ip(request), "atencion.encuesta", entidad="ticket", entidad_id=r["numero"], detalle={"nota": r["nota"]})
    return {"ok": True}


@app.get("/encuesta/{token}")
def encuesta_pagina(token: str):
    with open(os.path.join(STATIC, "encuesta.html"), "rb") as f:
        return Response(f.read(), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})


# ───────────────────────── interfaz ─────────────────────────

def _index_con_version():
    """La página pide app.js y app.css con la huella de su contenido: después de cada actualización
    el navegador baja la versión nueva en lugar de seguir usando la que tenía guardada."""
    with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
        html = f.read()
    for nombre in ("app.js", "atencion.js", "factprof.js", "tareas.js", "app.css"):
        with open(os.path.join(STATIC, nombre), "rb") as f:
            huella = hashlib.sha256(f.read()).hexdigest()[:12]
        html = html.replace(f"/static/{nombre}", f"/static/{nombre}?v={huella}")
    return html.encode("utf-8")


_INDEX = _index_con_version()
if seros_app is not None:
    app.mount("/seros", seros_app.app, name="seros")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return Response(_INDEX, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})
