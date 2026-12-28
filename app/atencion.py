"""Atención al socio: consultas y reclamos (tickets), avisos al profesional y devoluciones de facturación.

Reglas que valen para todo el módulo:
- Los números de ticket, las fechas y el estatus los pone el servidor; no llegan desde el navegador.
- Nada se borra: cada cambio queda en la trazabilidad del ticket (as_eventos) y en la auditoría general.
- Los plazos (alerta al día, vencimiento a los dos días) corren en días hábiles.
"""
import hashlib
import html
import io
import os
import re
import secrets
import smtplib
import ssl
import threading
import time
import uuid
from datetime import datetime, timedelta
from email.message import EmailMessage

from openpyxl import load_workbook

from . import db
from .seguridad import ahora_txt, auditar

DIR_EVIDENCIAS = os.path.join(db.DATA_DIR, "atencion", "evidencias")
MAX_EVIDENCIA = 5 * 1024 * 1024
DIA = 86400
PLAZO_ALERTA, PLAZO_MAX = 1 * DIA, 2 * DIA
ENCUESTA_DIAS = 30
TIPOS = ("Consulta", "Reclamo")
ORIGENES = ("Celular", "Presencial", "Mail", "Derivación de área o jefe")
ORIGEN_DERIVACION = ORIGENES[3]
ABIERTOS = ("Abierto", "Derivado", "En tratamiento")
SIN_OS = "No aplica"
REF_DEFECTO = "Atención al socio"
AREA_OS = "Facturación"
TIPOS_AVISO = ("Pedido de facturas de ARCA", "Vencimiento de matrícula provincial", "Fechas de pago informadas por obra social",
               "Novedades de obras sociales", "Otros")
AVISOS_LIBRES = TIPOS_AVISO[3:]          # texto libre; la obra social y el profesional son opcionales
ORIGENES_EN_EL_MOMENTO = ("Celular", "Presencial")      # se pueden finalizar sin adjuntar evidencia

AREAS_INICIALES = ("Administración general", "Atención al socio", "Consultorios", "Convenios", "Cuentas a cobrar", "Facturación",
                   "Facturación a profesionales", "Maestranza", "Salones", "Secretaría", "Tesorería")
# Categoría → área referente (tabla del documento de requerimientos). Se puede cambiar desde Configuración.
CATEGORIAS_INICIALES = {
    "Actualizacion de legajos (cambio de CBU - Especialidad - mail - otros)": "Administración general",
    "Alta Nuevo Financiador": "Administración general", "Alta Nuevo socio": "Administración general",
    "Avisos generales sobre la especialidad que consulta": "Convenios", "Baja Financiador": "Convenios",
    "Baja Socio": "Administración general", "Caidas del sistema de validacion online de obras sociales": "Facturación",
    "Cambio de condicion fiscal ARCA": "Administración general", "Delegacion de clave fiscal ARCA": "Administración general",
    "Entrega de documentacion para facturar": "Facturación", "Metodologia de facturacion de la obra social": "Facturación",
    "Notificacion de oficios judiciales": "Secretaría",
    "Pedido de informacion sobre fechas de entrega de documentacion para facturar": "Facturación",
    "Pedido de informacion sobre fechas de liquidacion": "Facturación",
    "Pedido de informacion sobre fechas de pagos de obras sociales": "Tesorería",
    "Pedido de informacion sobre inconsistencias de Liquidacion": "Facturación",
    "Pedido de informacion sobre tipos o motivos de debitos": "Facturación", "Solicitud de alquiler de salon": "Secretaría",
    "Solicitud de Anticipos a medicos": "Administración general", "Solicitud de blanqueo de claves EVWEB": "Secretaría",
    "Solicitud de blanqueo de claves PAMI": "Atención al socio", "Solicitud de constancias de seguros de Mala Praxis": "Secretaría",
    "Solicitud de devolucion de garantias Salones": "Secretaría", "Solicitud de estatus de obras sociales (cortes)": "Cuentas a cobrar",
    "Solicitud de FAS": "Secretaría", "Solicitud de valores de prestaciones": "Convenios",
}

# Feriados nacionales de fecha fija. Los trasladables y los locales se cargan desde Configuración.
FERIADOS_INICIALES = [("2026-12-25", "Navidad"), ("2027-01-01", "Año Nuevo"), ("2027-02-08", "Carnaval"), ("2027-02-09", "Carnaval"),
                      ("2027-03-24", "Día de la Memoria"), ("2027-03-26", "Viernes Santo"), ("2027-04-02", "Día del Veterano y de los Caídos en Malvinas"),
                      ("2027-05-25", "Día de la Revolución de Mayo"), ("2027-07-09", "Día de la Independencia"),
                      ("2027-12-08", "Inmaculada Concepción")]

SCHEMA = """
CREATE TABLE IF NOT EXISTS as_profesionales (
    id INTEGER PRIMARY KEY AUTOINCREMENT, cuenta TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL, perfil TEXT,
    mail TEXT, telefono TEXT, cuit TEXT, especialidad TEXT, arancel TEXT, actualizado TEXT
);
CREATE TABLE IF NOT EXISTS as_areas (id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS as_personas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, area TEXT NOT NULL, nombre TEXT NOT NULL, cargo TEXT, mail TEXT,
    activo INTEGER NOT NULL DEFAULT 1, UNIQUE(area, nombre)
);
CREATE TABLE IF NOT EXISTS as_categorias (id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT UNIQUE NOT NULL, area TEXT NOT NULL, activo INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS as_feriados (fecha TEXT PRIMARY KEY, nombre TEXT);
CREATE TABLE IF NOT EXISTS as_config (clave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS as_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, numero TEXT UNIQUE NOT NULL, tipo TEXT NOT NULL,
    cuenta TEXT NOT NULL, profesional TEXT, especialidad TEXT, os TEXT, ref_os TEXT, area_os TEXT,
    origen TEXT, categoria TEXT, area TEXT, descripcion TEXT, estatus TEXT NOT NULL,
    inicio TEXT NOT NULL, fin TEXT, veces INTEGER NOT NULL DEFAULT 1,
    deriv_area TEXT, deriv_persona TEXT, respuesta TEXT, evidencia_archivo TEXT, evidencia_nombre TEXT,
    creado_por TEXT, cerrado_por TEXT, alerta_enviada INTEGER NOT NULL DEFAULT 0,
    fb_hash TEXT, fb_vence TEXT, fb_nota INTEGER, fb_comentario TEXT, fb_fecha TEXT, mail_cierre TEXT
);
CREATE INDEX IF NOT EXISTS ix_ast_est ON as_tickets(estatus);
CREATE INDEX IF NOT EXISTS ix_ast_fb ON as_tickets(fb_hash);
CREATE TABLE IF NOT EXISTS as_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL, fecha TEXT NOT NULL, usuario TEXT, tipo TEXT, detalle TEXT
);
CREATE INDEX IF NOT EXISTS ix_asev ON as_eventos(ticket_id);
CREATE TABLE IF NOT EXISTS as_acciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL, fecha TEXT NOT NULL, usuario TEXT, texto TEXT, editada TEXT
);
CREATE TABLE IF NOT EXISTS as_avisos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, numero TEXT UNIQUE NOT NULL, tipo TEXT NOT NULL, cuenta TEXT, profesional TEXT, os TEXT,
    periodo TEXT, vence TEXT, ref_fin TEXT, fecha_pago TEXT, inicio TEXT NOT NULL, fin TEXT, creado_por TEXT, cerrado_por TEXT
);
CREATE TABLE IF NOT EXISTS as_devoluciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT, numero TEXT UNIQUE NOT NULL, cuenta TEXT NOT NULL, profesional TEXT, os TEXT,
    periodo TEXT, motivo TEXT, solicitud TEXT NOT NULL, retiro TEXT, creado_por TEXT, cerrado_por TEXT
);
CREATE TABLE IF NOT EXISTS as_gestiones (
    id INTEGER PRIMARY KEY AUTOINCREMENT, devolucion_id INTEGER NOT NULL, fecha TEXT NOT NULL, usuario TEXT, texto TEXT
);
CREATE TABLE IF NOT EXISTS as_adjuntos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, accion_id INTEGER NOT NULL, ticket_id INTEGER NOT NULL, archivo TEXT NOT NULL,
    nombre TEXT, bytes INTEGER, fecha TEXT
);
CREATE INDEX IF NOT EXISTS ix_asadj ON as_adjuntos(ticket_id);
CREATE TABLE IF NOT EXISTS as_novedades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL, fecha TEXT NOT NULL, persona TEXT, texto TEXT,
    leida_por TEXT, leida_fecha TEXT
);
CREATE INDEX IF NOT EXISTS ix_asnov ON as_novedades(leida_fecha);
CREATE TABLE IF NOT EXISTS as_mails (
    id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL, para TEXT, asunto TEXT, ref TEXT, estado TEXT, error TEXT
);
"""


def preparar():
    """Crea las tablas y carga las áreas y categorías iniciales (solo si están vacías)."""
    with db.tx() as c:
        for sentencia in SCHEMA.split(";"):
            if sentencia.strip():
                c.execute(sentencia)
        nuevas = {"as_tickets": ("resp_hash", "resp_vence", "resp_persona", "evid_al_prof"), "as_acciones": ("origen",), "as_adjuntos": ("al_prof",), "as_devoluciones": ("retira_nombre", "retira_mail", "retiro_registrado", "notif_fecha", "notif_mail", "notif_por", "notif_estado"),
                  "as_avisos": ("notif_fecha", "notif_mail", "notif_por", "notif_estado", "asunto", "detalle"),
                  "as_profesionales": ("resp_fiscal", "arca_estado", "cat_monotributo", "arca_fecha")}
        for tabla, columnas in nuevas.items():
            hay = [r[1] for r in c.execute(f"PRAGMA table_info({tabla})").fetchall()]
            for col in columnas:
                if col not in hay:
                    c.execute(f"ALTER TABLE {tabla} ADD COLUMN {col} TEXT")
        if "mail" not in [r[1] for r in c.execute("PRAGMA table_info(usuarios)").fetchall()]:
            c.execute("ALTER TABLE usuarios ADD COLUMN mail TEXT")     # para la alerta de tickets por vencer
        if "modulos" not in [r[1] for r in c.execute("PRAGMA table_info(usuarios)").fetchall()]:
            c.execute("ALTER TABLE usuarios ADD COLUMN modulos TEXT")  # módulos que ve; vacío = todos los de su rol
        if not c.execute("SELECT 1 FROM as_areas LIMIT 1").fetchone():
            c.executemany("INSERT INTO as_areas(nombre) VALUES (?)", [(a,) for a in AREAS_INICIALES])
        if not c.execute("SELECT 1 FROM as_config WHERE clave='feriados_iniciales'").fetchone():
            c.executemany("INSERT OR IGNORE INTO as_feriados(fecha, nombre) VALUES (?,?)", FERIADOS_INICIALES)
            c.execute("INSERT INTO as_config(clave, valor) VALUES ('feriados_iniciales', '1')")
        if not c.execute("SELECT 1 FROM as_categorias LIMIT 1").fetchone():
            c.executemany("INSERT INTO as_categorias(nombre, area) VALUES (?,?)", list(CATEGORIAS_INICIALES.items()))
    os.makedirs(DIR_EVIDENCIAS, exist_ok=True)
    try:
        os.chmod(os.path.dirname(DIR_EVIDENCIAS), 0o700)
        os.chmod(DIR_EVIDENCIAS, 0o700)
    except OSError:
        pass


# ───────────────────────── utilidades ─────────────────────────

_RE_MAIL = re.compile(r"^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$")
_RE_PERIODO = re.compile(r"^(0[1-9]|1[0-2])/20\d{2}$")
_RE_FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def mail_valido(m):
    return bool(_RE_MAIL.match((m or "").strip()))


