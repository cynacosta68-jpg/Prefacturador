"""Atención al socio · Recepción de facturación mensual.

Por cada período de entrega se anota quién trajo su facturación, cuándo, de qué obras sociales y, si la trajo una
secretaria u otra persona, quién fue. Sirve para controlar los momentos de entrega: cuánta gente entrega y quién lo
hace fuera de término.
"""
import json
import re
import uuid
from datetime import date, datetime

from . import db

ESQUEMA = """
CREATE TABLE IF NOT EXISTS as_rec_periodos (id INTEGER PRIMARY KEY AUTOINCREMENT, mes TEXT UNIQUE NOT NULL, limite TEXT, creado TEXT NOT NULL, creado_por TEXT, cerrado TEXT, cerrado_por TEXT);
CREATE TABLE IF NOT EXISTS as_rec_entregas (id INTEGER PRIMARY KEY AUTOINCREMENT, periodo_id INTEGER NOT NULL, fecha TEXT NOT NULL, cuenta TEXT NOT NULL, profesional TEXT NOT NULL,
  especialidad TEXT, obras TEXT NOT NULL, observaciones TEXT, tercero TEXT, visita TEXT NOT NULL, usuario TEXT NOT NULL, anulada TEXT, anulada_por TEXT, anulada_motivo TEXT);
CREATE INDEX IF NOT EXISTS ix_as_rec_p ON as_rec_entregas(periodo_id)
"""


def preparar():
    with db.tx() as c:
        for s in ESQUEMA.split(";"):
            if s.strip():
                c.execute(s)


def _ahora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _txt(v, largo):
    return re.sub(r"[ \t]+", " ", str(v or "")).strip()[:largo]


def _limite(v):
    v = str(v or "").strip()
    if not v:
        return None
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise ValueError("La fecha límite no es válida.") from None


def _nombre(mes):
    return f"Facturación {mes[5:7]}/{mes[:4]}"


def _resumen(p, filas):
    """Indicadores de un período a partir de sus recepciones vigentes."""
    lim = p["limite"]
    tarde = [f for f in filas if lim and f["fecha"][:10] > lim]
    return {"id": p["id"], "mes": p["mes"], "nombre": _nombre(p["mes"]), "limite": lim, "creado": p["creado"], "cerrado": p["cerrado"],
            "recepciones": len(filas), "profesionales": len({f["cuenta"] for f in filas}), "visitas": len({f["visita"] for f in filas}),
            "en_termino": len({f["cuenta"] for f in filas} - {f["cuenta"] for f in tarde}) if lim else None,
            "tarde": len({f["cuenta"] for f in tarde}) if lim else None, "por_terceros": len({f["cuenta"] for f in filas if f["tercero"]})}


def periodos():
    filas = {}
    for f in db.q("SELECT periodo_id, fecha, cuenta, visita, tercero FROM as_rec_entregas WHERE anulada IS NULL"):
        filas.setdefault(f["periodo_id"], []).append(f)
    return {"periodos": [_resumen(p, filas.get(p["id"], [])) for p in db.q("SELECT * FROM as_rec_periodos ORDER BY mes DESC")]}


def abrir(d, usuario):
    mes = str(d.get("mes") or "").strip()
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", mes):
        raise ValueError("Elegí el mes que se factura.")
    limite = _limite(d.get("limite"))
    with db.tx() as c:
        if c.execute("SELECT 1 FROM as_rec_periodos WHERE mes=?", (mes,)).fetchone():
            raise ValueError(f"Ya existe el período de entrega {_nombre(mes)}: abrilo desde la lista.")
        pid = c.execute("INSERT INTO as_rec_periodos(mes, limite, creado, creado_por) VALUES (?,?,?,?)", (mes, limite, _ahora(), usuario)).lastrowid
    return {"id": pid, "nombre": _nombre(mes), "limite": limite}


def _periodo(c, pid):
    p = c.execute("SELECT * FROM as_rec_periodos WHERE id=?", (pid,)).fetchone()
    if not p:
        raise LookupError("No existe el período de entrega.")
    return dict(p)


def modificar(pid, d, usuario):
    with db.tx() as c:
        p = _periodo(c, pid)
        if "limite" in d:
            c.execute("UPDATE as_rec_periodos SET limite=? WHERE id=?", (_limite(d.get("limite")), pid))
        if "cerrado" in d:
            cerrar = bool(d.get("cerrado"))
            c.execute("UPDATE as_rec_periodos SET cerrado=?, cerrado_por=? WHERE id=?", (_ahora() if cerrar else None, usuario if cerrar else None, pid))
        p = _periodo(c, pid)
    return {"id": pid, "nombre": _nombre(p["mes"]), "limite": p["limite"], "cerrado": bool(p["cerrado"])}


