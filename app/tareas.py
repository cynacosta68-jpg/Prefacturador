"""Seguimiento de tareas.

El jefe o coordinador asigna tareas con un tope; cada colaboradora gestiona las suyas. El tiempo corre desde la
asignación hasta la finalización y los desvíos se miden en días hábiles contra el tope. Las tareas mensuales del
proceso de facturación se generan solas el día 25, una por obra social, con el tope de cada financiador.
Las personas, las áreas y los feriados son los de Atención al socio; los referentes y los plazos, los del Portal de
presentación.
"""
import json
import calendar
import html
import os
import re
import threading
import time
from datetime import date, datetime, timedelta

from . import atencion, db

DIA_INICIO = 25
PASOS = ("Prestaciones cargadas", "Prestaciones aprobadas", "Factura emitida", "Presentada en el portal de la obra social")
ABIERTAS = ("Nueva", "En curso")
NIVELES = {"colaborador": "Colaboradora", "jefe": "Jefe o coordinador de su área", "general": "Jefe con vista de todas las áreas"}
REGLAS = {"dia": "Día fijo", "habil": "Día hábil del mes siguiente", "ultimo": "Último día del mes en que empieza", "ultimo_sig": "Último día del mes siguiente"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ta_miembros (usuario TEXT PRIMARY KEY, persona TEXT NOT NULL, area TEXT NOT NULL, nivel TEXT NOT NULL DEFAULT 'colaborador');
CREATE TABLE IF NOT EXISTS ta_tareas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, numero TEXT UNIQUE NOT NULL, titulo TEXT NOT NULL, detalle TEXT, area TEXT NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'Puntual', fin_id INTEGER, os TEXT, periodo TEXT,
    asignado TEXT NOT NULL, asignado_por TEXT NOT NULL, creada TEXT NOT NULL, tope TEXT NOT NULL, tope_original TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'Nueva', paso INTEGER NOT NULL DEFAULT 0, vista TEXT, reservada INTEGER NOT NULL DEFAULT 0, aviso_asig INTEGER NOT NULL DEFAULT 1, aviso_venc INTEGER NOT NULL DEFAULT 0, prioridad INTEGER, urgente INTEGER NOT NULL DEFAULT 0,
    finalizada TEXT, desvio INTEGER, estrellas INTEGER, duracion INTEGER, cierre TEXT, origen_id INTEGER
);
CREATE INDEX IF NOT EXISTS ta_tareas_asig ON ta_tareas(asignado, estado);
CREATE TABLE IF NOT EXISTS ta_eventos (id INTEGER PRIMARY KEY AUTOINCREMENT, tarea_id INTEGER NOT NULL, fecha TEXT NOT NULL, usuario TEXT NOT NULL, tipo TEXT NOT NULL, detalle TEXT);
CREATE INDEX IF NOT EXISTS ta_eventos_t ON ta_eventos(tarea_id);
CREATE TABLE IF NOT EXISTS ta_solicitudes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tarea_id INTEGER NOT NULL, tipo TEXT NOT NULL, pide TEXT NOT NULL, fecha TEXT NOT NULL,
    motivo TEXT NOT NULL, tope_pedido TEXT, estado TEXT NOT NULL DEFAULT 'Pendiente', resuelve TEXT, resuelta TEXT, respuesta TEXT
);
CREATE TABLE IF NOT EXISTS ta_esquema (fin_id INTEGER PRIMARY KEY, activa INTEGER NOT NULL DEFAULT 1, responsable TEXT, regla TEXT, inicio TEXT);
CREATE TABLE IF NOT EXISTS ta_generadas (periodo TEXT NOT NULL, fin_id INTEGER NOT NULL, tarea_id INTEGER, PRIMARY KEY(periodo, fin_id));
"""


def preparar():
    with db.tx() as c:
        for s in SCHEMA.split(";"):
            if s.strip():
                c.execute(s)
        if "inicio" not in [r[1] for r in c.execute("PRAGMA table_info(ta_esquema)").fetchall()]:
            c.execute("ALTER TABLE ta_esquema ADD COLUMN inicio TEXT")
        hay = [r[1] for r in c.execute("PRAGMA table_info(ta_tareas)").fetchall()]
        for col in ("orden_fecha", "orden_por", "areas_extra"):
            if col not in [r[1] for r in c.execute("PRAGMA table_info(ta_miembros)").fetchall()]:
                c.execute(f"ALTER TABLE ta_miembros ADD COLUMN {col} TEXT")
        for col, tipo in (("aviso_asig", "INTEGER NOT NULL DEFAULT 1"), ("aviso_venc", "INTEGER NOT NULL DEFAULT 0"), ("prioridad", "INTEGER"), ("urgente", "INTEGER NOT NULL DEFAULT 0"), ("ticket_id", "INTEGER")):   # las que ya existían no se avisan como nuevas
            if col not in hay:
                c.execute(f"ALTER TABLE ta_tareas ADD COLUMN {col} {tipo}")


# ───────────── fechas y días hábiles ─────────────

def _ahora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _d(s):
    return date.fromisoformat(str(s)[:10])


def _habil(d, fer):
    return d.weekday() < 5 and d.isoformat() not in fer


def _habil_anterior(d, fer):
    while not _habil(d, fer):
        d -= timedelta(days=1)
    return d


def dias_habiles(a, b, fer):
    """Días hábiles en (a, b]: cuántos días hábiles hay que avanzar desde a para llegar a b. Negativo si b es anterior."""
    if b < a:
        return -dias_habiles(b, a, fer)
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        n += _habil(d, fer)
    return n


def _fecha(v, rotulo="La fecha"):
    try:
        return _d(str(v or "").strip())
    except ValueError:
        raise ValueError(f"{rotulo} no es válida.") from None


def _txt(v, maximo=1000):
    return re.sub(r"[ \t]+", " ", str(v or "")).strip()[:maximo]


def estrellas(desvio):
    """5 antes del tope · 4 el día del tope · 3 hasta un día hábil de demora · 2 hasta tres · 1 más de tres."""
    return 5 if desvio < 0 else 4 if desvio == 0 else 3 if desvio == 1 else 2 if desvio <= 3 else 1


# ───────────── quién es quién ─────────────

def _clave(nombre):
    """Mismo valor para «SANCHEZ, GUILLERMINA MARIA» y «GUILLERMINA MARIA SANCHEZ»: las bases no escriben igual los nombres."""
    return " ".join(sorted(re.findall(r"[a-z0-9]+", atencion.norm(nombre))))


def miembro(usuario):
    return db.q1("SELECT m.*, u.nombre AS nombre_usuario FROM ta_miembros m JOIN usuarios u ON u.usuario=m.usuario WHERE m.usuario=? AND u.activo=1", (usuario,))


def nivel(u):
    if u["rol"] == "admin":
        return "general"
    m = miembro(u["usuario"])
    if u["rol"] == "supervisor":                  # el mando medio asigna en su área (la de su persona vinculada) y también recibe tareas
        return "" if not m else "general" if m["nivel"] == "general" else "jefe"
    return m["nivel"] if m else ""


def _ambito(u):
    """Área que conduce: None si ve todas. Si no es jefe ni coordinador, no pasa."""
    n = nivel(u)
    if n == "general":
        return None
    if n == "jefe":
        m = miembro(u["usuario"])
        return {m["area"], *_extras(m)}
    raise PermissionError("Solo el jefe o coordinador puede hacer esto.")


def _extras(m):
    """Otras áreas que conduce además de la propia."""
    try:
        return [a for a in json.loads(m["areas_extra"] or "[]") if isinstance(a, str) and a and a != m["area"]]
    except (ValueError, TypeError, KeyError, IndexError):
        return []


def _en(col, areas):
    """Filtro SQL por un conjunto de áreas (None = todas)."""
    if areas is None:
        return "", ()
    areas = sorted(areas)
    return f" AND {col} IN ({','.join('?' * len(areas))})", tuple(areas)


def _conduce(u, area):
    try:
        a = _ambito(u)
    except PermissionError:
        return False
    return a is None or area in a


def _nombres():
    r = {x["usuario"]: x["nombre"] or x["usuario"] for x in db.q("SELECT usuario, nombre FROM usuarios")}
    for m in db.q("SELECT usuario, persona FROM ta_miembros"):
        r[m["usuario"]] = m["persona"]
    r["sistema"] = "Automática (esquema mensual)"
    return r


def equipo(u):
    """A quiénes les puede asignar tareas."""
    a = _ambito(u)
    return [m for m in db.q("SELECT m.usuario, m.persona, m.area, m.nivel FROM ta_miembros m JOIN usuarios u ON u.usuario=m.usuario WHERE u.activo=1 ORDER BY m.persona")
            if a is None or m["area"] in a]


def yo(u):
    m, n = miembro(u["usuario"]), nivel(u)
    fer, hoy = atencion.feriados(), date.today()
    mias = db.q(f"SELECT tope, estado FROM ta_tareas WHERE asignado=? AND estado IN ({','.join('?' * len(ABIERTAS))})", (u["usuario"], *ABIERTAS))
    r = {"miembro": {"persona": m["persona"], "area": m["area"]} if m else None, "nivel": n, "es_jefe": n in ("jefe", "general"),
         "admin": u["rol"] == "admin", "pendientes": len(mias), "nuevas": sum(t["estado"] == "Nueva" for t in mias),
         "vencidas": sum(_d(t["tope"]) < hoy for t in mias), "solicitudes": 0}
    if r["es_jefe"]:
        a = _ambito(u)
        r["solicitudes"] = db.scalar("SELECT COUNT(*) FROM ta_solicitudes s JOIN ta_tareas t ON t.id=s.tarea_id WHERE s.estado='Pendiente' AND s.pide<>?" + _en("t.area", a)[0], (u["usuario"], *_en("t.area", a)[1]))
    del fer
    return r


def config():
    personas = db.q("SELECT id, nombre, area, cargo FROM as_personas WHERE activo=1 ORDER BY nombre, area")
    vinc = {m["usuario"]: m for m in db.q("SELECT * FROM ta_miembros")}
    filas = []
    for x in db.q("SELECT usuario, nombre, rol, activo FROM usuarios ORDER BY usuario"):
        m, k = vinc.get(x["usuario"]), _clave(x["nombre"] or "")
        sug = next((p["id"] for p in personas if k and _clave(p["nombre"]) == k), None)
        actual = next((p["id"] for p in personas if m and p["nombre"] == m["persona"] and p["area"] == m["area"]), None)
        filas.append({"usuario": x["usuario"], "nombre": x["nombre"] or "", "rol": x["rol"], "activo": bool(x["activo"]),
                      "persona": m["persona"] if m else "", "area": m["area"] if m else "", "nivel": m["nivel"] if m else "", "areas_extra": _extras(m) if m else [],
                      "persona_id": actual, "sugerida": None if m else sug})
    return {"usuarios": filas, "personas": personas, "niveles": NIVELES, "areas": sorted({p["area"] for p in personas})}


def _nivel_por_cargo(cargo):
    c = atencion.norm(cargo or "")
    return "general" if "gerente" in c else "jefe" if any(x in c for x in ("jefe", "jeje", "coordinador")) else "colaborador"


def guardar_miembro(d):
    usuario = _txt(d.get("usuario"), 80)
    if not db.q1("SELECT 1 FROM usuarios WHERE usuario=?", (usuario,)):
        raise LookupError("No existe el usuario.")
    if not d.get("persona_id"):
        if db.scalar(f"SELECT COUNT(*) FROM ta_tareas WHERE asignado=? AND estado IN ({','.join('?' * len(ABIERTAS))})", (usuario, *ABIERTAS)):
            raise ValueError("Tiene tareas en curso: reasignalas antes de quitarlo del equipo.")
        with db.tx() as c:
            c.execute("DELETE FROM ta_miembros WHERE usuario=?", (usuario,))
        return {"usuario": usuario, "quitado": True}
    p = db.q1("SELECT * FROM as_personas WHERE id=?", (d["persona_id"],))
    if not p:
        raise LookupError("No existe la persona en la base de áreas y personas.")
    n = d.get("nivel") if d.get("nivel") in NIVELES else _nivel_por_cargo(p["cargo"])
    validas = {x["area"] for x in db.q("SELECT DISTINCT area FROM as_personas WHERE activo=1")}
    antes = db.q1("SELECT * FROM ta_miembros WHERE usuario=?", (usuario,))
    if isinstance(d.get("areas_extra"), list):
        extra = [a for a in d["areas_extra"] if a in validas]
    elif antes:
        extra = _extras(antes)
    else:   # primera vez: si la misma persona figura como jefa o coordinadora en otras áreas, se toman solas
        extra = [x["area"] for x in db.q("SELECT area, cargo FROM as_personas WHERE activo=1 AND nombre=? AND id<>?", (p["nombre"], p["id"])) if _nivel_por_cargo(x["cargo"]) != "colaborador"]
    extra = sorted({a for a in extra if a != p["area"]}) if n == "jefe" else []
    with db.tx() as c:
        c.execute("INSERT INTO ta_miembros(usuario, persona, area, nivel, areas_extra) VALUES (?,?,?,?,?) ON CONFLICT(usuario) DO UPDATE SET persona=excluded.persona, area=excluded.area, nivel=excluded.nivel, areas_extra=excluded.areas_extra",
                  (usuario, p["nombre"], p["area"], n, json.dumps(extra, ensure_ascii=False)))
    generar_mensuales()
    return {"usuario": usuario, "persona": p["nombre"], "area": p["area"], "nivel": n, "areas_extra": extra}


# ───────────── tareas ─────────────

def _evento(c, tid, usuario, tipo, detalle=""):
    c.execute("INSERT INTO ta_eventos(tarea_id, fecha, usuario, tipo, detalle) VALUES (?,?,?,?,?)", (tid, _ahora(), usuario, tipo, detalle))


def _numero(c):
    n = c.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM ta_tareas").fetchone()[0]
    return f"T{n:06d}"


def _dma(f):
    f = str(f)[:10]
    return f"{f[8:10]}/{f[5:7]}/{f[:4]}"


def _alta(c, titulo, detalle, asignado, por, tope, tipo="Puntual", creada=None, fin_id=None, os="", periodo="", origen=None, tope_original=None, reservada=0):
    m = c.execute("SELECT * FROM ta_miembros WHERE usuario=?", (asignado,)).fetchone()
    if not m:
        raise ValueError("La persona elegida no está en el equipo de tareas.")
    num = _numero(c)
    cur = c.execute("INSERT INTO ta_tareas(numero, titulo, detalle, area, tipo, fin_id, os, periodo, asignado, asignado_por, creada, tope, tope_original, origen_id, reservada, aviso_asig) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                    (num, titulo, detalle, m["area"], tipo, fin_id, os, periodo, asignado, por, creada or _ahora(), tope, tope_original or tope, origen, 1 if reservada else 0))
    return cur.lastrowid, num


def crear(d, u):
    _ambito(u)
    titulo, detalle = _txt(d.get("titulo"), 160), _txt(d.get("detalle"), 2000)
    if len(titulo) < 4:
        raise ValueError("Escribí el título de la tarea.")
    tope = _fecha(d.get("tope"), "El tope")
    if tope < date.today():
        raise ValueError("El tope no puede ser anterior a hoy.")
    asignado = _txt(d.get("asignado"), 80)
    if asignado not in {m["usuario"] for m in equipo(u)}:
        raise ValueError("Elegí a quién se asigna la tarea: tiene que ser alguien de tu equipo.")
    with db.tx() as c:
        res = bool(d.get("reservada"))
        tid, num = _alta(c, titulo, detalle, asignado, u["usuario"], tope.isoformat(), reservada=res)
        urg = bool(d.get("urgente"))
        if urg:
            c.execute("UPDATE ta_tareas SET urgente=1 WHERE id=?", (tid,))
        _evento(c, tid, u["usuario"], "Asignada", f"Tope {_dma(tope)} · " + ("reservada: solo la ve quien la tiene asignada" if res else "compartida con el equipo") + (" · urgente" if urg else ""))
    return {"id": tid, "numero": num, "asignado": asignado, "tope": tope.isoformat(), "reservada": res, "urgente": urg}


def _ver(t, fer, hoy, nombres, pend=None):
    """Agrega lo que se calcula: días hábiles que faltan, si venció, tiempo usado."""
    t = dict(t)
    t["asignado_nombre"] = nombres.get(t["asignado"], t["asignado"])
    t["asignado_por_nombre"] = nombres.get(t["asignado_por"], t["asignado_por"])
    t["abierta"] = t["estado"] in ABIERTAS
    t["pasos"] = len(PASOS) if t["tipo"] == "Mensual" else 0
    t["paso_txt"] = PASOS[t["paso"] - 1] if t["tipo"] == "Mensual" and t["paso"] else ""
    if t["abierta"]:
        tope = _d(t["tope"])
        t["restan"] = dias_habiles(hoy, tope, fer)
        t["vencida"] = tope < hoy
        ini, fin, ahora = datetime.fromisoformat(t["creada"]), datetime(tope.year, tope.month, tope.day) + timedelta(days=1), datetime.now()
        plazo = atencion.habiles(ini, fin, fer)
        t["usado"] = min(100, round(atencion.habiles(ini, ahora, fer) / plazo * 100)) if plazo else 100
        t["vence_txt"] = (f"Vencida · {-t['restan']} día{'s' if t['restan'] != -1 else ''}" if t["vencida"] else "Hoy" if tope == hoy
                          else "Mañana" if tope == hoy + timedelta(days=1) else f"En {t['restan']} día{'s' if t['restan'] != 1 else ''} hábil{'es' if t['restan'] != 1 else ''}")
        if pend is not None:
            t["solicitud"] = pend.get(t["id"], "")
    return t


def _pendientes():
    return {s["tarea_id"]: s["tipo"] for s in db.q("SELECT tarea_id, tipo FROM ta_solicitudes WHERE estado='Pendiente'")}


def _orden(ts):
    return sorted(ts, key=lambda t: (t["tope"], t["id"]))


def _por_prioridad(ts):
    """El orden que fijó quien asigna; las que todavía no tienen puesto van después, por tope."""
    return sorted(ts, key=lambda t: (t["prioridad"] is None, t["prioridad"] or 0, t["tope"], t["id"]))


def mias(u, estado="pendientes"):
    fer, hoy, nom = atencion.feriados(), date.today(), _nombres()
    if estado == "finalizadas":
        fs = db.q("SELECT * FROM ta_tareas WHERE asignado=? AND estado IN ('Finalizada','Reasignada','Anulada') ORDER BY COALESCE(finalizada, creada) DESC LIMIT 500", (u["usuario"],))
        return {"filas": [_ver(t, fer, hoy, nom) for t in fs]}
    fs = db.q(f"SELECT * FROM ta_tareas WHERE asignado=? AND estado IN ({','.join('?' * len(ABIERTAS))})", (u["usuario"], *ABIERTAS))
    m = db.q1("SELECT orden_fecha, orden_por FROM ta_miembros WHERE usuario=?", (u["usuario"],)) or {}
    return {"filas": _por_prioridad([_ver(t, fer, hoy, nom, _pendientes()) for t in fs]),
            "orden": {"fecha": m["orden_fecha"], "por": nom.get(m["orden_por"], m["orden_por"])} if m.get("orden_fecha") else None,
            "finalizadas": db.scalar("SELECT COUNT(*) FROM ta_tareas WHERE asignado=? AND estado='Finalizada'", (u["usuario"],)),
            "puntaje": _puntaje_mes(u["usuario"])}


def _mes(v=""):
    return v if re.fullmatch(r"\d{4}-\d{2}", str(v or "")) else date.today().strftime("%Y-%m")


def _puntaje_mes(usuario, mes=""):
    r = db.q1("SELECT AVG(estrellas) AS p, COUNT(*) AS n FROM ta_tareas WHERE asignado=? AND estado='Finalizada' AND finalizada LIKE ?", (usuario, _mes(mes) + "%"))
    return {"estrellas": round(r["p"], 1) if r["n"] else None, "finalizadas": r["n"]}


def _tarea(c, tid):
    t = c.execute("SELECT * FROM ta_tareas WHERE id=?", (tid,)).fetchone()
    if not t:
        raise LookupError("No existe la tarea.")
    return dict(t)


def _abierta(c, tid):
    t = _tarea(c, tid)
    if t["estado"] not in ABIERTAS:
        raise ValueError(f"La tarea ya está {t['estado'].lower()}: no se puede modificar.")
    return t


def _puede_gestionar(t, u):
    if t["asignado"] != u["usuario"] and not _conduce(u, t["area"]):
        raise PermissionError("Esta tarea es de otra persona.")


def detalle(tid, u):
    with db.tx() as c:
        t = _tarea(c, tid)
        if t["reservada"] and t["asignado"] != u["usuario"] and not _conduce(u, t["area"]):
            raise PermissionError("Es una tarea reservada: solo la ve quien la tiene asignada y su jefe o coordinador.")
        if t["estado"] == "Nueva" and t["asignado"] == u["usuario"]:
            c.execute("UPDATE ta_tareas SET estado='En curso', vista=? WHERE id=?", (_ahora(), tid))
            _evento(c, tid, u["usuario"], "Recibida", "La abrió por primera vez")
            t = _tarea(c, tid)
        cadena, x = [t["id"]], t
        while x["origen_id"] and len(cadena) < 30:           # la trazabilidad que dejó quien la tenía antes
            x = _tarea(c, x["origen_id"])
            cadena.append(x["id"])
        ev = [dict(e) for e in c.execute(f"SELECT e.*, t.numero FROM ta_eventos e JOIN ta_tareas t ON t.id=e.tarea_id WHERE e.tarea_id IN ({','.join('?' * len(cadena))}) ORDER BY e.fecha DESC, e.id DESC", cadena).fetchall()]
        sol = [dict(s) for s in c.execute("SELECT * FROM ta_solicitudes WHERE tarea_id=? ORDER BY id DESC", (tid,)).fetchall()]
    nom, fer = _nombres(), atencion.feriados()
    t = _ver(t, fer, date.today(), nom, _pendientes())
    for e in ev:
        e["usuario_nombre"], e["anterior"] = nom.get(e["usuario"], e["usuario"]), e["tarea_id"] != tid
    for s in sol:
        s["pide_nombre"], s["resuelve_nombre"] = nom.get(s["pide"], s["pide"]), nom.get(s["resuelve"] or "", s["resuelve"] or "")
    return {"tarea": t, "eventos": ev, "solicitudes": sol, "pasos": list(PASOS) if t["tipo"] == "Mensual" else [],
            "mia": t["asignado"] == u["usuario"], "conduce": _conduce(u, t["area"])}


def avance(tid, d, u):
    """Una nota de avance o, en las mensuales de facturación, el paso siguiente del proceso. El último paso la finaliza."""
    texto = _txt(d.get("texto"), 1000)
    with db.tx() as c:
        t = _abierta(c, tid)
        _puede_gestionar(t, u)
        if d.get("paso"):
            if t["tipo"] != "Mensual":
                raise ValueError("Esta tarea no tiene pasos.")
            paso = int(d["paso"])
            if paso != t["paso"] + 1 or paso > len(PASOS):
                raise ValueError("Los pasos se marcan en orden: falta el anterior.")
            if paso == len(PASOS):
                return _finalizar(c, t, u, texto, paso)
            c.execute("UPDATE ta_tareas SET paso=?, estado='En curso' WHERE id=?", (paso, tid))
            _evento(c, tid, u["usuario"], f"Avance: {PASOS[paso - 1].lower()}", texto)
            return {"id": tid, "numero": t["numero"], "paso": paso}
        if len(texto) < 3:
            raise ValueError("Escribí el avance.")
        c.execute("UPDATE ta_tareas SET estado='En curso' WHERE id=?", (tid,))
        _evento(c, tid, u["usuario"], "Avance", texto)
    return {"id": tid, "numero": t["numero"]}


def _finalizar(c, t, u, nota, paso=None):
    fer, hoy = atencion.feriados(), date.today()
    desvio = dias_habiles(_d(t["tope"]), hoy, fer)
    est = estrellas(desvio)
    dur = atencion.habiles(datetime.fromisoformat(t["creada"]), datetime.now(), fer)
    c.execute("UPDATE ta_tareas SET estado='Finalizada', finalizada=?, desvio=?, estrellas=?, duracion=?, cierre=?, paso=COALESCE(?, paso) WHERE id=?",
              (_ahora(), desvio, est, dur, nota, paso, t["id"]))
    c.execute("UPDATE ta_solicitudes SET estado='Sin efecto', resuelta=?, respuesta='La tarea se finalizó antes de responder' WHERE tarea_id=? AND estado='Pendiente'", (_ahora(), t["id"]))
    cuando = "en término" if desvio == 0 else f"{-desvio} día{'s' if desvio != -1 else ''} hábil{'es' if desvio != -1 else ''} antes del tope" if desvio < 0 else f"{desvio} día{'s' if desvio != 1 else ''} hábil{'es' if desvio != 1 else ''} de demora"
    _evento(c, t["id"], u["usuario"], "Finalizada" if not paso else "Finalizada: presentada en el portal de la obra social", f"{cuando} · {est} estrella{'s' if est != 1 else ''}" + (f" · {nota}" if nota else ""))
    return {"id": t["id"], "numero": t["numero"], "finalizada": True, "desvio": desvio, "estrellas": est}


def finalizar(tid, d, u):
    with db.tx() as c:
        t = _abierta(c, tid)
        _puede_gestionar(t, u)
        if t["tipo"] == "Mensual":
            raise ValueError("Esta tarea se finaliza al marcar la presentación en el portal de la obra social, después de los pasos anteriores.")
        nota = _txt(d.get("nota"), 1000)
        if t["tipo"] == DERIVACION and len(nota) < 5:
            raise ValueError("Escribí la respuesta para Atención al socio: queda registrada en el ticket.")
        r = _finalizar(c, t, u, nota)
        if t["tipo"] == DERIVACION:      # la respuesta viaja al ticket (lo hace quien llama, fuera de esta transacción)
            r.update(ticket_id=t["ticket_id"], respuesta=nota, persona=_nombres().get(t["asignado"], t["asignado"]))
        return r


# ───────────── derivaciones de Atención al socio ─────────────
DERIVACION = "Derivación"


def _usuario_de(persona, area):
    """Usuario del equipo de tareas que corresponde a una persona de un área (los nombres no siempre están escritos igual)."""
    clave = _clave(persona)
    ms = [m for m in db.q("SELECT m.usuario, m.persona, m.area FROM ta_miembros m JOIN usuarios u ON u.usuario=m.usuario WHERE u.activo=1") if _clave(m["persona"]) == clave]
    return (next((m for m in ms if m["area"] == area), None) or (ms[0] if ms else None) or {}).get("usuario")


def por_derivacion(ticket, area, persona, por, avisado):
    """Un ticket derivado a una persona es una tarea suya: reservada, así el resto del equipo ve que tiene una tarea pero no cuál.
    Devuelve el número de la tarea, o None si la persona no tiene usuario en el equipo de tareas."""
    nuevo = _usuario_de(persona, area) if persona else None
    fer, tope, n = atencion.feriados(), date.today(), 0
    while n < atencion.PLAZO_MAX // atencion.DIA:      # mismo plazo que el ticket, en días hábiles
        tope += timedelta(days=1)
        n += _habil(tope, fer)
    with db.tx() as c:
        for t in c.execute(f"SELECT * FROM ta_tareas WHERE ticket_id=? AND estado IN ({','.join('?' * len(ABIERTAS))})", (ticket["id"], *ABIERTAS)).fetchall():
            if t["asignado"] == nuevo:
                return t["numero"]          # ya la tiene: no se duplica
            c.execute("UPDATE ta_tareas SET estado='Anulada', finalizada=?, cierre=? WHERE id=?", (_ahora(), "El ticket se derivó a otra persona", t["id"]))
            c.execute("UPDATE ta_solicitudes SET estado='Sin efecto', resuelta=?, respuesta='El ticket se derivó a otra persona' WHERE tarea_id=? AND estado='Pendiente'", (_ahora(), t["id"]))
            _evento(c, t["id"], por, "Anulada", "Atención al socio derivó el ticket a otra persona")
        if not nuevo:
            return None
        rot = "el reclamo" if ticket["tipo"] == "Reclamo" else "la consulta"
        det = " · ".join(x for x in (ticket.get("categoria"), ticket.get("os"), ticket.get("descripcion")) if x)
        tid, num = _alta(c, f"Responder {rot} {ticket['numero']} · {ticket.get('profesional') or ticket.get('cuenta')}"[:160], det[:2000], nuevo, por, tope.isoformat(), DERIVACION, reservada=1)
        c.execute("UPDATE ta_tareas SET ticket_id=?, aviso_asig=? WHERE id=?", (ticket["id"], 1 if avisado else 0, tid))     # si ya recibió el mail de la derivación no se le manda otro
        _evento(c, tid, por, "Asignada", f"Derivación de Atención al socio · tope {_dma(tope)} · se finaliza al responder el ticket")
    return num


def ticket_respondido(ticket_id):
    """La persona derivada respondió desde el mail: su tarea queda finalizada."""
    with db.tx() as c:
        for t in c.execute(f"SELECT * FROM ta_tareas WHERE ticket_id=? AND estado IN ({','.join('?' * len(ABIERTAS))})", (ticket_id, *ABIERTAS)).fetchall():
            _finalizar(c, dict(t), {"usuario": t["asignado"]}, "Respondió el ticket desde el mail")


def ticket_cerrado(ticket_id, por):
    """Atención al socio cerró el ticket sin esperar la respuesta: la tarea ya no tiene objeto y no puntúa."""
    with db.tx() as c:
        for t in c.execute(f"SELECT * FROM ta_tareas WHERE ticket_id=? AND estado IN ({','.join('?' * len(ABIERTAS))})", (ticket_id, *ABIERTAS)).fetchall():
            c.execute("UPDATE ta_tareas SET estado='Anulada', finalizada=?, cierre=? WHERE id=?", (_ahora(), "Atención al socio cerró el ticket", t["id"]))
            c.execute("UPDATE ta_solicitudes SET estado='Sin efecto', resuelta=?, respuesta='El ticket se cerró' WHERE tarea_id=? AND estado='Pendiente'", (_ahora(), t["id"]))
            _evento(c, t["id"], por, "Anulada", "Atención al socio cerró el ticket antes de la respuesta")


def solicitar(tid, d, u):
    tipo, motivo = d.get("tipo"), _txt(d.get("motivo"), 1000)
    if tipo not in ("Prórroga", "Reasignación"):
        raise ValueError("Elegí qué solicitás: prórroga o reasignación.")
    if len(motivo) < 10:
        raise ValueError("Explicá el motivo de la solicitud.")
    with db.tx() as c:
        t = _abierta(c, tid)
        if t["asignado"] != u["usuario"]:
            raise PermissionError("Solo quien tiene asignada la tarea puede solicitar una prórroga o una reasignación.")
        if c.execute("SELECT 1 FROM ta_solicitudes WHERE tarea_id=? AND estado='Pendiente'", (tid,)).fetchone():
            raise ValueError("Ya hay una solicitud esperando la respuesta del jefe o coordinador.")
        pedido = None
        if tipo == "Prórroga":
            pedido = _fecha(d.get("tope"), "El nuevo tope")
            if pedido <= _d(t["tope"]):
                raise ValueError("El nuevo tope tiene que ser posterior al actual.")
            pedido = pedido.isoformat()
        cur = c.execute("INSERT INTO ta_solicitudes(tarea_id, tipo, pide, fecha, motivo, tope_pedido) VALUES (?,?,?,?,?,?)", (tid, tipo, u["usuario"], _ahora(), motivo, pedido))
        _evento(c, tid, u["usuario"], f"{tipo} solicitada", (f"Pide tope {_dma(pedido)} · " if pedido else "") + motivo)
    return {"id": cur.lastrowid, "numero": t["numero"], "tipo": tipo}


def _reasignar(c, t, nuevo, tope, u, motivo):
    if nuevo == t["asignado"]:
        raise ValueError("Elegí a otra persona: ya la tiene asignada.")
    nom = _nombres()
    c.execute("UPDATE ta_tareas SET estado='Reasignada', finalizada=?, cierre=? WHERE id=?", (_ahora(), motivo, t["id"]))
    _evento(c, t["id"], u["usuario"], "Reasignada", f"Pasa a {nom.get(nuevo, nuevo)}" + (f" · {motivo}" if motivo else ""))
    nid, num = _alta(c, t["titulo"], t["detalle"], nuevo, u["usuario"], tope, t["tipo"], fin_id=t["fin_id"], os=t["os"], periodo=t["periodo"], origen=t["id"], tope_original=t["tope_original"], reservada=t["reservada"])
    c.execute("UPDATE ta_tareas SET paso=?, urgente=?, ticket_id=? WHERE id=?", (t["paso"], t["urgente"], t.get("ticket_id"), nid))
    c.execute("UPDATE ta_generadas SET tarea_id=? WHERE tarea_id=?", (nid, t["id"]))
    _evento(c, nid, u["usuario"], "Asignada por reasignación", f"Venía de {nom.get(t['asignado'], t['asignado'])} ({t['numero']}) · tope {_dma(tope)}")
    return nid, num


def resolver(sid, d, u):
    aceptar, respuesta = bool(d.get("aceptar")), _txt(d.get("respuesta"), 1000)
    with db.tx() as c:
        s = c.execute("SELECT * FROM ta_solicitudes WHERE id=?", (sid,)).fetchone()
        if not s:
            raise LookupError("No existe la solicitud.")
        if s["estado"] != "Pendiente":
            raise ValueError("La solicitud ya fue respondida.")
        t = _abierta(c, s["tarea_id"])
        if not _conduce(u, t["area"]):
            raise PermissionError("Solo el jefe o coordinador del área responde las solicitudes.")
        if s["pide"] == u["usuario"] or t["asignado"] == u["usuario"]:
            raise PermissionError("No podés responder una solicitud tuya: la responde tu superior o el administrador.")
        r = {"id": sid, "numero": t["numero"], "tipo": s["tipo"], "aceptada": aceptar}
        if not aceptar:
            if len(respuesta) < 5:
                raise ValueError("Explicá por qué se rechaza.")
            _evento(c, t["id"], u["usuario"], f"{s['tipo']} rechazada", respuesta)
        elif s["tipo"] == "Prórroga":
            tope = _fecha(d.get("tope") or s["tope_pedido"], "El nuevo tope")
            if tope <= _d(t["tope"]):
                raise ValueError("El nuevo tope tiene que ser posterior al actual.")
            c.execute("UPDATE ta_tareas SET tope=?, aviso_venc=0 WHERE id=?", (tope.isoformat(), t["id"]))
            _evento(c, t["id"], u["usuario"], "Prórroga aceptada", f"Tope {_dma(t['tope'])} → {_dma(tope)}" + (f" · {respuesta}" if respuesta else ""))
            r["tope"] = tope.isoformat()
        else:
            nuevo = _txt(d.get("nuevo"), 80)
            if not nuevo:
                raise ValueError("Elegí a quién se reasigna la tarea.")
            tope = _fecha(d.get("tope") or t["tope"], "El tope")
            c.execute("UPDATE ta_solicitudes SET estado='Aceptada', resuelve=?, resuelta=?, respuesta=? WHERE id=?", (u["usuario"], _ahora(), respuesta, sid))
            _evento(c, t["id"], u["usuario"], "Reasignación aceptada", respuesta)
            nid, num = _reasignar(c, t, nuevo, tope.isoformat(), u, s["motivo"])
            return {**r, "nueva": num, "nuevo": nuevo}
        c.execute("UPDATE ta_solicitudes SET estado=?, resuelve=?, resuelta=?, respuesta=? WHERE id=?", ("Aceptada" if aceptar else "Rechazada", u["usuario"], _ahora(), respuesta, sid))
    return r


def accion_jefe(tid, d, u):
    """Lo que el jefe hace sin que se lo pidan: cambiar el tope, reasignar o anular."""
    accion, motivo = d.get("accion"), _txt(d.get("motivo"), 1000)
    with db.tx() as c:
        t = _abierta(c, tid)
        if not _conduce(u, t["area"]):
            raise PermissionError("Solo el jefe o coordinador del área puede hacer esto.")
        r = {"id": tid, "numero": t["numero"], "accion": accion}
        if accion == "tope":
            tope = _fecha(d.get("tope"), "El tope")
            if tope.isoformat() == t["tope"]:
                raise ValueError("Es el mismo tope que ya tiene.")
            c.execute("UPDATE ta_tareas SET tope=?, aviso_venc=0 WHERE id=?", (tope.isoformat(), tid))
            _evento(c, tid, u["usuario"], "Tope modificado", f"{_dma(t['tope'])} → {_dma(tope)}" + (f" · {motivo}" if motivo else ""))
            r["tope"] = tope.isoformat()
        elif accion == "reasignar":
            nuevo = _txt(d.get("nuevo"), 80)
            if not nuevo:
                raise ValueError("Elegí a quién se reasigna la tarea.")
            tope = _fecha(d.get("tope") or t["tope"], "El tope")
            c.execute("UPDATE ta_solicitudes SET estado='Sin efecto', resuelta=?, respuesta='La tarea se reasignó' WHERE tarea_id=? AND estado='Pendiente'", (_ahora(), tid))
            nid, num = _reasignar(c, t, nuevo, tope.isoformat(), u, motivo)
            r.update(nueva=num, nuevo=nuevo)
        elif accion == "urgencia":
            urg = 1 if d.get("urgente") else 0
            c.execute("UPDATE ta_tareas SET urgente=? WHERE id=?", (urg, tid))
            _evento(c, tid, u["usuario"], "Marcada como urgente" if urg else "Ya no es urgente", motivo)
            r["urgente"] = bool(urg)
        elif accion == "visibilidad":
            res = 1 if d.get("reservada") else 0
            c.execute("UPDATE ta_tareas SET reservada=? WHERE id=?", (res, tid))
            _evento(c, tid, u["usuario"], "Visibilidad modificada", "Reservada: solo la ve quien la tiene asignada" if res else "Compartida con el equipo")
            r["reservada"] = bool(res)
        elif accion == "anular":
            if len(motivo) < 5:
                raise ValueError("Explicá por qué se anula.")
            c.execute("UPDATE ta_tareas SET estado='Anulada', finalizada=?, cierre=? WHERE id=?", (_ahora(), motivo, tid))
            c.execute("UPDATE ta_solicitudes SET estado='Sin efecto', resuelta=?, respuesta='La tarea se anuló' WHERE tarea_id=? AND estado='Pendiente'", (_ahora(), tid))
            _evento(c, tid, u["usuario"], "Anulada", motivo)
        else:
            raise ValueError("Acción desconocida.")
    return r


# ───────────── paneles ─────────────

def _ranking(tareas_mes, abiertas, hoy, nombres, miembros):
    por = {}
    for m in miembros:
        por[m["usuario"]] = {"usuario": m["usuario"], "nombre": m["persona"], "area": m["area"], "finalizadas": 0, "en_termino": 0, "demoradas": 0,
                             "demora": 0, "suma": 0, "nuevas": 0, "en_curso": 0, "vencidas": 0}
    for t in tareas_mes:
        r = por.get(t["asignado"])
        if r:
            r["finalizadas"] += 1
            r["en_termino"] += t["desvio"] <= 0
            r["demoradas"] += t["desvio"] > 0
            r["demora"] += max(0, t["desvio"])
            r["suma"] += t["estrellas"]
    for t in abiertas:
        r = por.get(t["asignado"])
        if r:
            r["nuevas"] += t["estado"] == "Nueva"
            r["en_curso"] += 1
            r["vencidas"] += _d(t["tope"]) < hoy
    filas = []
    for r in por.values():
        n = r["finalizadas"]
        r["puntaje"] = round(r.pop("suma") / n, 2) if n else None
        r["desvio_prom"] = round(r.pop("demora") / n, 1) if n else None
        r["pct"] = round(r["en_termino"] / n * 100) if n else None
        filas.append(r)
    filas.sort(key=lambda r: (-(r["puntaje"] or 0), -r["finalizadas"], r["vencidas"], r["nombre"]))
    for i, r in enumerate(filas):
        r["puesto"] = i + 1 if r["finalizadas"] else None
    return filas


def _base(area, mes):
    """Lo que comparten el panel del equipo y la gestión: tareas abiertas, finalizadas del mes y ranking."""
    generar_mensuales()
    fer, hoy, nom, mes = atencion.feriados(), date.today(), _nombres(), _mes(mes)
    area = None if not area else {area} if isinstance(area, str) else set(area)
    w, p = _en("area", area)
    abiertas = [_ver(t, fer, hoy, nom, _pendientes()) for t in db.q(f"SELECT * FROM ta_tareas WHERE estado IN ({','.join('?' * len(ABIERTAS))})" + w, (*ABIERTAS, *p))]
    del_mes = db.q("SELECT * FROM ta_tareas WHERE estado='Finalizada' AND finalizada LIKE ?" + w, (mes + "%", *p))
    miembros = [m for m in db.q("SELECT m.usuario, m.persona, m.area, m.nivel FROM ta_miembros m JOIN usuarios u ON u.usuario=m.usuario WHERE u.activo=1") if not area or m["area"] in area]
    con_tareas = {t["asignado"] for t in abiertas} | {t["asignado"] for t in del_mes}
    miembros = [m for m in miembros if m["nivel"] == "colaborador" or m["usuario"] in con_tareas]
    return fer, hoy, mes, abiertas, del_mes, _ranking(del_mes, abiertas, hoy, nom, miembros)


def _limite_semana(hoy, fer):
    d, n = hoy, 0
    while n < 5:
        d += timedelta(days=1)
        n += _habil(d, fer)
    return d


def _velar(t, u, conducidas):
    """Una tarea reservada, para el resto del equipo: se ve que existe y cuándo vence, no cuál es."""
    if not t["reservada"] or t["asignado"] == u["usuario"] or conducidas is None or t["area"] in conducidas:
        return t
    return {"id": None, "oculta": True, "titulo": "Tarea reservada", "asignado_nombre": t["asignado_nombre"], "tope": t["tope"], "estado": t["estado"],
            "abierta": True, "urgente": t["urgente"], "vencida": t["vencida"], "restan": t["restan"], "vence_txt": t["vence_txt"], "creada": t["creada"], "pasos": 0, "paso": 0}


def panel(u, area="", mes=""):
    m = miembro(u["usuario"])
    areas = [a["area"] for a in db.q("SELECT DISTINCT area FROM ta_miembros ORDER BY area")]
    if area not in areas:
        area = "" if area == "*" or not m or m["area"] not in areas else m["area"]
    fer, hoy, mes, abiertas, del_mes, rk = _base(area, mes)
    mias = sorted({m["area"], *_extras(m)} & set(areas)) if m and m["nivel"] == "jefe" else []
    semana = _limite_semana(hoy, fer)
    desde = (datetime.now() - timedelta(days=4)).strftime("%Y-%m-%d %H:%M:%S")
    nuevas = [t for t in abiertas if t["estado"] == "Nueva" or t["creada"] >= desde]
    en_t = sum(t["desvio"] <= 0 for t in del_mes)
    try:
        amb = _ambito(u)
        conducidas = amb
    except PermissionError:
        conducidas = set()
    return {"area": area, "areas": areas, "mias": mias if len(mias) > 1 else [], "mes": mes,
            "indicadores": {"nuevas": sum(t["estado"] == "Nueva" for t in abiertas), "en_curso": len(abiertas),
                            "semana": sum(not t["vencida"] and _d(t["tope"]) <= semana for t in abiertas), "vencidas": sum(t["vencida"] for t in abiertas),
                            "finalizadas": len(del_mes), "en_termino": en_t, "pct": round(en_t / len(del_mes) * 100) if del_mes else None},
            "ranking": rk, "proximas": [_velar(t, u, conducidas) for t in _orden(abiertas)[:10]],
            "nuevas": [_velar(t, u, conducidas) for t in sorted(nuevas, key=lambda t: (t["creada"], t["id"]), reverse=True)[:60]]}


def gestion(u, area="", mes=""):
    amb = _ambito(u)
    areas = [a["area"] for a in db.q("SELECT DISTINCT area FROM ta_miembros ORDER BY area")] if amb is None else sorted(amb)
    area = area if area in areas else areas[0] if amb is not None and len(areas) == 1 else ""
    alcance = {area} if area else amb          # sin elegir área: todas las que conduce
    fer, hoy, mes, abiertas, del_mes, rk = _base(alcance, mes)
    nom = _nombres()
    # Las solicitudes propias no se muestran: las responde el superior, nunca quien las pidió
    sol = db.q("SELECT s.*, t.numero, t.titulo, t.tope, t.asignado, t.area, t.fin_id FROM ta_solicitudes s JOIN ta_tareas t ON t.id=s.tarea_id WHERE s.estado='Pendiente' AND s.pide<>?"
               + _en("t.area", alcance)[0] + " ORDER BY s.id", (u["usuario"], *_en("t.area", alcance)[1]))
    sup = _suplentes()
    for s in sol:
        s["pide_nombre"] = nom.get(s["pide"], s["pide"])
        s["suplente"] = sup.get(s["fin_id"], "") if s["tipo"] == "Reasignación" else ""
    demoras = [t["desvio"] for t in del_mes if t["desvio"] > 0]
    en_t = sum(t["desvio"] <= 0 for t in del_mes)
    return {"area": area, "areas": areas, "todas": amb is None, "mes": mes, "solicitudes": sol, "equipo": equipo(u),
            "indicadores": {"solicitudes": len(sol), "prorrogas": sum(s["tipo"] == "Prórroga" for s in sol), "en_curso": len(abiertas),
                            "personas": len({t["asignado"] for t in abiertas}), "vencidas": sum(t["vencida"] for t in abiertas),
                            "demora": round(sum(demoras) / len(demoras), 1) if demoras else 0,
                            "pct": round(en_t / len(del_mes) * 100) if del_mes else None, "finalizadas": len(del_mes)},
            "carga": sorted(rk, key=lambda r: r["nombre"]), "tareas": _orden(abiertas)}


def de_persona(u, usuario, estado="pendientes"):
    """Las tareas de una colaboradora, para su jefe o coordinador."""
    m = db.q1("SELECT * FROM ta_miembros WHERE usuario=?", (usuario,))
    if not m or not _conduce(u, m["area"]):
        raise PermissionError("Solo el jefe o coordinador del área ve las tareas de otra persona.")
    return mias({"usuario": usuario}, estado)


# ───────────── esquema mensual de facturación ─────────────

def _regla_de_texto(plazo):
    p = atencion.norm(plazo or "").replace("º", "").replace("°", "")
    if "ultimo" in p:           # «último día del mes»: se procesa hasta fin de mes y se presenta hasta el tercer día hábil del siguiente
        return "habil:3"
    m = re.search(r"(\d{1,2})\D{0,6}dia\s+habil", p)
    if m:
        return f"habil:{int(m.group(1))}"
    m = re.search(r"dia\s+(\d{1,2})", p)
    return f"dia:{int(m.group(1))}" if m and 1 <= int(m.group(1)) <= 31 else ""


def _regla_valida(r):
    m = re.fullmatch(r"(dia|habil):(\d{1,2})", r or "")
    return r in ("ultimo", "ultimo_sig") or bool(m and 1 <= int(m.group(2)) <= (31 if m.group(1) == "dia" else 22))


def _regla_txt(r):
    if r == "ultimo":
        return "Último día del mes en que empieza"
    if r == "ultimo_sig":
        return "Último día del mes siguiente"
    k, n = r.split(":")
    return f"{n}.º día hábil del mes siguiente" if k == "habil" else f"Hasta el día {n}"


def tope_ciclo(regla, inicio, fer):
    """Tope de la tarea que empieza el 25: si cae en día no hábil, se adelanta al hábil anterior."""
    y, m = (inicio.year + (inicio.month == 12), inicio.month % 12 + 1)
    if regla == "ultimo":
        return _habil_anterior(date(inicio.year, inicio.month, calendar.monthrange(inicio.year, inicio.month)[1]), fer)
    if regla == "ultimo_sig":
        return _habil_anterior(date(y, m, calendar.monthrange(y, m)[1]), fer)
    k, n = regla.split(":")
    n = int(n)
    if k == "habil":
        d, c = date(y, m, 1) - timedelta(days=1), 0
        while c < n:
            d += timedelta(days=1)
            c += _habil(d, fer)
        return d
    if n > inicio.day:                                        # un día 26 a 31 es del mismo mes en que empieza
        return _habil_anterior(date(inicio.year, inicio.month, min(n, calendar.monthrange(inicio.year, inicio.month)[1])), fer)
    return _habil_anterior(date(y, m, min(n, calendar.monthrange(y, m)[1])), fer)


def empieza(modo, inicio, fer):
    """Cuándo empieza a correr la tarea: el 25, o el primer día hábil del mes siguiente si el período abarca el mes completo."""
    if modo != "habil1":
        return inicio
    d = date(inicio.year + (inicio.month == 12), inicio.month % 12 + 1, 1)
    while not _habil(d, fer):
        d += timedelta(days=1)
    return d


def ciclo(hoy=None):
    """El día 25 en que empezó el proceso vigente."""
    hoy = hoy or date.today()
    if hoy.day >= DIA_INICIO:
        return date(hoy.year, hoy.month, DIA_INICIO)
    return date(hoy.year - (hoy.month == 1), (hoy.month - 2) % 12 + 1, DIA_INICIO)


def _por_persona():
    return {_clave(m["persona"]): m for m in db.q("SELECT m.* FROM ta_miembros m JOIN usuarios u ON u.usuario=m.usuario WHERE u.activo=1")}


def _suplentes():
    pp = _por_persona()
    r = {}
    for f in db.q("SELECT id, ref_suplente FROM financiadores"):
        m = pp.get(_clave(f["ref_suplente"] or ""))
        if m:
            r[f["id"]] = m["usuario"]
    return r


def esquema(hoy=None):
    fer, ini, pp = atencion.feriados(), ciclo(hoy), _por_persona()
    usuarios = {m["usuario"]: m for m in pp.values()}
    prox = date(ini.year + (ini.month == 12), ini.month % 12 + 1, DIA_INICIO)
    prop = {e["fin_id"]: e for e in db.q("SELECT * FROM ta_esquema")}
    filas = []
    for f in db.q("SELECT id, nombre, ref_principal, ref_suplente, plazo FROM financiadores ORDER BY nombre"):
        e = prop.get(f["id"]) or {}
        regla = e.get("regla") or _regla_de_texto(f["plazo"])
        m = usuarios.get(e.get("responsable") or "") or pp.get(_clave(f["ref_principal"] or ""))
        sup = pp.get(_clave(f["ref_suplente"] or ""))
        # Con tope en días hábiles del mes siguiente (OSDE, SEROS) el período es el mes completo: corre desde el primer día hábil
        modo = e.get("inicio") or ("habil1" if regla.startswith("habil") else "25")
        filas.append({"id": f["id"], "nombre": f["nombre"], "activa": bool(e.get("activa", 1)), "referente": f["ref_principal"] or "", "suplente": f["ref_suplente"] or "",
                      "suplente_usuario": sup["usuario"] if sup else "", "responsable": m["usuario"] if m else "", "responsable_nombre": m["persona"] if m else "",
                      "fijado": bool(e.get("responsable")), "plazo": f["plazo"] or "", "regla": regla, "inicio": modo,
                      "empieza": empieza(modo, ini, fer).isoformat(), "empieza_txt": "Primer día hábil del mes siguiente" if modo == "habil1" else "Día 25", "regla_txt": _regla_txt(regla) if regla else "",
                      "tope": tope_ciclo(regla, ini, fer).isoformat() if regla else "", "tope_prox": tope_ciclo(regla, prox, fer).isoformat() if regla else ""})
    return {"filas": filas, "inicio": ini.isoformat(), "proximo": prox.isoformat(), "periodo": ini.strftime("%m/%Y"),
            "equipo": [{"usuario": m["usuario"], "persona": m["persona"], "area": m["area"]} for m in sorted(usuarios.values(), key=lambda m: m["persona"])],
            "generadas": db.scalar("SELECT COUNT(*) FROM ta_generadas WHERE periodo=?", (ini.strftime("%Y-%m"),))}


def _puede_esquema(u):
    a = _ambito(u)
    if a is not None and atencion.norm(atencion.AREA_OS) not in {atencion.norm(x) for x in a}:
        raise PermissionError("El esquema mensual lo administra la jefatura o coordinación de Facturación.")


def guardar_esquema(fid, d, u):
    _puede_esquema(u)
    if not db.q1("SELECT 1 FROM financiadores WHERE id=?", (fid,)):
        raise LookupError("No existe la obra social.")
    regla = _txt(d.get("regla"), 20)
    if regla and not _regla_valida(regla):
        raise ValueError("El tope no es válido.")
    modo = d.get("inicio") if d.get("inicio") in ("25", "habil1") else None
    resp = _txt(d.get("responsable"), 80)
    if resp and not db.q1("SELECT 1 FROM ta_miembros WHERE usuario=?", (resp,)):
        raise ValueError("La persona elegida no está en el equipo de tareas.")
    with db.tx() as c:
        c.execute("INSERT INTO ta_esquema(fin_id, activa, responsable, regla, inicio) VALUES (?,?,?,?,?) ON CONFLICT(fin_id) DO UPDATE SET activa=excluded.activa, responsable=excluded.responsable, regla=excluded.regla, inicio=excluded.inicio",
                  (fid, 1 if d.get("activa", True) else 0, resp or None, regla or None, modo))
    return {"id": fid, "activa": bool(d.get("activa", True)), "regla": regla, "responsable": resp, "creadas": generar_mensuales()}


def generar_mensuales(hoy=None):
    """Crea las tareas del proceso que empezó el último día 25: una por obra social activa con responsable y tope. No repite."""
    ini = ciclo(hoy)
    per = ini.strftime("%Y-%m")
    hechas = {g["fin_id"] for g in db.q("SELECT fin_id FROM ta_generadas WHERE periodo=?", (per,))}
    filas = esquema(hoy)["filas"]
    dia = (hoy or date.today()).isoformat()
    faltan = [f for f in filas if f["activa"] and f["responsable"] and f["regla"] and f["id"] not in hechas and f["empieza"] <= dia]
    # Si cambió cuándo empieza, se corrige en las tareas del proceso vigente que siguen con quien las recibió
    inicios = {f["id"]: f["empieza"] for f in filas}
    mov = [t for t in db.q(f"SELECT t.id, t.fin_id, t.creada FROM ta_tareas t JOIN ta_generadas g ON g.tarea_id=t.id WHERE g.periodo=? AND t.origen_id IS NULL AND t.asignado_por='sistema' AND t.estado IN ({','.join('?' * len(ABIERTAS))})", (per, *ABIERTAS))
           if inicios.get(t["fin_id"]) and inicios[t["fin_id"]] != t["creada"][:10]]
    if mov:
        with db.tx() as c:
            for t in mov:
                c.execute("UPDATE ta_tareas SET creada=? WHERE id=?", (inicios[t["fin_id"]] + " 00:00:00", t["id"]))
                _evento(c, t["id"], "sistema", "Inicio corregido", f"Según el esquema mensual: empieza a correr el {_dma(inicios[t['fin_id']])}")
    # Si cambió el tope del esquema, se corrige en las tareas del proceso vigente a las que nadie les tocó el tope
    topes = {f["id"]: f["tope"] for f in filas if f["tope"]}
    viejas = [t for t in db.q(f"SELECT t.id, t.fin_id, t.tope FROM ta_tareas t JOIN ta_generadas g ON g.tarea_id=t.id WHERE g.periodo=? AND t.tope=t.tope_original AND t.estado IN ({','.join('?' * len(ABIERTAS))})", (per, *ABIERTAS))
              if topes.get(t["fin_id"]) and topes[t["fin_id"]] != t["tope"]]
    if viejas:
        with db.tx() as c:
            for t in viejas:
                c.execute("UPDATE ta_tareas SET tope=?, tope_original=?, aviso_venc=0 WHERE id=?", (topes[t["fin_id"]], topes[t["fin_id"]], t["id"]))
                _evento(c, t["id"], "sistema", "Tope corregido", f"Según el esquema mensual: {_dma(t['tope'])} → {_dma(topes[t['fin_id']])}")
    if not faltan:
        return 0
    with db.tx() as c:
        for f in faltan:
            if c.execute("SELECT 1 FROM ta_generadas WHERE periodo=? AND fin_id=?", (per, f["id"])).fetchone():
                continue
            tid, _ = _alta(c, f"Facturación {f['nombre']} · {ini.strftime('%m/%Y')}"[:160],
                           "Tarea mensual del proceso de facturación: cargar las prestaciones, dejarlas aprobadas, emitir la factura y presentarla a la obra social. Se finaliza al presentar en el portal, no al emitir la factura.",
                           f["responsable"], "sistema", f["tope"], "Mensual", creada=f"{f['empieza']} 00:00:00", fin_id=f["id"], os=f["nombre"], periodo=ini.strftime("%m/%Y"))
            c.execute("INSERT INTO ta_generadas(periodo, fin_id, tarea_id) VALUES (?,?,?)", (per, f["id"], tid))
            _evento(c, tid, "sistema", "Asignada", f"Esquema mensual · empieza el {_dma(f['empieza'])} · tope {_dma(f['tope'])}")
    return len(faltan)


# ───────────── avisos por mail ─────────────

AVISO_DIAS = 2          # se avisa cuando faltan dos días hábiles o menos para el tope
_candado = threading.Lock()


def ordenar(u, usuario, ids):
    """Quien asigna fija el orden en que la colaboradora tiene que trabajar sus pendientes. Si cambia, se le avisa."""
    m = db.q1("SELECT * FROM ta_miembros WHERE usuario=?", (usuario,))
    if not m or not _conduce(u, m["area"]):
        raise PermissionError("Solo el jefe o coordinador del área ordena las prioridades.")
    if not isinstance(ids, list):
        raise ValueError("El orden no es válido.")
    with db.tx() as c:
        ab = _por_prioridad([dict(t) for t in c.execute(f"SELECT * FROM ta_tareas WHERE asignado=? AND estado IN ({','.join('?' * len(ABIERTAS))})", (usuario, *ABIERTAS)).fetchall()])
        por = {t["id"]: t for t in ab}
        nuevo = [i for i in dict.fromkeys(ids) if i in por] + [t["id"] for t in ab if t["id"] not in ids]
        antes = [t["id"] for t in ab]
        if nuevo == antes and all(t["prioridad"] is not None for t in ab):
            return {"cambio": False, "usuario": usuario, "tareas": len(ab)}
        for n, tid in enumerate(nuevo, 1):
            c.execute("UPDATE ta_tareas SET prioridad=? WHERE id=?", (n, tid))
            if antes.index(tid) + 1 != n:
                _evento(c, tid, u["usuario"], "Prioridad modificada", f"Pasa del puesto {antes.index(tid) + 1} al {n} de {len(nuevo)}")
        c.execute("UPDATE ta_miembros SET orden_fecha=?, orden_por=? WHERE usuario=?", (_ahora(), u["usuario"], usuario))
    if nuevo != antes and usuario != u["usuario"]:
        mail = db.scalar("SELECT mail FROM usuarios WHERE usuario=? AND activo=1", (usuario,)) or ""
        if atencion.mail_valido(mail):
            quien = _nombres().get(u["usuario"], u["usuario"])
            _mail(mail, "Cambió la prioridad de tus tareas", f"{quien} modificó el orden de prioridad de tus tareas. Trabajalas en este orden:",
                  [{**por[i], "titulo": ("URGENTE · " if por[i]["urgente"] else "") + por[i]["titulo"]} for i in nuevo], atencion.feriados(), date.today(), True)
    return {"cambio": True, "usuario": usuario, "tareas": len(nuevo)}


def _mail(para, asunto, intro, tareas, fer, hoy, numerar=False):
    def linea(t):
        r = dias_habiles(hoy, _d(t["tope"]), fer)
        cuando = f"venció hace {-r} día{'s' if r != -1 else ''} hábil{'es' if r != -1 else ''}" if r < 0 else "vence hoy" if _d(t["tope"]) == hoy else f"faltan {r} día{'s' if r != 1 else ''} hábil{'es' if r != 1 else ''}"
        return f"{t['titulo']} · tope {_dma(t['tope'])} ({cuando})"
    lineas, url = [linea(t) for t in tareas], os.environ.get("APP_URL", "").strip()
    pie = "Ingresá a la aplicación, sección Seguimiento de tareas → Mis tareas, para gestionarlas."
    cuerpo = intro + "\n\n" + "\n".join((f"{n}. " if numerar else "- ") + x for n, x in enumerate(lineas, 1)) + "\n\n" + pie + (f"\n{url}" if url else "")
    h = ('<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;line-height:1.5;color:#1f2733;max-width:560px">'
         f'<p style="margin:0 0 12px">{html.escape(intro)}</p><{"ol" if numerar else "ul"} style="margin:0 0 14px;padding-left:22px">' + "".join(f'<li style="margin:0 0 6px">{html.escape(x)}</li>' for x in lineas)
         + f'</{"ol" if numerar else "ul"}><p style="margin:0 0 14px">{html.escape(pie)}</p>'
         + (f'<p style="margin:6px 0 18px"><a href="{html.escape(url, quote=True)}" style="display:inline-block;background:#2f4a6d;color:#ffffff;text-decoration:none;font-weight:bold;padding:11px 20px;border-radius:6px">Abrir la aplicación</a></p>' if url else "")
         + '<p style="margin:18px 0 0;color:#667085">Seguimiento de tareas · Colegio Médico del Sur del Chubut</p></div>')
    atencion.enviar_mail([para], asunto, cuerpo, "tareas", html_cuerpo=h, cuenta="TA")   # casilla propia: variables TA_SMTP_*


def avisar(ahora=None):
    """Un mail por persona con sus tareas recién asignadas y otro con las que están por vencer. Cada tarea se avisa una vez por tope."""
    ahora = ahora or datetime.now()
    hoy, fer = ahora.date(), atencion.feriados()
    en_horario = _habil(hoy, fer) and ahora.hour >= 8           # las de vencimiento no salen de noche ni en fin de semana
    with _candado:
        ab = db.q(f"SELECT * FROM ta_tareas WHERE estado IN ({','.join('?' * len(ABIERTAS))}) AND (aviso_asig=0 OR aviso_venc=0) ORDER BY tope, id", ABIERTAS)
        cerca = lambda t: dias_habiles(hoy, _d(t["tope"]), fer) <= AVISO_DIAS
        nuevas = [t for t in ab if not t["aviso_asig"]]
        porv = [t for t in ab if t["aviso_asig"] and not t["aviso_venc"] and cerca(t)] if en_horario else []
        if not nuevas and not porv:
            return {"nuevas": 0, "por_vencer": 0}
        with db.tx() as c:
            for t in nuevas:
                c.execute("UPDATE ta_tareas SET aviso_asig=1, aviso_venc=? WHERE id=?", (1 if cerca(t) else t["aviso_venc"], t["id"]))
            for t in porv:
                c.execute("UPDATE ta_tareas SET aviso_venc=1 WHERE id=?", (t["id"],))
    mails = {x["usuario"]: x["mail"] or "" for x in db.q("SELECT usuario, mail FROM usuarios WHERE activo=1")}
    for grupo, asunto, intro in ((nuevas, "Tareas nuevas asignadas", "Te asignaron {n}:"), (porv, "Tareas próximas a vencer", "Tenés {n} por vencer o ya vencida{s}:")):
        por = {}
        for t in grupo:
            por.setdefault(t["asignado"], []).append(t)
        for usuario, ts in por.items():
            if atencion.mail_valido(mails.get(usuario, "")):
                n = f"{len(ts)} tarea{'s' if len(ts) != 1 else ''}" + (" nueva" + ("s" if len(ts) != 1 else "") if grupo is nuevas else "")
                _mail(mails[usuario], f"{asunto}: {len(ts)}", intro.format(n=n, s="s" if len(ts) != 1 else ""), ts, fer, hoy)
    return {"nuevas": len(nuevas), "por_vencer": len(porv)}


def _ciclo():
    while True:
        try:
            generar_mensuales()
            avisar()
        except Exception:
            pass
        time.sleep(600)


def iniciar():
    preparar()
    threading.Thread(target=_ciclo, daemon=True).start()