def _txt(v, maximo=1000):
    """Texto libre: sin caracteres de control y con un largo máximo."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v or "")).strip()[:maximo]


def _dt(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def feriados():
    return {r["fecha"] for r in db.q("SELECT fecha FROM as_feriados")}


def habiles(inicio, fin, fer=None):
    """Segundos transcurridos entre dos momentos contando solo días hábiles (sin sábados, domingos ni feriados)."""
    fer = feriados() if fer is None else fer
    if fin <= inicio:
        return 0
    total, cur = 0.0, inicio
    while cur < fin:
        sig = min(datetime(cur.year, cur.month, cur.day) + timedelta(days=1), fin)
        if cur.weekday() < 5 and cur.strftime("%Y-%m-%d") not in fer:
            total += (sig - cur).total_seconds()
        cur = sig
    return int(total)


def _ver(t, fer, ahora=None):
    """Agrega al ticket lo que se calcula: tardanza, tiempo hábil y si está por vencer o vencido."""
    ahora = ahora or datetime.now()
    ini, fin = _dt(t["inicio"]), _dt(t["fin"]) if t["fin"] else ahora
    t["abierto"] = t["estatus"] in ABIERTOS
    t["tardanza_seg"] = max(0, int((fin - ini).total_seconds()))
    t["habil_seg"] = habiles(ini, fin, fer)
    t["vencido"] = t["abierto"] and t["habil_seg"] > PLAZO_MAX
    t["por_vencer"] = t["abierto"] and not t["vencido"] and t["habil_seg"] > PLAZO_ALERTA
    for k in ("fb_hash", "evidencia_archivo", "resp_hash"):
        t.pop(k, None)
    return t


def _evento(c, tid, usuario, tipo, detalle):
    c.execute("INSERT INTO as_eventos(ticket_id, fecha, usuario, tipo, detalle) VALUES (?,?,?,?,?)", (tid, ahora_txt(), usuario, tipo, detalle))


def _numero(c, tabla, letra, donde="", par=()):
    n = c.execute(f"SELECT COALESCE(MAX(CAST(SUBSTR(numero, 2) AS INTEGER)), 0) + 1 FROM {tabla} {donde}", par).fetchone()[0]
    return f"{letra}{n:06d}"


def _prof(c, cuenta):
    p = c.execute("SELECT * FROM as_profesionales WHERE UPPER(cuenta)=?", (str(cuenta or "").strip().upper(),)).fetchone()
    if not p:
        raise ValueError("Elegí un profesional de la lista: esa cuenta no está en la base de profesionales.")
    return dict(p)


def _obra(c, nombre):
    """Devuelve (obra social, referente, área). «No aplica» lleva el referente por defecto."""
    nombre = _txt(nombre, 200)
    if not nombre:
        raise ValueError("Elegí la obra social o «No aplica».")
    if nombre == SIN_OS:
        return SIN_OS, REF_DEFECTO, ""
    f = c.execute("SELECT nombre, ref_principal FROM financiadores WHERE nombre=?", (nombre,)).fetchone()
    if not f:
        raise ValueError("Esa obra social no está en el Portal de presentación.")
    return f["nombre"], (f["ref_principal"] or REF_DEFECTO), AREA_OS


def _categoria(c, nombre):
    f = c.execute("SELECT nombre, area FROM as_categorias WHERE nombre=? AND activo=1", (_txt(nombre, 200),)).fetchone()
    if not f:
        raise ValueError("Elegí la categoría de la lista.")
    return f["nombre"], f["area"]


# ───────────────────────── bases ─────────────────────────

def bases():
    areas = {a["nombre"]: [] for a in db.q("SELECT nombre FROM as_areas ORDER BY nombre")}
    for p in db.q("SELECT area, nombre, cargo FROM as_personas WHERE activo=1 ORDER BY nombre"):
        areas.setdefault(p["area"], []).append({"nombre": p["nombre"], "cargo": p["cargo"] or ""})
    return {
        "profesionales": [{"cuenta": p["cuenta"], "nombre": p["nombre"], "especialidad": p["especialidad"] or "", "mail_ok": mail_valido(p["mail"])}
                          for p in db.q("SELECT cuenta, nombre, especialidad, mail FROM as_profesionales ORDER BY nombre")],
        "obras": [{"nombre": f["nombre"], "referente": f["ref_principal"] or REF_DEFECTO, "area": AREA_OS}
                  for f in db.q("SELECT nombre, ref_principal FROM financiadores ORDER BY nombre")],
        "categorias": db.q("SELECT nombre, area FROM as_categorias WHERE activo=1 ORDER BY nombre"),
        "areas": areas, "origenes": list(ORIGENES), "tipos_aviso": list(TIPOS_AVISO), "sin_os": SIN_OS,
        "mail_configurado": mail_configurado(),
    }


def importar_profesionales(contenido):
    """Excel de la base de profesionales. Toma cuenta, nombre, perfil, mail, teléfono, CUIT, especialidad y arancel.
    Si una cuenta viene repetida queda la primera fila (se prefiere la de un socio prestador) y se informa."""
    try:
        wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except Exception:
        raise ValueError("No se pudo leer el archivo: debe ser un Excel (.xlsx).") from None
    hoja = cab = None
    for ws in wb.worksheets:
        fila = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None) or ()
        nombres = [str(x or "").strip().lower() for x in fila]
        if "nombre" in nombres and ("especialidad" in nombres):
            hoja, cab = ws, nombres
            break
    if hoja is None:
        raise ValueError("El archivo no tiene una solapa con las columnas Nombre y Especialidad.")

    def col(*opciones):
        for o in opciones:
            for i, x in enumerate(cab):
                if x == o or x.startswith(o):
                    return i
        return None

    i_cta = col("cuenta", "vigil")
    if i_cta is None:
        i_cta = 0       # en la base del Colegio la cuenta es la primera columna
    idx = {"nombre": col("nombre"), "perfil": col("perfil"), "mail": col("email", "mail"), "telefono": col("telefono", "teléfono"),
           "especialidad": col("especialidad"), "arancel": col("arancel", "categoria"),
           "resp_fiscal": col("responsabilidad fiscal", "resp. fiscal", "condicion fiscal")}
    i_cuit = next((i for i, x in enumerate(cab) if x == "cuit"), None)
    vistos, repetidas, sin_mail = {}, [], 0
    for fila in hoja.iter_rows(min_row=2, values_only=True):
        def v(i):
            return "" if i is None or i >= len(fila) or fila[i] is None else str(fila[i]).strip()
        cuenta = v(i_cta).upper()
        if not cuenta or not v(idx["nombre"]):
            continue
        d = {"cuenta": cuenta[:20], "nombre": v(idx["nombre"])[:160], "perfil": v(idx["perfil"])[:60], "mail": v(idx["mail"])[:200],
             "telefono": v(idx["telefono"])[:60], "cuit": re.sub(r"\D", "", v(i_cuit))[:11], "especialidad": v(idx["especialidad"])[:120],
             "arancel": v(idx["arancel"])[:10], "resp_fiscal": v(idx["resp_fiscal"])[:60]}
        if cuenta in vistos:
            repetidas.append(cuenta)
            if "PRESTADOR" in d["perfil"].upper() and "PRESTADOR" not in vistos[cuenta]["perfil"].upper():
                vistos[cuenta] = d
            continue
        vistos[cuenta] = d
    if not vistos:
        raise ValueError("El archivo no tiene profesionales para importar.")
    nuevas = 0
    with db.tx() as c:
        for d in vistos.values():
            sin_mail += not mail_valido(d["mail"])
            ya = c.execute("SELECT id FROM as_profesionales WHERE cuenta=?", (d["cuenta"],)).fetchone()
            if ya:
                c.execute("UPDATE as_profesionales SET nombre=?, perfil=?, mail=?, telefono=?, cuit=?, especialidad=?, arancel=?, actualizado=?, "
                          "resp_fiscal=CASE WHEN ?<>'' THEN ? ELSE resp_fiscal END WHERE id=?",
                          (d["nombre"], d["perfil"], d["mail"], d["telefono"], d["cuit"], d["especialidad"], d["arancel"], ahora_txt(), d["resp_fiscal"], d["resp_fiscal"], ya["id"]))
            else:
                nuevas += 1
                c.execute("INSERT INTO as_profesionales(cuenta, nombre, perfil, mail, telefono, cuit, especialidad, arancel, actualizado, resp_fiscal) VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (d["cuenta"], d["nombre"], d["perfil"], d["mail"], d["telefono"], d["cuit"], d["especialidad"], d["arancel"], ahora_txt(), d["resp_fiscal"]))
    return {"profesionales": len(vistos), "nuevos": nuevas, "actualizados": len(vistos) - nuevas,
            "repetidas": sorted(set(repetidas)), "sin_mail_valido": sin_mail}


def importar_personas(contenido):
    """Excel con las columnas Persona, Cargo y Area (y Mail, si está). Agrega o actualiza; no borra."""
    try:
        wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except Exception:
        raise ValueError("No se pudo leer el archivo: debe ser un Excel (.xlsx).") from None
    ws = wb.worksheets[0]
    cab = [str(x or "").strip().lower() for x in (next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None) or ())]
    try:
        i_p, i_a = cab.index("persona"), next(i for i, x in enumerate(cab) if x in ("area", "área"))
    except (ValueError, StopIteration):
        raise ValueError("El archivo debe tener las columnas Persona, Cargo y Area.") from None
    i_c = cab.index("cargo") if "cargo" in cab else None
    i_m = next((i for i, x in enumerate(cab) if x in ("mail", "email", "correo")), None)
    n = 0
    with db.tx() as c:
        areas = {norm(a["nombre"]): a["nombre"] for a in c.execute("SELECT nombre FROM as_areas").fetchall()}
        for f in ws.iter_rows(min_row=2, values_only=True):
            def v(i):
                return "" if i is None or i >= len(f) or f[i] is None else str(f[i]).strip()
            if not v(i_p) or not v(i_a):
                continue
            area = areas.get(norm(v(i_a)))
            if not area:
                area = v(i_a)[:80]
                c.execute("INSERT INTO as_areas(nombre) VALUES (?)", (area,))
                areas[norm(area)] = area
            mail = v(i_m) if mail_valido(v(i_m)) else ""
            c.execute("INSERT INTO as_personas(area, nombre, cargo, mail) VALUES (?,?,?,?) ON CONFLICT(area, nombre) DO UPDATE SET cargo=excluded.cargo, "
                      "mail=CASE WHEN excluded.mail<>'' THEN excluded.mail ELSE as_personas.mail END, activo=1",
                      (area, v(i_p)[:160], v(i_c)[:60], mail))
            n += 1
    if not n:
        raise ValueError("El archivo no tiene personas para importar.")
    return {"personas": n}


def norm(t):
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", str(t or "")) if unicodedata.category(ch) != "Mn").lower().strip()


# ───────────────────────── tickets ─────────────────────────

def crear_ticket(d, usuario, archivos=None):
    tipo = d.get("tipo")
    if tipo not in TIPOS:
        raise ValueError("Indicá si es una consulta o un reclamo.")
    origen = d.get("origen")
    if origen not in ORIGENES:
        raise ValueError("Elegí el origen.")
    desc = _txt(d.get("descripcion"))
    if origen == ORIGEN_DERIVACION and not desc:
        raise ValueError("La descripción es obligatoria cuando el origen es una derivación.")
    listos = _validar_adjuntos(archivos)
    with db.tx() as c:
        p = _prof(c, d.get("cuenta"))
        os_, ref, area_os = _obra(c, d.get("os"))
        cat, area = _categoria(c, d.get("categoria"))
        ya = c.execute(f"SELECT id, numero, veces FROM as_tickets WHERE tipo=? AND cuenta=? AND categoria=? AND estatus IN ({','.join('?' * len(ABIERTOS))})",
                       (tipo, p["cuenta"], cat, *ABIERTOS)).fetchone()
        if ya:      # mismo profesional, mismo tema y todavía abierto: es la misma consulta hecha otra vez
            c.execute("UPDATE as_tickets SET veces=veces+1 WHERE id=?", (ya["id"],))
            nombres = _guardar_adjuntos(c, ya["id"], 0, listos)      # se suman a los archivos del ticket que ya existía
            _evento(c, ya["id"], usuario, "Reiteración", f"El profesional volvió a contactar por el mismo tema ({ya['veces'] + 1} veces en total) · origen: {origen}"
                    + (f" · {desc}" if desc else "") + (" · adjuntos: " + ", ".join(nombres) if nombres else ""))
            return {"id": ya["id"], "numero": ya["numero"], "reiteracion": True, "veces": ya["veces"] + 1, "adjuntos": nombres}
        numero = _numero(c, "as_tickets", tipo[0], "WHERE tipo=?", (tipo,))
        ahora = ahora_txt()
        cur = c.execute("INSERT INTO as_tickets(numero, tipo, cuenta, profesional, especialidad, os, ref_os, area_os, origen, categoria, area, descripcion, "
                        "estatus, inicio, creado_por) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (numero, tipo, p["cuenta"], p["nombre"], p["especialidad"], os_, ref, area_os, origen, cat, area, desc, "Abierto", ahora, usuario))
        tid = cur.lastrowid
        nombres = _guardar_adjuntos(c, tid, 0, listos)      # accion_id 0 = archivos del ticket, no de una acción
        _evento(c, tid, usuario, "Ingresado", f"Cargado por {usuario} · origen: {origen}" + (" · adjuntos: " + ", ".join(nombres) if nombres else ""))
        _evento(c, tid, "sistema", "Abierto", "Pasa a Abierto automáticamente. Plazo máximo: 2 días hábiles.")
    return {"id": tid, "numero": numero, "reiteracion": False, "adjuntos": nombres}


def _abierto(c, tid):
    t = c.execute("SELECT * FROM as_tickets WHERE id=?", (tid,)).fetchone()
    if not t:
        raise LookupError("Ticket inexistente.")
    if t["estatus"] not in ABIERTOS:
        raise ValueError("El ticket ya está cerrado: no se puede modificar.")
    return dict(t)


def modificar_ticket(tid, d, usuario):
    origen = d.get("origen")
    if origen not in ORIGENES:
        raise ValueError("Elegí el origen.")
    desc = _txt(d.get("descripcion"))
    if origen == ORIGEN_DERIVACION and not desc:
        raise ValueError("La descripción es obligatoria cuando el origen es una derivación.")
    with db.tx() as c:
        t = _abierto(c, tid)
        p = _prof(c, d.get("cuenta"))
        os_, ref, area_os = _obra(c, d.get("os"))
        cat, area = _categoria(c, d.get("categoria"))
        otro = c.execute(f"SELECT numero FROM as_tickets WHERE id<>? AND tipo=? AND cuenta=? AND categoria=? AND estatus IN ({','.join('?' * len(ABIERTOS))})",
                         (tid, t["tipo"], p["cuenta"], cat, *ABIERTOS)).fetchone()
        if otro:
            raise ValueError(f"Ese profesional ya tiene abierto el ticket {otro['numero']} por el mismo tema.")
        nuevo = {"cuenta": p["cuenta"], "profesional": p["nombre"], "especialidad": p["especialidad"], "os": os_, "ref_os": ref, "area_os": area_os,
                 "origen": origen, "categoria": cat, "area": area, "descripcion": desc}
        rotulo = {"profesional": "profesional", "os": "obra social", "origen": "origen", "categoria": "categoría", "descripcion": "descripción"}
        cambios = [f"{rotulo[k]}: {t[k] or '—'} → {nuevo[k] or '—'}" for k in rotulo if (t[k] or "") != (nuevo[k] or "")]
        if not cambios:
            raise ValueError("No cambiaste ningún dato.")
        c.execute(f"UPDATE as_tickets SET {','.join(k + '=?' for k in nuevo)} WHERE id=?", list(nuevo.values()) + [tid])
        _evento(c, tid, usuario, "Datos modificados", " · ".join(cambios))
    return {"numero": t["numero"], "cambios": cambios}


def derivar(tid, d, usuario, url_base=""):
    with db.tx() as c:
        t = _abierto(c, tid)
        if not d.get("derivar"):
            _evento(c, tid, usuario, "Sin derivación", f"No precisa derivación: sigue en {t['estatus']}")
            return {"numero": t["numero"], "estatus": t["estatus"]}
        area = c.execute("SELECT nombre FROM as_areas WHERE nombre=?", (_txt(d.get("area"), 80),)).fetchone()
        if not area:
            raise ValueError("Elegí el área a la que se deriva.")
        persona = _txt(d.get("persona"), 160)
        if persona and not c.execute("SELECT 1 FROM as_personas WHERE area=? AND nombre=? AND activo=1", (area["nombre"], persona)).fetchone():
            raise ValueError("Esa persona no pertenece al área elegida.")
        # Cada derivación anula el enlace de respuesta de la anterior: solo responde la última persona derivada
        c.execute("UPDATE as_tickets SET estatus='Derivado', deriv_area=?, deriv_persona=?, resp_hash=NULL, resp_vence=NULL, resp_persona=NULL WHERE id=?",
                  (area["nombre"], persona, tid))
        _evento(c, tid, usuario, "Derivado", "Derivado a " + area["nombre"] + (f" · {persona}" if persona else ""))
        aviso = ""
        if persona:
            mail = (c.execute("SELECT mail FROM as_personas WHERE area=? AND nombre=?", (area["nombre"], persona)).fetchone()["mail"] or "").strip()
            # Copia: quien conduce el área derivada (jefe, coordinador o gerente). Si el área no tiene, la jefatura de Atención al socio.
            jefes = [(j["nombre"], j["mail"].strip()) for j in c.execute("SELECT nombre, cargo, mail FROM as_personas WHERE area=? AND activo=1 AND nombre<>?",
                                                                       (area["nombre"], persona)).fetchall()
                     if norm(j["cargo"]).startswith(CARGOS_JEFE) and mail_valido(j["mail"])]
            if jefes:
                copia, copia_txt = [m for _, m in jefes], "con copia a " + ", ".join(n for n, _ in jefes)
            else:
                jef = (c.execute("SELECT valor FROM as_config WHERE clave='jefatura_mail'").fetchone() or {"valor": ""})["valor"] or ""
                copia = [jef] if mail_valido(jef) else []
                copia_txt = ("con copia a la jefatura de Atención al socio (el área no tiene jefe con mail cargado)" if copia
                             else "sin copia: el área no tiene jefe con mail cargado y falta el mail de la jefatura")
            if not mail_valido(mail):
                aviso = "sin mail"
                _evento(c, tid, "sistema", "Mail no enviado", f"{persona} no tiene un mail cargado en Configuración: avisale por otro medio")
            else:
                aviso, token = "enviado", secrets.token_urlsafe(16)
                c.execute("UPDATE as_tickets SET resp_hash=?, resp_vence=?, resp_persona=? WHERE id=?",
                          (hashlib.sha256(token.encode()).hexdigest(), (datetime.now() + timedelta(days=RESPUESTA_DIAS)).strftime("%Y-%m-%d %H:%M:%S"), persona, tid))
    if aviso == "enviado":
        _enviar_derivacion({**t, "deriv_area": area["nombre"]}, persona, mail, copia, copia_txt, usuario, f"{url_base.rstrip('/')}/responder/{token}")
    return {"numero": t["numero"], "estatus": "Derivado", "area": area["nombre"], "persona": persona, "aviso": aviso}


CARGOS_JEFE = ("jefe", "jefa", "coordinador", "gerente")


RESPUESTA_DIAS, RESPUESTAS_MAX = 30, 20


def _enviar_derivacion(t, persona, mail, copia, copia_txt, usuario, enlace):
    """Avisa por mail a la persona a la que se derivó el ticket, con copia al jefe de su área. Esa persona no entra a la aplicación:
    el mail lleva los datos que necesita para gestionarlo y se responde a la casilla de Atención al socio."""
    tipo, tid = t["tipo"].lower(), t["id"]
    saludo = f"Hola {persona}:"
    hecho = f"Atención al socio te derivó {'la' if tipo == 'consulta' else 'el'} {tipo} {t['numero']} para su gestión (área {t['deriv_area']})."
    datos = (f"Profesional: {t['cuenta']} · {t['profesional']}\nEspecialidad: {t['especialidad'] or '—'}\nObra social: {t['os'] or '—'}\n"
             f"Categoría: {t['categoria']}\nOrigen: {t['origen']}\nIngresó: {t['inicio'][8:10]}/{t['inicio'][5:7]}/{t['inicio'][:4]} {t['inicio'][11:16]}\n"
             f"Derivado por: {usuario}")
    desc = "Descripción:\n" + t["descripcion"] if t["descripcion"] else ""
    plazo = "El plazo máximo es de 2 días hábiles desde el ingreso. Para informar la gestión o la respuesta usá «Responder aquí»: queda registrada en el ticket."
    copia = [m for m in copia if m.strip().lower() != mail.lower()]
    adjuntos = []      # los archivos cargados con la consulta o el reclamo viajan en el mail
    for a in db.q("SELECT archivo, nombre FROM as_adjuntos WHERE ticket_id=? AND accion_id=0 ORDER BY id", (tid,)):
        ruta = os.path.join(DIR_EVIDENCIAS, a["archivo"])
        if re.fullmatch(r"[0-9a-f]{32}\.(pdf|png|jpg|xlsx|docx)", a["archivo"]) and os.path.isfile(ruta):
            with open(ruta, "rb") as f:
                adjuntos.append((a["nombre"], f.read()))
    con_adj = f"Archivos adjuntos a este mail: {', '.join(n for n, _ in adjuntos)}" if adjuntos else ""
    cola_adj = f", con {len(adjuntos)} archivo(s) adjunto(s)" if adjuntos else ""

    def al_terminar(estado):
        with db.tx() as c:
            _evento(c, tid, "sistema", "Mail de derivación" if estado == "enviado" else "Mail no enviado",
                    f"Se avisó por mail a {persona}, {copia_txt}{cola_adj}"
                    if estado == "enviado" else ("El envío de mails no está configurado" if estado == "sin configurar" else f"Falló el aviso por mail a {persona}"))

    enviar_mail([mail], f"Te derivaron {'la' if tipo == 'consulta' else 'el'} {tipo} {t['numero']}", "\n\n".join(x for x in (saludo, hecho, datos, desc, con_adj, plazo, "Responder aquí: " + enlace, "Atención al socio") if x),
                t["numero"], al_terminar=al_terminar, cc=copia, html_cuerpo=_html([saludo, hecho, datos, desc, con_adj, plazo], ("Responder aquí", enlace)), adjuntos=adjuntos)


# Adjuntos de las acciones: tipo permitido → comienzo que debe tener el contenido (no alcanza con la extensión).
# Los .xlsx y .docx son archivos comprimidos: empiezan con PK. No se aceptan los que llevan macros (.xlsm, .docm).
FIRMAS_ADJ = {"pdf": (b"%PDF-",), "png": (b"\x89PNG\r\n\x1a\n",), "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",),
              "xlsx": (b"PK\x03\x04",), "docx": (b"PK\x03\x04",)}
ADJ_MAX_POR_ACCION, ADJ_MAX_POR_TICKET = 3, 40
ADJ_TIPOS = "PDF, PNG, JPG, Excel (.xlsx) o Word (.docx)"


def _validar_adjuntos(archivos):
    """archivos = [(nombre, contenido)]. Devuelve [(extensión, nombre limpio, contenido)] o lanza ValueError."""
    archivos = [(n, c) for n, c in (archivos or []) if n]
    if len(archivos) > ADJ_MAX_POR_ACCION:
        raise ValueError(f"Se pueden adjuntar hasta {ADJ_MAX_POR_ACCION} archivos por vez.")
    listos = []
    for nombre, contenido in archivos:
        limpio = re.sub(r"[^\w .()-]", "_", os.path.basename(str(nombre).replace("\\", "/")))[:120]
        ext = limpio.rsplit(".", 1)[-1].lower() if "." in limpio else ""
        if ext not in FIRMAS_ADJ:
            raise ValueError(f"«{limpio}»: solo se aceptan archivos {ADJ_TIPOS}.")
        if not contenido:
            raise ValueError(f"«{limpio}» está vacío.")
        if len(contenido) > MAX_EVIDENCIA:
            raise ValueError(f"«{limpio}» supera los 5 MB.")
        if not any(contenido.startswith(f) for f in FIRMAS_ADJ[ext]):
            raise ValueError(f"El contenido de «{limpio}» no corresponde a su tipo de archivo.")
        listos.append(("jpg" if ext == "jpeg" else ext, limpio, contenido))
    return listos


def _guardar_adjuntos(c, tid, accion_id, listos):
    """Se llama dentro de la transacción que crea la acción. Nombre al azar en disco; el original queda solo como texto."""
    if not listos:
        return []
    if c.execute("SELECT COUNT(*) FROM as_adjuntos WHERE ticket_id=?", (tid,)).fetchone()[0] + len(listos) > ADJ_MAX_POR_TICKET:
        raise ValueError(f"Este ticket ya llegó al máximo de {ADJ_MAX_POR_TICKET} archivos adjuntos.")
    for ext, nombre, contenido in listos:
        archivo = f"{uuid.uuid4().hex}.{ext}"
        ruta = os.path.join(DIR_EVIDENCIAS, archivo)
        with open(ruta, "wb") as f:
            f.write(contenido)
        os.chmod(ruta, 0o600)
        c.execute("INSERT INTO as_adjuntos(accion_id, ticket_id, archivo, nombre, bytes, fecha) VALUES (?,?,?,?,?,?)",
                  (accion_id, tid, archivo, nombre, len(contenido), ahora_txt()))
    return [n for _, n, _ in listos]


def ruta_adjunto(aid):
    a = db.q1("SELECT a.archivo, a.nombre, t.numero FROM as_adjuntos a JOIN as_tickets t ON t.id=a.ticket_id WHERE a.id=?", (aid,))
    if not a or not re.fullmatch(r"[0-9a-f]{32}\.(pdf|png|jpg|xlsx|docx)", a["archivo"]):
        return None
    ruta = os.path.join(DIR_EVIDENCIAS, a["archivo"])
    return (ruta, a["nombre"] or a["archivo"], a["numero"]) if os.path.isfile(ruta) else None


def registrar_accion(tid, texto, usuario, archivos=None):
    texto = _txt(texto)
    if len(texto) < 5:
        raise ValueError("Detallá la acción (al menos 5 caracteres).")
    listos = _validar_adjuntos(archivos)
    with db.tx() as c:
        t = _abierto(c, tid)
        aid = c.execute("INSERT INTO as_acciones(ticket_id, fecha, usuario, texto) VALUES (?,?,?,?)", (tid, ahora_txt(), usuario, texto)).lastrowid
        nombres = _guardar_adjuntos(c, tid, aid, listos)
        c.execute("UPDATE as_tickets SET estatus='En tratamiento' WHERE id=?", (tid,))
        _evento(c, tid, usuario, "En tratamiento", texto + (" · adjuntos: " + ", ".join(nombres) if nombres else ""))
    return {"numero": t["numero"], "adjuntos": nombres}


def editar_accion(aid, texto, usuario):
    """Las acciones no se eliminan. Se puede corregir el texto: la fecha original no cambia y queda el texto anterior en la trazabilidad."""
    texto = _txt(texto)
    if len(texto) < 5:
        raise ValueError("Detallá la acción (al menos 5 caracteres).")
    with db.tx() as c:
        a = c.execute("SELECT * FROM as_acciones WHERE id=?", (aid,)).fetchone()
        if not a:
            raise LookupError("Acción inexistente.")
        t = _abierto(c, a["ticket_id"])
        if a["origen"] == "area":
            raise ValueError("Las respuestas que llegan del área no se modifican.")
        if a["texto"] == texto:
            raise ValueError("No cambiaste el texto.")
        c.execute("UPDATE as_acciones SET texto=?, editada=? WHERE id=?", (texto, ahora_txt(), aid))
        _evento(c, t["id"], usuario, "Acción modificada", f"Antes: «{a['texto']}» · Ahora: «{texto}»")
    return {"numero": t["numero"], "antes": a["texto"]}


FIRMAS = {"pdf": (b"%PDF-",), "png": (b"\x89PNG\r\n\x1a\n",), "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",)}


def _validar_evidencia(nombre, contenido):
    ext = (nombre or "").rsplit(".", 1)[-1].lower() if "." in (nombre or "") else ""
    if ext not in FIRMAS:
        raise ValueError("La evidencia debe ser un archivo PDF, PNG o JPG.")
    if not contenido:
        raise ValueError("El archivo de evidencia está vacío.")
    if len(contenido) > MAX_EVIDENCIA:
        raise ValueError("La evidencia supera los 5 MB.")
    if not any(contenido.startswith(f) for f in FIRMAS[ext]):
        raise ValueError("El contenido del archivo no corresponde a un PDF, PNG o JPG.")
    return "jpg" if ext == "jpeg" else ext


CIERRE_MAX_ADJ, CIERRE_MAX_BYTES = 5, 15 * 1024 * 1024      # lo que puede viajar en el mail al profesional


def cerrar_ticket(tid, respuesta, confirmado, nombre_archivo, contenido, usuario, url_base, enviar=(), enviar_evidencia=False):
    """enviar = ids de archivos del ticket que el operador eligió mandarle al profesional junto con la respuesta."""
    respuesta = _txt(respuesta, 2000)
    falta = []
    if len(respuesta) < 10:
        falta.append("detallá la respuesta dada al profesional (al menos 10 caracteres)")
    if not confirmado:
        falta.append("marcá que el interesado confirmó la recepción")
    en_el_momento = (db.q1("SELECT origen FROM as_tickets WHERE id=?", (tid,)) or {}).get("origen") in ORIGENES_EN_EL_MOMENTO
    if not nombre_archivo and not en_el_momento:        # presencial o por celular: la evidencia es opcional
        falta.append("adjuntá la evidencia")
    if falta:
        raise ValueError("No se puede cerrar: " + "; ".join(falta) + ".")
    archivo = ruta = None
    if nombre_archivo:
        ext = _validar_evidencia(nombre_archivo, contenido)
        archivo = f"{uuid.uuid4().hex}.{ext}"      # nombre al azar: el nombre original solo se guarda como texto
        ruta = os.path.join(DIR_EVIDENCIAS, archivo)
    else:
        enviar_evidencia = False
    token = secrets.token_urlsafe(16)
    with db.tx() as c:
        t = _abierto(c, tid)
        if ruta:
            with open(ruta, "wb") as f:
                f.write(contenido)
            os.chmod(ruta, 0o600)
        ahora = ahora_txt()
        vence = (datetime.now() + timedelta(days=ENCUESTA_DIAS)).strftime("%Y-%m-%d %H:%M:%S")
        p = c.execute("SELECT mail FROM as_profesionales WHERE cuenta=?", (t["cuenta"],)).fetchone()
        mail = (p["mail"] or "").strip() if p else ""
        con_mail = mail_valido(mail)
        nombre_limpio = re.sub(r"[^\w .()-]", "_", os.path.basename(nombre_archivo))[:120] if nombre_archivo else None
        elegidos = []
        for aid in dict.fromkeys(enviar or ()):
            a = c.execute("SELECT id, nombre, bytes FROM as_adjuntos WHERE id=? AND ticket_id=?", (aid, tid)).fetchone()
            if not a:
                raise ValueError("Uno de los archivos elegidos para el profesional no pertenece a este ticket.")
            elegidos.append(a)
        if len(elegidos) + bool(enviar_evidencia) > CIERRE_MAX_ADJ:
            raise ValueError(f"Se pueden enviar al profesional hasta {CIERRE_MAX_ADJ} archivos.")
        if sum(a["bytes"] or 0 for a in elegidos) + (len(contenido) if enviar_evidencia else 0) > CIERRE_MAX_BYTES:
            raise ValueError("Los archivos elegidos para el profesional superan los 15 MB en total: elegí menos.")
        c.execute("UPDATE as_adjuntos SET al_prof=NULL WHERE ticket_id=?", (tid,))
        for a in elegidos:
            c.execute("UPDATE as_adjuntos SET al_prof='1' WHERE id=?", (a["id"],))
        c.execute("UPDATE as_tickets SET evid_al_prof=? WHERE id=?", ("1" if enviar_evidencia else None, tid))
        nombres_env = [a["nombre"] for a in elegidos] + ([nombre_limpio] if enviar_evidencia else [])
        c.execute("UPDATE as_tickets SET estatus='Cerrado', fin=?, respuesta=?, evidencia_archivo=?, evidencia_nombre=?, cerrado_por=?, fb_hash=?, fb_vence=?, "
                  "mail_cierre=? WHERE id=?",
                  (ahora, respuesta, archivo, nombre_limpio, usuario, hashlib.sha256(token.encode()).hexdigest() if con_mail else None, vence if con_mail else None,
                   "pendiente" if con_mail else "sin mail válido", tid))
        _evento(c, tid, usuario, "Cerrado", f"{respuesta} · " + (f"evidencia: {nombre_limpio}" if nombre_limpio else f"sin evidencia (origen {t['origen'].lower()})")
                + (" · archivos para el profesional: " + ", ".join(nombres_env) if nombres_env else ""))
        if not con_mail:
            _evento(c, tid, "sistema", "Mail no enviado", "El profesional no tiene un mail válido en la base de profesionales")
    if con_mail:
        _enviar_cierre(t, respuesta, mail, token, url_base)
    return {"numero": t["numero"], "mail": con_mail, "enviados": nombres_env}


def _archivos_del_cierre(tid):
    """Archivos que el operador eligió mandarle al profesional al cerrar: [(nombre, contenido)]."""
    filas = db.q("SELECT archivo, nombre FROM as_adjuntos WHERE ticket_id=? AND al_prof='1' ORDER BY id", (tid,))
    t = db.q1("SELECT evidencia_archivo, evidencia_nombre, evid_al_prof FROM as_tickets WHERE id=?", (tid,))
    if t and t["evid_al_prof"] == "1" and t["evidencia_archivo"]:
        filas.append({"archivo": t["evidencia_archivo"], "nombre": t["evidencia_nombre"] or t["evidencia_archivo"]})
    salida = []
    for a in filas:
        ruta = os.path.join(DIR_EVIDENCIAS, a["archivo"])
        if re.fullmatch(r"[0-9a-f]{32}\.(pdf|png|jpg|xlsx|docx)", a["archivo"]) and os.path.isfile(ruta):
            with open(ruta, "rb") as f:
                salida.append((a["nombre"], f.read()))
    return salida


def _html(parrafos, boton=None):
    """Arma el cuerpo HTML de un mail. Cada párrafo llega como texto y se escapa acá; boton = (texto, url)."""
    cuerpo = "".join(f'<p style="margin:0 0 14px">{html.escape(p).replace(chr(10), "<br>")}</p>' for p in parrafos if p)
    if boton:
        cuerpo += (f'<p style="margin:6px 0 18px"><a href="{html.escape(boton[1], quote=True)}" style="display:inline-block;background:#2f4a6d;color:#ffffff;'
                   f'text-decoration:none;font-weight:bold;padding:11px 20px;border-radius:6px">{html.escape(boton[0])}</a></p>')
    return ('<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;line-height:1.5;color:#1f2733;max-width:560px">'
            + cuerpo + '<p style="margin:18px 0 0;color:#667085">Atención al socio · Colegio Médico del Sur del Chubut</p></div>')


def _enviar_cierre(t, respuesta, mail, token, url_base):
    tipo, tid = t["tipo"].lower(), t["id"]
    enlace = f"{url_base.rstrip('/')}/encuesta/{token}"
    saludo, hecho = f"Estimado/a {t['profesional']}:", f"Su {tipo} {t['numero']} fue {'cerrada y está resuelta' if tipo == 'consulta' else 'cerrado y está resuelto'}."
    pregunta = f"¿Cuál es su satisfacción con la gestión de su {tipo}? Puntúe del 1 (muy malo) al 5 (excelente) y, si quiere, deje un comentario."
    vale = f"El enlace vale por {ENCUESTA_DIAS} días y se puede usar una sola vez."
    adjuntos = _archivos_del_cierre(tid)
    con_adj = f"Archivos adjuntos a este mail: {', '.join(n for n, _ in adjuntos)}" if adjuntos else ""
    if con_adj:
        respuesta = respuesta + "\n\n" + con_adj
    texto = f"{saludo}\n\n{hecho}\n\nRespuesta:\n{respuesta}\n\n{pregunta}\n{enlace}\n\n{vale}\n\nAtención al socio"
    enviar_mail([mail], f"Su {tipo} {t['numero']} fue {'resuelta' if tipo == 'consulta' else 'resuelto'}", texto, t["numero"], al_terminar=lambda estado: _mail_cierre(tid, estado), adjuntos=adjuntos,
                html_cuerpo=_html([saludo, hecho, "Respuesta:\n" + respuesta, pregunta], ("Responder la encuesta", enlace)) .replace("</div>", f'<p style="margin:10px 0 0;color:#667085;font-size:12px">{html.escape(vale)}</p></div>'))


def reenviar_cierre(tid, usuario, url_base):
    """Vuelve a mandar el aviso de cierre de un ticket cuyo mail no salió. Genera un enlace de encuesta nuevo (el anterior deja de valer)."""
    if not mail_configurado():
        raise ValueError("El envío de mails no está configurado.")
    token = secrets.token_urlsafe(16)
    with db.tx() as c:
        t = c.execute("SELECT * FROM as_tickets WHERE id=?", (tid,)).fetchone()
        if not t:
            raise LookupError("Ticket inexistente.")
        t = dict(t)
        if t["estatus"] != "Cerrado":
            raise ValueError("El ticket todavía no está cerrado.")
        if t["mail_cierre"] == "enviado":
            raise ValueError("El mail de cierre de este ticket ya fue enviado.")
        if t["mail_cierre"] == "pendiente":
            raise ValueError("El mail de este ticket se está enviando. Esperá unos segundos y volvé a abrirlo.")
        p = c.execute("SELECT mail FROM as_profesionales WHERE cuenta=?", (t["cuenta"],)).fetchone()
        mail = (p["mail"] or "").strip() if p else ""
        if not mail_valido(mail):
            raise ValueError("El profesional no tiene un mail válido en la base de profesionales.")
        vence = (datetime.now() + timedelta(days=ENCUESTA_DIAS)).strftime("%Y-%m-%d %H:%M:%S")
        c.execute("UPDATE as_tickets SET fb_hash=?, fb_vence=?, mail_cierre='pendiente' WHERE id=?", (hashlib.sha256(token.encode()).hexdigest(), vence, tid))
        _evento(c, tid, usuario, "Reenvío del mail", "Se vuelve a enviar el aviso de cierre con la encuesta")
    _enviar_cierre(t, t["respuesta"] or "", mail, token, url_base)
    return {"numero": t["numero"]}


ERRORES_MAIL = {
    "SMTPAuthenticationError": "El servidor de correo rechazó el usuario o la contraseña (SMTP_USER / SMTP_PASSWORD).",
    "SSLCertVerificationError": "El certificado del servidor de correo no es válido o es de otro dominio: lo corrige el proveedor del correo.",
    "SSLError": "No se pudo establecer la conexión segura: revisá que SMTP_PORT sea 465 (SSL) o 587 (STARTTLS) según el servidor.",
    "TimeoutError": "El servidor de correo no responde: este servidor no llega a ese puerto, o SMTP_HOST / SMTP_PORT están mal.",
    "ConnectionRefusedError": "El servidor de correo rechazó la conexión en ese puerto (SMTP_PORT).",
    "gaierror": "No se encontró el servidor de correo: revisá SMTP_HOST.",
    "SMTPRecipientsRefused": "El servidor de correo rechazó la dirección de destino.",
    "SMTPSenderRefused": "El servidor de correo rechazó la dirección del remitente (SMTP_FROM).",
    "SMTPServerDisconnected": "El servidor de correo cortó la conexión: suele ser la contraseña incorrecta (SMTP_PASSWORD) o el puerto equivocado (465 es SSL, 587 es STARTTLS).",
}


def explicar_error(e):
    for clase in type(e).__mro__:
        if clase.__name__ in ERRORES_MAIL:
            return ERRORES_MAIL[clase.__name__]
    return "No se pudo enviar (" + type(e).__name__ + ")."


def mail_de_prueba(para):
    """Envía en el momento un mail de prueba y devuelve si salió; si falla, dice por qué en palabras simples."""
    para = _txt(para, 200)
    if not mail_valido(para):
        raise ValueError("Escribí una dirección de mail válida.")
    if not mail_configurado():
        raise ValueError("El envío de mails no está configurado.")
    estado, error = "enviado", ""
    try:
        _enviar([para], "Prueba de envío · Atención al socio",
                "Este es un mail de prueba de la aplicación del Colegio Médico.\n\nSi lo recibiste, el envío de mails de Atención al socio funciona.")
    except Exception as e:
        estado, error = "error", explicar_error(e)
    with db.tx() as c:
        c.execute("INSERT INTO as_mails(fecha, para, asunto, ref, estado, error) VALUES (?,?,?,?,?,?)", (ahora_txt(), para, "Prueba de envío", "prueba", estado, error))
    return {"enviado": estado == "enviado", "error": error, "para": para}


def _mail_cierre(tid, estado):
    with db.tx() as c:
        c.execute("UPDATE as_tickets SET mail_cierre=? WHERE id=?", (estado, tid))
        _evento(c, tid, "sistema", "Mail al profesional" if estado == "enviado" else "Mail no enviado",
                "Aviso de cierre con la encuesta de satisfacción" if estado == "enviado" else
                ("El envío de mails no está configurado" if estado == "sin configurar" else "Falló el envío del aviso de cierre"))


def ruta_evidencia(tid):
    t = db.q1("SELECT evidencia_archivo, evidencia_nombre, numero FROM as_tickets WHERE id=?", (tid,))
    if not t or not t["evidencia_archivo"] or not re.fullmatch(r"[0-9a-f]{32}\.(pdf|png|jpg)", t["evidencia_archivo"]):
        return None
    ruta = os.path.join(DIR_EVIDENCIAS, t["evidencia_archivo"])
    return (ruta, t["evidencia_nombre"] or t["evidencia_archivo"], t["numero"]) if os.path.isfile(ruta) else None


def listar_tickets(f):
    sql, par = "SELECT * FROM as_tickets WHERE 1=1", []
    if f.get("tipo") in TIPOS:
        sql, par = sql + " AND tipo=?", par + [f["tipo"]]
    if f.get("estatus") in ABIERTOS + ("Cerrado",):
        sql, par = sql + " AND estatus=?", par + [f["estatus"]]
    elif f.get("estatus") in ("Vencido", "Abiertos"):
        sql, par = sql + f" AND estatus IN ({','.join('?' * len(ABIERTOS))})", par + list(ABIERTOS)
    if f.get("area"):
        sql, par = sql + " AND area=?", par + [f["area"]]
    for k, op in (("desde", ">="), ("hasta", "<=")):
        if f.get(k):
            if not _RE_FECHA.match(f[k]):
                raise ValueError("Las fechas del filtro deben ser válidas.")
            sql, par = sql + f" AND SUBSTR(inicio, 1, 10) {op} ?", par + [f[k]]
    if f.get("q"):
        b = "%" + _txt(f["q"], 80).replace("%", "").replace("_", "") + "%"
        sql, par = sql + " AND (numero LIKE ? OR cuenta LIKE ? OR profesional LIKE ? OR categoria LIKE ? OR os LIKE ?)", par + [b] * 5
    fer, ahora = feriados(), datetime.now()
    filas = [_ver(t, fer, ahora) for t in db.q(sql + " ORDER BY id DESC", par)]
    con_novedad = {r["ticket_id"] for r in db.q("SELECT DISTINCT ticket_id FROM as_novedades WHERE leida_fecha IS NULL")}
    for t in filas:
        t["novedad"] = t["id"] in con_novedad
    if f.get("estatus") == "Vencido":
        filas = [t for t in filas if t["vencido"]]
    return filas


def detalle_ticket(tid):
    t = db.q1("SELECT * FROM as_tickets WHERE id=?", (tid,))
    if not t:
        raise LookupError("Ticket inexistente.")
    tiene = bool(t["evidencia_archivo"])
    t = _ver(t, feriados())
    t["tiene_evidencia"] = tiene
    p = db.q1("SELECT mail FROM as_profesionales WHERE cuenta=?", (t["cuenta"],))
    t["mail_ok"] = bool(p and mail_valido(p["mail"]))
    t["eventos"] = db.q("SELECT fecha, usuario, tipo, detalle FROM as_eventos WHERE ticket_id=? ORDER BY id", (tid,))
    t["acciones"] = db.q("SELECT id, fecha, usuario, texto, editada, origen FROM as_acciones WHERE ticket_id=? ORDER BY id", (tid,))
    adj = {}
    for a in db.q("SELECT id, accion_id, nombre, bytes FROM as_adjuntos WHERE ticket_id=? ORDER BY id", (tid,)):
        adj.setdefault(a["accion_id"], []).append({"id": a["id"], "nombre": a["nombre"], "bytes": a["bytes"]})
    for a in t["acciones"]:
        a["adjuntos"] = adj.get(a["id"], [])
    t["adjuntos"] = adj.get(0, [])
    t["enviados_al_prof"] = [a["nombre"] for a in db.q("SELECT nombre FROM as_adjuntos WHERE ticket_id=? AND al_prof='1' ORDER BY id", (tid,))] \
        + ([t["evidencia_nombre"]] if t.get("evid_al_prof") == "1" and t.get("evidencia_nombre") else [])
    t["novedades"] = db.scalar("SELECT COUNT(*) FROM as_novedades WHERE ticket_id=? AND leida_fecha IS NULL", (tid,))
    t["espera_respuesta"] = bool(t["abierto"] and t.get("resp_persona") and (t.get("resp_vence") or "") > ahora_txt())
    return t


MESES_CORTOS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def _evolucion(ts, desde, hasta):
    """Consultas y reclamos ingresados a lo largo del período: día por día si el período cae dentro de un solo mes; si abarca
    varios meses, mes por mes."""
    d0, d1 = datetime.strptime(desde, "%Y-%m-%d").date(), datetime.strptime(hasta, "%Y-%m-%d").date()
    paso = "dia" if (d0.year, d0.month) == (d1.year, d1.month) else "mes"
    clave = (lambda d: d) if paso == "dia" else (lambda d: d.replace(day=1))
    cubos, d = {}, d0
    while d <= d1:
        cubos.setdefault(clave(d), [0, 0])
        d += timedelta(days=1)
    for t in ts:
        k = clave(datetime.strptime(t["inicio"][:10], "%Y-%m-%d").date())
        if k in cubos:
            cubos[k][t["tipo"] == "Reclamo"] += 1
    varios = d0.year != d1.year
    rot = (lambda k: str(k.day)) if paso == "dia" else (lambda k: MESES_CORTOS[k.month - 1] + (f" {k.year % 100:02d}" if varios else ""))
    return {"paso": paso, "puntos": [{"rotulo": rot(k), "consultas": v[0], "reclamos": v[1]} for k, v in sorted(cubos.items())]}


def panel(desde="", hasta=""):
    """Lo que ingresó y se resolvió se cuenta dentro del período (por defecto, el mes en curso). Los tickets abiertos, los vencidos
    y las listas de pendientes son siempre la foto de hoy, sin importar el período."""
    hoy = datetime.now().date()
    desde, hasta = str(desde or "").strip() or hoy.replace(day=1).isoformat(), str(hasta or "").strip() or hoy.isoformat()
    desde, hasta = _fecha_dia(desde, "la fecha inicial"), _fecha_dia(hasta, "la fecha final")
    if desde > hasta:
        raise ValueError("La fecha inicial no puede ser posterior a la final.")
    if int(hasta[:4]) - int(desde[:4]) > 6:
        raise ValueError("El período no puede superar los 6 años.")
    todos = listar_tickets({})
    ts = [t for t in todos if desde <= t["inicio"][:10] <= hasta]
    abi, cer = [t for t in todos if t["abierto"]], [t for t in ts if not t["abierto"]]
    prom = lambda xs, k: (sum(t[k] for t in xs) / len(xs)) if xs else 0

    def top(xs, clave, n=5):
        m = {}
        for t in xs:
            m[clave(t)] = m.get(clave(t), 0) + 1
        return sorted(m.items(), key=lambda kv: (-kv[1], kv[0]))[:n]

    def reparto(campo, vacio, n=8):
        """Tickets por especialidad u obra social, separados en consultas y reclamos. Los que no entran en los n primeros van a «Otras»."""
        m = {}
        for t in ts:
            fila = m.setdefault((t[campo] or "").strip() or vacio, [0, 0])
            fila[t["tipo"] == "Reclamo"] += 1
        orden = sorted(m.items(), key=lambda kv: (-(kv[1][0] + kv[1][1]), kv[0]))
        filas = [{"nombre": k, "consultas": v[0], "reclamos": v[1]} for k, v in orden[:n]]
        if len(orden) > n:
            filas.append({"nombre": f"Otras ({len(orden) - n})", "consultas": sum(v[0] for _, v in orden[n:]), "reclamos": sum(v[1] for _, v in orden[n:]), "otras": True})
        return filas

    unicas = lambda tipo: len({(t["cuenta"], t["categoria"]) for t in ts if t["tipo"] == tipo})
    por_area = {}
    for t in abi:
        por_area.setdefault(t["area"], []).append(t["tardanza_seg"])
    mora = sorted(({"area": a, "seg": sum(v) / len(v), "abiertos": len(v)} for a, v in por_area.items()), key=lambda x: -x["seg"])[:5]
    notas = [t["fb_nota"] for t in ts if t["fb_nota"]]
    area_top = top(ts, lambda t: t["area"], 1)
    corto = lambda t: {k: t[k] for k in ("id", "numero", "tipo", "profesional", "categoria", "area", "estatus", "tardanza_seg", "vencido", "por_vencer", "inicio")}
    return {
        "consultas": unicas("Consulta"), "contactos_consultas": sum(t["veces"] for t in ts if t["tipo"] == "Consulta"),
        "reclamos": unicas("Reclamo"), "contactos_reclamos": sum(t["veces"] for t in ts if t["tipo"] == "Reclamo"),
        "respuesta_seg": prom(cer, "tardanza_seg"), "cerrados": len(cer), "abiertos": len(abi), "vencidos": sum(t["vencido"] for t in abi),
        "por_vencer": sum(1 for t in abi if t["por_vencer"] and not t["vencido"]),
        "mora_seg": prom(abi, "tardanza_seg"), "area_top": {"area": area_top[0][0], "tickets": area_top[0][1]} if area_top else None,
        "pendientes": [{"tema": k[0], "tipo": k[1], "tickets": n} for k, n in top(abi, lambda t: (t["categoria"], t["tipo"]))],
        "mora_areas": mora, "novedades": novedades(),
        "desde": desde, "hasta": hasta, "evolucion": _evolucion(ts, desde, hasta),
        "devoluciones": db.scalar("SELECT COUNT(*) FROM as_devoluciones WHERE SUBSTR(solicitud, 1, 10) BETWEEN ? AND ?", (desde, hasta)),
        "por_especialidad": reparto("especialidad", "Sin especialidad"), "por_os": reparto("os", "Sin obra social"),
        "ultimos": [corto(t) for t in sorted(abi, key=lambda t: t["inicio"], reverse=True)[:5]],
        "mas_vencidos": [corto(t) for t in sorted((t for t in abi if t["vencido"]), key=lambda t: -t["habil_seg"])[:5]],
        "satisfaccion": {"promedio": sum(notas) / len(notas) if notas else None, "respuestas": len(notas), "por_nota": {n: notas.count(n) for n in (5, 4, 3, 2, 1)}},
    }


# ───────────────────────── encuesta de satisfacción (pública, con enlace de un solo uso) ─────────────────────────

def _por_token(c, token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token or ""):
        return None
    return c.execute("SELECT id, numero, tipo, fb_vence, fb_nota FROM as_tickets WHERE fb_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()


def encuesta_info(token):
    """Solo dice a qué ticket corresponde y si todavía se puede responder: no muestra ningún otro dato."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token or ""):
        return None
    t = db.q1("SELECT numero, tipo, fb_vence, fb_nota FROM as_tickets WHERE fb_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
    if not t:
        return None
    return {"numero": t["numero"], "tipo": t["tipo"], "respondida": t["fb_nota"] is not None, "vencida": t["fb_vence"] < ahora_txt()}


def encuesta_responder(token, nota, comentario):
    try:
        nota = int(nota)
    except (TypeError, ValueError):
        nota = 0
    if nota not in (1, 2, 3, 4, 5):
        raise ValueError("Elegí un puntaje del 1 al 5.")
    with db.tx() as c:
        t = _por_token(c, token)
        if not t:
            raise LookupError("El enlace no es válido.")
        if t["fb_nota"] is not None:
            raise ValueError("Esta encuesta ya fue respondida. ¡Gracias!")
        if t["fb_vence"] < ahora_txt():
            raise ValueError("El enlace de la encuesta venció.")
        c.execute("UPDATE as_tickets SET fb_nota=?, fb_comentario=?, fb_fecha=? WHERE id=?", (nota, _txt(comentario, 500), ahora_txt(), t["id"]))
        _evento(c, t["id"], "profesional", "Encuesta respondida", f"Puntaje {nota} de 5")
    return {"numero": t["numero"], "nota": nota}


# ───────────────────────── respuesta del área derivada (pública, con el enlace del mail de derivación) ─────────────────────────

def _por_respuesta(c, token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token or ""):
        return None
    return c.execute("SELECT id, numero, tipo, estatus, resp_vence, resp_persona FROM as_tickets WHERE resp_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()


def respuesta_info(token):
    """Solo dice a qué ticket corresponde, quién responde y si todavía se puede responder."""
    with db.tx() as c:
        t = _por_respuesta(c, token)
        if not t:
            return None
        return {"numero": t["numero"], "tipo": t["tipo"], "persona": t["resp_persona"],
                "abierto": t["estatus"] in ABIERTOS, "vencido": t["resp_vence"] < ahora_txt()}


def respuesta_registrar(token, texto, archivos=None):
    """La respuesta queda como una acción del ticket (no se puede corregir ni borrar) y como novedad para Atención al socio."""
    texto = _txt(texto)
    if len(texto) < 5:
        raise ValueError("Escribí la respuesta (al menos 5 caracteres).")
    listos = _validar_adjuntos(archivos)
    with db.tx() as c:
        t = _por_respuesta(c, token)
        if not t:
            raise LookupError("El enlace no es válido o fue reemplazado por una derivación posterior.")
        if t["estatus"] not in ABIERTOS:
            raise ValueError("Este ticket ya fue cerrado: no admite más respuestas.")
        if t["resp_vence"] < ahora_txt():
            raise ValueError("El enlace para responder venció.")
        if c.execute("SELECT COUNT(*) FROM as_acciones WHERE ticket_id=? AND origen='area'", (t["id"],)).fetchone()[0] >= RESPUESTAS_MAX:
            raise ValueError("Se alcanzó el máximo de respuestas para este ticket. Comunicate con Atención al socio.")
        ahora, persona = ahora_txt(), t["resp_persona"]
        aid = c.execute("INSERT INTO as_acciones(ticket_id, fecha, usuario, texto, origen) VALUES (?,?,?,?,'area')", (t["id"], ahora, persona, texto)).lastrowid
        nombres = _guardar_adjuntos(c, t["id"], aid, listos)
        cola = f" · {len(nombres)} archivo(s) adjunto(s)" if nombres else ""
        c.execute("UPDATE as_tickets SET estatus='En tratamiento' WHERE id=?", (t["id"],))
        c.execute("INSERT INTO as_novedades(ticket_id, fecha, persona, texto) VALUES (?,?,?,?)", (t["id"], ahora, persona, texto + cola))
        _evento(c, t["id"], persona, "Respuesta del área", texto + (" · adjuntos: " + ", ".join(nombres) if nombres else ""))
    return {"numero": t["numero"], "persona": persona, "adjuntos": nombres}


def respuesta_de_tarea(ticket_id, persona, texto):
    """La persona derivada finalizó su tarea en Seguimiento de tareas: lo que escribió queda en el ticket igual que si respondiera desde el mail."""
    with db.tx() as c:
        t = c.execute("SELECT * FROM as_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t or t["estatus"] not in ABIERTOS:
            return None
        ahora = ahora_txt()
        c.execute("INSERT INTO as_acciones(ticket_id, fecha, usuario, texto, origen) VALUES (?,?,?,?,'area')", (ticket_id, ahora, persona, texto))
        c.execute("UPDATE as_tickets SET estatus='En tratamiento' WHERE id=?", (ticket_id,))
        c.execute("INSERT INTO as_novedades(ticket_id, fecha, persona, texto) VALUES (?,?,?,?)", (ticket_id, ahora, persona, texto))
        _evento(c, ticket_id, persona, "Respuesta del área", texto + " · respondida desde Seguimiento de tareas")
    return t["numero"]


def novedades():
    """Respuestas del área que Atención al socio todavía no vio."""
    return db.q("SELECT n.id, n.ticket_id, n.fecha, n.persona, SUBSTR(n.texto, 1, 200) AS texto, t.numero, t.tipo, t.profesional FROM as_novedades n "
                "JOIN as_tickets t ON t.id=n.ticket_id WHERE n.leida_fecha IS NULL ORDER BY n.id DESC LIMIT 50")


def novedades_leidas(tid, usuario):
    with db.tx() as c:
        n = c.execute("UPDATE as_novedades SET leida_por=?, leida_fecha=? WHERE ticket_id=? AND leida_fecha IS NULL", (usuario, ahora_txt(), tid)).rowcount
    return {"leidas": n}


# ───────────────────────── padrón de profesionales ─────────────────────────

CAMPOS_PROF = {"cuenta": 20, "nombre": 160, "perfil": 60, "mail": 200, "telefono": 60, "cuit": 11, "especialidad": 120, "arancel": 10, "resp_fiscal": 60}


def listar_profesionales(q=""):
    sql, par = "SELECT * FROM as_profesionales", []
    if q:
        b = "%" + _txt(q, 80).replace("%", "").replace("_", "") + "%"
        sql, par = sql + " WHERE cuenta LIKE ? OR nombre LIKE ? OR cuit LIKE ? OR mail LIKE ? OR especialidad LIKE ?", [b] * 5
    filas = db.q(sql + " ORDER BY nombre", par)
    for f in filas:
        f["mail_ok"] = mail_valido(f["mail"])
    return filas


def guardar_profesional(pid, d):
    """Alta (pid = None) o modificación. Devuelve los cambios dato por dato, para la auditoría."""
    v = {k: _txt(d.get(k), n) for k, n in CAMPOS_PROF.items()}
    v["cuenta"], v["cuit"] = v["cuenta"].upper(), re.sub(r"\D", "", str(d.get("cuit") or ""))
    if not v["cuenta"] or not re.fullmatch(r"[A-Z0-9._-]{1,20}", v["cuenta"]):
        raise ValueError("La cuenta es obligatoria (letras y números, sin espacios).")
    if len(v["nombre"]) < 3:
        raise ValueError("El nombre es obligatorio.")
    if v["mail"] and not mail_valido(v["mail"]):
        raise ValueError("El mail no es válido. Si tiene varios, dejá solo el principal.")
    if v["cuit"] and len(v["cuit"]) != 11:
        raise ValueError("El CUIT debe tener 11 dígitos.")
    with db.tx() as c:
        otro = c.execute("SELECT id FROM as_profesionales WHERE UPPER(cuenta)=? AND id<>?", (v["cuenta"], pid or 0)).fetchone()
        if otro:
            raise ValueError(f"Ya hay un profesional con la cuenta {v['cuenta']}.")
        if pid is None:
            c.execute(f"INSERT INTO as_profesionales({','.join(v)}, actualizado) VALUES ({','.join('?' * len(v))}, ?)", list(v.values()) + [ahora_txt()])
            return {"cuenta": v["cuenta"], "nombre": v["nombre"], "alta": True, "cambios": {}}
        antes = c.execute("SELECT * FROM as_profesionales WHERE id=?", (pid,)).fetchone()
        if not antes:
            raise LookupError("Profesional inexistente.")
        cambios = {k: {"antes": antes[k] or "", "despues": x} for k, x in v.items() if (antes[k] or "") != x}
        if not cambios:
            raise ValueError("No cambiaste ningún dato.")
        c.execute(f"UPDATE as_profesionales SET {','.join(k + '=?' for k in v)}, actualizado=? WHERE id=?", list(v.values()) + [ahora_txt(), pid])
        if "cuenta" in cambios or "nombre" in cambios or "especialidad" in cambios:      # los tickets abiertos siguen al profesional
            c.execute(f"UPDATE as_tickets SET cuenta=?, profesional=?, especialidad=? WHERE cuenta=? AND estatus IN ({','.join('?' * len(ABIERTOS))})",
                      (v["cuenta"], v["nombre"], v["especialidad"], antes["cuenta"], *ABIERTOS))
    return {"cuenta": v["cuenta"], "nombre": v["nombre"], "alta": False, "cambios": cambios}


def aplicar_arca(pid, r):
    """Guarda lo que informó ARCA para un profesional. Devuelve el cambio de responsabilidad fiscal, si lo hubo."""
    with db.tx() as c:
        p = c.execute("SELECT cuenta, nombre, resp_fiscal FROM as_profesionales WHERE id=?", (pid,)).fetchone()
        if not p:
            return None
        nueva = r["resp_fiscal"] or p["resp_fiscal"] or ""
        c.execute("UPDATE as_profesionales SET resp_fiscal=?, arca_estado=?, cat_monotributo=?, arca_fecha=? WHERE id=?",
                  (nueva, r["estado"], r["categoria_monotributo"], ahora_txt(), pid))
    if norm(p["resp_fiscal"]) != norm(nueva):
        return {"cuenta": p["cuenta"], "profesional": p["nombre"], "antes": p["resp_fiscal"] or "", "despues": nueva}
    return None


# ───────────────────────── avisos y devoluciones ─────────────────────────

def _fecha_dia(v, rotulo):
    v = str(v or "").strip()
    if not _RE_FECHA.match(v):
        raise ValueError(f"Cargá {rotulo}.")
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"La fecha de {rotulo} no es válida.") from None
    return v


def crear_aviso(d, usuario):
    tipo = d.get("tipo")
    if tipo not in TIPOS_AVISO:
        raise ValueError("Elegí el tipo de aviso.")
    v = {"cuenta": None, "profesional": None, "os": None, "periodo": None, "vence": None, "ref_fin": None, "fecha_pago": None, "asunto": None, "detalle": None}
    with db.tx() as c:
        if tipo in AVISOS_LIBRES:
            v["asunto"], v["detalle"] = _txt(d.get("asunto"), 150), _txt(d.get("detalle"), 2000)
            if tipo == TIPOS_AVISO[4] and not v["asunto"]:
                raise ValueError("Indicá el asunto del aviso.")
            if len(v["detalle"] or "") < 10:
                raise ValueError("Escribí lo que hay que comunicar (al menos 10 caracteres).")
            if d.get("cuenta"):
                p = _prof(c, d.get("cuenta"))
                v["cuenta"], v["profesional"] = p["cuenta"], p["nombre"]
            if d.get("os"):
                os_, _, _ = _obra(c, d.get("os"))
                v["os"] = None if os_ == SIN_OS else os_
        elif tipo != TIPOS_AVISO[2]:
            p = _prof(c, d.get("cuenta"))
            v["cuenta"], v["profesional"] = p["cuenta"], p["nombre"]
        if tipo not in AVISOS_LIBRES and tipo != TIPOS_AVISO[1]:
            os_, _, _ = _obra(c, d.get("os"))
            if os_ == SIN_OS:
                raise ValueError("Elegí la obra social.")
            v["os"] = os_
        if tipo == TIPOS_AVISO[0]:
            if not _RE_PERIODO.match(str(d.get("periodo") or "")):
                raise ValueError("El período debe tener el formato MM/AAAA.")
            v["periodo"] = d["periodo"]
        if tipo == TIPOS_AVISO[1]:
            v["vence"] = _fecha_dia(d.get("vence"), "la fecha de vencimiento")
        if tipo == TIPOS_AVISO[2]:
            v["ref_fin"] = _txt(d.get("ref_fin"), 120)
            if not v["ref_fin"]:
                raise ValueError("Indicá el referente del financiador que lo informa.")
            v["fecha_pago"] = _fecha_dia(d.get("fecha_pago"), "la fecha de pago informada")
        numero = _numero(c, "as_avisos", "N")
        c.execute("INSERT INTO as_avisos(numero, tipo, cuenta, profesional, os, periodo, vence, ref_fin, fecha_pago, asunto, detalle, inicio, creado_por) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (numero, tipo, v["cuenta"], v["profesional"], v["os"], v["periodo"], v["vence"], v["ref_fin"], v["fecha_pago"], v["asunto"], v["detalle"], ahora_txt(), usuario))
    return {"numero": numero, **{k: x for k, x in v.items() if x}}


def finalizar_aviso(aid, usuario):
    with db.tx() as c:
        a = c.execute("SELECT * FROM as_avisos WHERE id=?", (aid,)).fetchone()
        if not a:
            raise LookupError("Aviso inexistente.")
        if a["fin"]:
            raise ValueError("Ese aviso ya está finalizado.")
        _exigir_notif(a)
        c.execute("UPDATE as_avisos SET fin=?, cerrado_por=? WHERE id=?", (ahora_txt(), usuario, aid))
    return {"numero": a["numero"], "tipo": a["tipo"]}


def listar_avisos():
    return db.q("SELECT * FROM as_avisos ORDER BY id DESC")


# ── Notificación por mail: obligatoria para finalizar un aviso o cerrar una devolución ──

def _exigir_notif(x):
    if not x["notif_fecha"]:
        raise ValueError(f"Falta notificar por mail {x['numero']}: sin la notificación no se puede cerrar.")
    if x["notif_estado"] == "error":
        raise ValueError(f"El mail de notificación de {x['numero']} no salió. Volvé a notificar antes de cerrar.")


def _dma(f):
    return f"{f[8:10]}/{f[5:7]}/{f[:4]}"


def _texto_notif(clase, x):
    """Asunto y párrafos del mail de notificación."""
    saludo = f"Estimado/a {x['profesional']}:" if x["profesional"] else "Estimados:"
    if clase == "devolucion":
        return (f"Devolución de facturación {x['numero']} · {x['os']} {x['periodo']}",
                [saludo, f"Le informamos que {x['os']} devolvió facturación suya del período {x['periodo']}.", f"Motivo: {x['motivo']}",
                 "Puede pasar a retirarla por el Colegio. Al retirarla le pediremos nombre y mail de quien retira.", f"Referencia: {x['numero']}"])
    if x["tipo"] == TIPOS_AVISO[0]:
        return (f"Pedido de factura de ARCA · {x['os']} {x['periodo']}",
                [saludo, f"Le solicitamos que nos envíe la factura de ARCA correspondiente a {x['os']}, período {x['periodo']}.", f"Referencia: {x['numero']}"])
    if x["tipo"] == TIPOS_AVISO[1]:
        return ("Vencimiento de su matrícula provincial",
                [saludo, f"Le recordamos que su matrícula provincial vence el {_dma(x['vence'])}. Le pedimos que nos acerque la renovación para mantener sus datos al día.",
                 f"Referencia: {x['numero']}"])
    if x["tipo"] in AVISOS_LIBRES:
        nov = x["tipo"] == TIPOS_AVISO[3]
        asunto = " · ".join(t for t in ("Novedad de obra social" if nov else "", x.get("os") or "", x.get("asunto") or "") if t) or "Aviso"
        return (asunto, [saludo, (f"Le comunicamos una novedad informada por {x['os']}:" if x.get("os") else "Le comunicamos la siguiente novedad:") if nov else "Le comunicamos lo siguiente:",
                         x.get("detalle") or "", f"Referencia: {x['numero']}"])
    return (f"Fecha de pago informada · {x['os']}",
            [saludo, f"{x['os']} informó, a través de {x['ref_fin']}, que la fecha de pago es el {_dma(x['fecha_pago'])}.", f"Referencia: {x['numero']}"])


def _notif_estado(tabla, xid, estado):
    with db.tx() as c:
        c.execute(f"UPDATE {tabla} SET notif_estado=? WHERE id=?", (estado, xid))


def notificar(clase, xid, mail, usuario):
    """Manda el mail de notificación y deja constancia de cuándo, a qué mail y quién lo mandó. Si no se indica un mail, va al del padrón."""
    tabla = {"aviso": "as_avisos", "devolucion": "as_devoluciones"}[clase]
    if not mail_configurado():
        raise ValueError("El envío de mails no está configurado: no se puede notificar.")
    mail = str(mail or "").strip()[:160]
    with db.tx() as c:
        x = c.execute(f"SELECT * FROM {tabla} WHERE id=?", (xid,)).fetchone()
        if not x:
            raise LookupError("Aviso inexistente." if clase == "aviso" else "Devolución inexistente.")
        x = dict(x)
        if x.get("fin") or x.get("retiro"):
            raise ValueError("Ya está cerrado: no se puede notificar.")
        if not mail and x["cuenta"]:
            p = c.execute("SELECT mail FROM as_profesionales WHERE UPPER(cuenta)=?", (x["cuenta"].upper(),)).fetchone()
            mail = (p["mail"] or "").strip() if p else ""
            if not mail_valido(mail):
                raise ValueError("El profesional no tiene un mail válido en el padrón: escribí el mail al que hay que notificar.")
        if not mail_valido(mail):
            raise ValueError("Indicá un mail válido para notificar.")
        ahora = ahora_txt()
        c.execute(f"UPDATE {tabla} SET notif_fecha=?, notif_mail=?, notif_por=?, notif_estado='enviando' WHERE id=?", (ahora, mail, usuario, xid))
        if clase == "devolucion":
            c.execute("INSERT INTO as_gestiones(devolucion_id, fecha, usuario, texto) VALUES (?,?,?,?)", (xid, ahora, usuario, f"Notificado por mail a {mail}"))
    asunto, parrafos = _texto_notif(clase, x)
    enviar_mail([mail], asunto, "\n\n".join(parrafos + ["Atención al socio · Colegio Médico del Sur del Chubut"]), x["numero"],
                al_terminar=lambda estado: _notif_estado(tabla, xid, estado), html_cuerpo=_html(parrafos))
    return {"numero": x["numero"], "mail": mail}


def crear_devolucion(d, usuario):
    if not _RE_PERIODO.match(str(d.get("periodo") or "")):
        raise ValueError("El período debe tener el formato MM/AAAA.")
    motivo = _txt(d.get("motivo"))
    if len(motivo) < 5:
        raise ValueError("Detallá el motivo de la devolución.")
    with db.tx() as c:
        p = _prof(c, d.get("cuenta"))
        os_, _, _ = _obra(c, d.get("os"))
        if os_ == SIN_OS:
            raise ValueError("Elegí la obra social.")
        numero = _numero(c, "as_devoluciones", "D")
        c.execute("INSERT INTO as_devoluciones(numero, cuenta, profesional, os, periodo, motivo, solicitud, creado_por) VALUES (?,?,?,?,?,?,?,?)",
                  (numero, p["cuenta"], p["nombre"], os_, d["periodo"], motivo, ahora_txt(), usuario))
    return {"numero": numero, "cuenta": p["cuenta"], "os": os_, "periodo": d["periodo"]}


def _dev_abierta(c, did):
    d = c.execute("SELECT * FROM as_devoluciones WHERE id=?", (did,)).fetchone()
    if not d:
        raise LookupError("Devolución inexistente.")
    if d["retiro"]:
        raise ValueError("Esa devolución ya está cerrada.")
    return d


def agregar_gestion(did, texto, usuario):
    texto = _txt(texto)
    if len(texto) < 5:
        raise ValueError("Detallá la gestión.")
    with db.tx() as c:
        d = _dev_abierta(c, did)
        c.execute("INSERT INTO as_gestiones(devolucion_id, fecha, usuario, texto) VALUES (?,?,?,?)", (did, ahora_txt(), usuario, texto))
    return {"numero": d["numero"]}


RETIRO_MAX = 100      # devoluciones que se pueden cerrar de una vez


def registrar_retiro(ids, fecha, nombre, mail, usuario):
    """Cierra una o varias devoluciones con la fecha de retiro y los datos de quien retiró (obligatorios: es la constancia).
    Si alguna no se puede cerrar, no se cierra ninguna."""
    try:
        ids = list(dict.fromkeys(int(i) for i in (ids or [])))
    except (TypeError, ValueError):
        raise ValueError("Selección de devoluciones inválida.") from None
    if not ids:
        raise ValueError("Tildá al menos una devolución.")
    if len(ids) > RETIRO_MAX:
        raise ValueError(f"Se pueden cerrar hasta {RETIRO_MAX} devoluciones por vez.")
    fecha = _fecha_dia(fecha, "la fecha de retiro")
    nombre, mail = _txt(nombre, 120), str(mail or "").strip()[:160]
    if len(nombre) < 3:
        raise ValueError("Indicá el nombre y apellido de quien retira.")
    if not mail_valido(mail):
        raise ValueError("Indicá un mail válido de quien retira.")
    if fecha > datetime.now().strftime("%Y-%m-%d"):
        raise ValueError("La fecha de retiro no puede ser futura.")
    ahora, cerradas = ahora_txt(), []
    with db.tx() as c:
        for did in ids:
            d = _dev_abierta(c, did)
            _exigir_notif(d)
            if fecha < d["solicitud"][:10]:
                raise ValueError(f"La fecha de retiro no puede ser anterior a la solicitud de {d['numero']} ({d['solicitud'][8:10]}/{d['solicitud'][5:7]}/{d['solicitud'][:4]}).")
            c.execute("UPDATE as_devoluciones SET retiro=?, cerrado_por=?, retira_nombre=?, retira_mail=?, retiro_registrado=? WHERE id=?",
                      (fecha, usuario, nombre, mail, ahora, did))
            c.execute("INSERT INTO as_gestiones(devolucion_id, fecha, usuario, texto) VALUES (?,?,?,?)",
                      (did, ahora, usuario, f"Retiro registrado: retiró {nombre} ({mail}) el {fecha[8:10]}/{fecha[5:7]}/{fecha[:4]}"))
            cerradas.append(d["numero"])
    return {"numeros": cerradas, "retiro": fecha, "retira_nombre": nombre, "retira_mail": mail}


def listar_devoluciones():
    filas = db.q("SELECT * FROM as_devoluciones ORDER BY id DESC")
    gest = {}
    for g in db.q("SELECT devolucion_id, fecha, usuario, texto FROM as_gestiones ORDER BY id"):
        gest.setdefault(g["devolucion_id"], []).append(g)
    for f in filas:
        f["gestiones"] = gest.get(f["id"], [])
    return filas


# ───────────────────────── configuración ─────────────────────────

def config():
    return {"areas": db.q("SELECT id, nombre FROM as_areas ORDER BY nombre"),
            "personas": db.q("SELECT id, area, nombre, cargo, mail, activo FROM as_personas ORDER BY area, nombre"),
            "categorias": db.q("SELECT id, nombre, area, activo FROM as_categorias ORDER BY nombre"),
            "feriados": db.q("SELECT fecha, nombre FROM as_feriados ORDER BY fecha"),
            "jefatura_mail": db.scalar("SELECT valor FROM as_config WHERE clave='jefatura_mail'") or "",
            "profesionales": db.scalar("SELECT COUNT(*) FROM as_profesionales"),
            "sin_mail": sum(not mail_valido(p["mail"]) for p in db.q("SELECT mail FROM as_profesionales")),
            "mail_configurado": mail_configurado(), "mail_desde": os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER", "")}


def guardar_persona(d):
    area, nombre = _txt(d.get("area"), 80), _txt(d.get("nombre"), 160)
    mail = _txt(d.get("mail"), 200)
    if not nombre:
        raise ValueError("El nombre es obligatorio.")
    if mail and not mail_valido(mail):
        raise ValueError("El mail no es válido.")
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM as_areas WHERE nombre=?", (area,)).fetchone():
            raise ValueError("Elegí un área de la lista.")
        val = (area, nombre, _txt(d.get("cargo"), 60), mail, 1 if d.get("activo", True) else 0)
        try:
            if d.get("id"):
                c.execute("UPDATE as_personas SET area=?, nombre=?, cargo=?, mail=?, activo=? WHERE id=?", val + (int(d["id"]),))
            else:
                c.execute("INSERT INTO as_personas(area, nombre, cargo, mail, activo) VALUES (?,?,?,?,?)", val)
        except Exception as e:
            if "UNIQUE" in str(e):
                raise ValueError("Esa persona ya está cargada en esa área.") from None
            raise
    return {"area": area, "nombre": nombre}


def guardar_categoria(d):
    nombre, area = _txt(d.get("nombre"), 200), _txt(d.get("area"), 80)
    if len(nombre) < 4:
        raise ValueError("Escribí el nombre de la categoría.")
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM as_areas WHERE nombre=?", (area,)).fetchone():
            raise ValueError("Elegí el área referente.")
        try:
            if d.get("id"):
                c.execute("UPDATE as_categorias SET nombre=?, area=?, activo=? WHERE id=?", (nombre, area, 1 if d.get("activo", True) else 0, int(d["id"])))
            else:
                c.execute("INSERT INTO as_categorias(nombre, area) VALUES (?,?)", (nombre, area))
        except Exception as e:
            if "UNIQUE" in str(e):
                raise ValueError("Ya existe una categoría con ese nombre.") from None
            raise
    return {"nombre": nombre, "area": area}


def guardar_area(nombre):
    nombre = _txt(nombre, 80)
    if len(nombre) < 3:
        raise ValueError("Escribí el nombre del área.")
    with db.tx() as c:
        if c.execute("SELECT 1 FROM as_areas WHERE LOWER(nombre)=LOWER(?)", (nombre,)).fetchone():
            raise ValueError("Esa área ya existe.")
        c.execute("INSERT INTO as_areas(nombre) VALUES (?)", (nombre,))
    return {"nombre": nombre}


def guardar_feriado(fecha, nombre, quitar=False):
    fecha = _fecha_dia(fecha, "la fecha del feriado")
    with db.tx() as c:
        if quitar:
            c.execute("DELETE FROM as_feriados WHERE fecha=?", (fecha,))
        else:
            c.execute("INSERT INTO as_feriados(fecha, nombre) VALUES (?,?) ON CONFLICT(fecha) DO UPDATE SET nombre=excluded.nombre", (fecha, _txt(nombre, 80)))
    return {"fecha": fecha}


def guardar_jefatura(mail):
    mail = _txt(mail, 200)
    if mail and not mail_valido(mail):
        raise ValueError("El mail de la jefatura no es válido.")
    with db.tx() as c:
        c.execute("INSERT INTO as_config(clave, valor) VALUES ('jefatura_mail', ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", (mail,))
    return {"jefatura_mail": mail}


# ───────────────────────── mails ─────────────────────────

def cuenta_mail(cuenta=""):
    """Datos de la casilla de salida. cuenta="FP" usa la de Facturación a profesionales (variables FP_SMTP_*) si está cargada;
    lo que no se indique ahí (servidor, puerto) se toma de la cuenta general."""
    e = os.environ.get
    if cuenta and e(f"{cuenta}_SMTP_USER"):
        usuario = e(f"{cuenta}_SMTP_USER", "")
        return {"host": e(f"{cuenta}_SMTP_HOST") or e("SMTP_HOST", ""), "puerto": int(e(f"{cuenta}_SMTP_PORT") or e("SMTP_PORT", "587")),
                "usuario": usuario, "clave": e(f"{cuenta}_SMTP_PASSWORD", ""), "desde": e(f"{cuenta}_SMTP_FROM") or usuario, "propia": True}
    return {"host": e("SMTP_HOST", ""), "puerto": int(e("SMTP_PORT", "587")), "usuario": e("SMTP_USER", ""), "clave": e("SMTP_PASSWORD", ""),
            "desde": e("SMTP_FROM") or e("SMTP_USER", ""), "propia": False}


def mail_configurado(cuenta=""):
    c = cuenta_mail(cuenta)
    return bool(c["host"] and c["desde"])


TIPOS_MIME = {"pdf": ("application", "pdf"), "png": ("image", "png"), "jpg": ("image", "jpeg"), "jpeg": ("image", "jpeg"),
              "xlsx": ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
              "docx": ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document")}


def _enviar(para, asunto, cuerpo, cc=(), html_cuerpo=None, adjuntos=(), cuenta=""):
    k = cuenta_mail(cuenta)
    host, puerto, usuario, clave = k["host"], k["puerto"], k["usuario"], k["clave"]
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = k["desde"], ", ".join(para), asunto
    if cc:
        m["Cc"] = ", ".join(cc)
    m.set_content(cuerpo)
    if html_cuerpo:
        m.add_alternative(html_cuerpo, subtype="html")      # quien no vea HTML recibe el texto simple
    for nombre, contenido in adjuntos:
        tipo, sub = TIPOS_MIME.get(nombre.rsplit(".", 1)[-1].lower(), ("application", "octet-stream"))
        m.add_attachment(contenido, maintype=tipo, subtype=sub, filename=nombre)
    ctx = ssl.create_default_context()
    if puerto == 465:
        s = smtplib.SMTP_SSL(host, puerto, timeout=20, context=ctx)
    else:
        s = smtplib.SMTP(host, puerto, timeout=20)
        s.starttls(context=ctx)      # nunca se manda la contraseña sin cifrar
    try:
        if usuario:
            s.login(usuario, clave)
        s.send_message(m)
    finally:
        try:
            s.quit()
        except Exception:      # si el servidor ya cortó, que no tape el error verdadero
            pass


def enviar_mail(para, asunto, cuerpo, ref, al_terminar=None, cc=(), html_cuerpo=None, adjuntos=(), cuenta=""):
    """Envía en segundo plano y deja constancia en as_mails. Si el correo no está configurado, queda anotado como «sin configurar»."""
    para = sorted({p.strip() for p in para if mail_valido(p)})
    if not para:
        return
    cc = sorted({p.strip() for p in cc if mail_valido(p)} - set(para))

    def tarea():
        estado, error = "enviado", ""
        if not mail_configurado(cuenta):
            estado = "sin configurar"
        else:
            try:
                _enviar(para, asunto, cuerpo, cc, html_cuerpo, adjuntos, cuenta)
            except Exception as e:      # el fallo de un mail nunca interrumpe la gestión
                estado, error = "error", explicar_error(e)
        try:
            with db.tx() as c:
                c.execute("INSERT INTO as_mails(fecha, para, asunto, ref, estado, error) VALUES (?,?,?,?,?,?)", (ahora_txt(), ", ".join(para) + (" · copia: " + ", ".join(cc) if cc else ""), asunto, ref, estado, error))
            if al_terminar:
                al_terminar(estado)
        except Exception:
            pass

    threading.Thread(target=tarea, daemon=True).start()


def listar_mails():
    return db.q("SELECT * FROM as_mails ORDER BY id DESC LIMIT 500")


def revisar_alertas():
    """Tickets abiertos con más de un día hábil: una sola alerta a quien lo cargó, a la jefatura y al área o persona derivada."""
    fer, ahora = feriados(), datetime.now()
    jefatura = db.scalar("SELECT valor FROM as_config WHERE clave='jefatura_mail'") or ""
    for t in db.q(f"SELECT * FROM as_tickets WHERE alerta_enviada=0 AND estatus IN ({','.join('?' * len(ABIERTOS))})", ABIERTOS):
        if habiles(_dt(t["inicio"]), ahora, fer) <= PLAZO_ALERTA:
            continue
        para = [jefatura, db.scalar("SELECT mail FROM usuarios WHERE usuario=?", (t["creado_por"],)) or ""]
        if t["deriv_area"]:
            if t["deriv_persona"]:
                para.append(db.scalar("SELECT mail FROM as_personas WHERE area=? AND nombre=?", (t["deriv_area"], t["deriv_persona"])) or "")
            else:
                para += [p["mail"] or "" for p in db.q("SELECT mail FROM as_personas WHERE area=? AND activo=1", (t["deriv_area"],))]
        with db.tx() as c:
            c.execute("UPDATE as_tickets SET alerta_enviada=1 WHERE id=?", (t["id"],))
            _evento(c, t["id"], "sistema", "Alerta de vencimiento", "Pasó un día hábil sin cerrarse: se avisa por mail que está por vencer.")
        auditar("sistema", "", "atencion.alerta", entidad="ticket", entidad_id=t["numero"], detalle={"destinatarios": len([p for p in para if mail_valido(p)])})
        enviar_mail(para, f"Ticket {t['numero']} próximo a vencer",
                    f"El ticket {t['numero']} ({t['tipo'].lower()}) lleva más de un día hábil abierto y vence a los dos días.\n\n"
                    f"Profesional: {t['cuenta']} · {t['profesional']}\nCategoría: {t['categoria']}\nÁrea referente: {t['area']}\n"
                    f"Estatus: {t['estatus']}" + (f"\nDerivado a: {t['deriv_area']} {t['deriv_persona'] or ''}" if t["deriv_area"] else "") +
                    "\n\nIngresá a la aplicación, sección Atención al socio, para gestionarlo.", t["numero"])


def _ciclo():
    while True:
        try:
            revisar_alertas()
        except Exception as e:
            try:
                auditar("sistema", "", "atencion.alerta_error", detalle={"error": type(e).__name__})
            except Exception:
                pass
        time.sleep(600)


def iniciar():
    preparar()
    threading.Thread(target=_ciclo, daemon=True).start()