def ver(pid):
    with db.tx() as c:
        p = _periodo(c, pid)
    nom = {x["usuario"]: x["nombre"] or x["usuario"] for x in db.q("SELECT usuario, nombre FROM usuarios")}
    filas = db.q("SELECT * FROM as_rec_entregas WHERE periodo_id=? ORDER BY id DESC", (pid,))
    lim = p["limite"]
    for f in filas:
        f["obras"] = json.loads(f["obras"])
        f["recibio"] = nom.get(f["usuario"], f["usuario"])
        f["dias_tarde"] = (date.fromisoformat(f["fecha"][:10]) - date.fromisoformat(lim)).days if lim and f["fecha"][:10] > lim else 0
        f["condicion"] = "" if not lim else "Fuera de término" if f["dias_tarde"] else "En término"
    return {"periodo": _resumen(p, [f for f in filas if not f["anulada"]]), "filas": filas}


def registrar(pid, d, usuario):
    """Una visita: el titular con sus obras sociales, o una secretaria (u otra persona) con uno o varios profesionales."""
    por_tercero = bool(d.get("por_tercero"))
    tercero = _txt(d.get("tercero"), 120) if por_tercero else ""
    if por_tercero and len(tercero) < 3:
        raise ValueError("Escribí el nombre de la persona que entrega: es obligatorio cuando no entrega el titular.")
    items = d.get("items") if isinstance(d.get("items"), list) else []
    if not items:
        raise ValueError("Elegí el profesional.")
    if not por_tercero and len(items) > 1:
        raise ValueError("Si entrega el titular, la recepción es de un solo profesional.")
    obs = str(d.get("observaciones") or "").strip()[:1000]
    validas = {f["nombre"] for f in db.q("SELECT nombre FROM financiadores")}
    visita, ahora, listos, vistos = uuid.uuid4().hex[:12], _ahora(), [], set()
    with db.tx() as c:
        p = _periodo(c, pid)
        if p["cerrado"]:
            raise ValueError("Este período de entrega está cerrado: reabrilo para seguir cargando.")
        for it in items[:60]:
            cuenta = _txt((it or {}).get("cuenta"), 40)
            prof = c.execute("SELECT cuenta, nombre, especialidad FROM as_profesionales WHERE UPPER(cuenta)=UPPER(?)", (cuenta,)).fetchone()
            if not prof:
                raise ValueError("Elegí cada profesional de la lista.")
            if prof["cuenta"] in vistos:
                raise ValueError(f"{prof['nombre']} está dos veces: dejalo una sola vez con todas sus obras sociales.")
            vistos.add(prof["cuenta"])
            obras = sorted({str(o) for o in ((it or {}).get("obras") or []) if str(o) in validas})
            if not obras:
                raise ValueError(f"Tildá las obras sociales que se entregan de {prof['nombre']}.")
            listos.append((prof, obras))
        for prof, obras in listos:
            c.execute("INSERT INTO as_rec_entregas(periodo_id, fecha, cuenta, profesional, especialidad, obras, observaciones, tercero, visita, usuario) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (pid, ahora, prof["cuenta"], prof["nombre"], prof["especialidad"] or "", json.dumps(obras, ensure_ascii=False), obs, tercero or None, visita, usuario))
    tarde = bool(p["limite"] and ahora[:10] > p["limite"])
    return {"periodo": _nombre(p["mes"]), "profesionales": len(listos), "obras": sum(len(o) for _, o in listos), "tercero": tercero, "fuera_de_termino": tarde, "fecha": ahora}


def anular(eid, d, usuario):
    motivo = _txt(d.get("motivo"), 300)
    if len(motivo) < 5:
        raise ValueError("Indicá por qué se anula la recepción.")
    with db.tx() as c:
        e = c.execute("SELECT * FROM as_rec_entregas WHERE id=?", (eid,)).fetchone()
        if not e:
            raise LookupError("No existe la recepción.")
        if e["anulada"]:
            raise ValueError("Esa recepción ya está anulada.")
        c.execute("UPDATE as_rec_entregas SET anulada=?, anulada_por=?, anulada_motivo=? WHERE id=?", (_ahora(), usuario, motivo, eid))
    return {"id": eid, "profesional": e["profesional"], "periodo_id": e["periodo_id"]}
