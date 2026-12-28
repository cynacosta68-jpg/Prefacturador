"""Ayuda: tutoriales en video y preguntas frecuentes de cada sección, y consultas de los usuarios al administrador.

Los videos se guardan en DATA_DIR/ayuda/videos (fuera de la base, para que la copia diaria no crezca). Las preguntas
frecuentes iniciales se cargan una sola vez; después se editan desde «Administrar ayuda».
"""
import os
import re
import uuid
from datetime import datetime

from . import atencion, db

CARPETA = os.path.join(db.DATA_DIR, "ayuda", "videos")
MAX_VIDEO = int(float(os.environ.get("AYUDA_VIDEO_MB", "80")) * 1024 * 1024)

# (clave, nombre, módulo que hay que tener para verla; None = todos; "admin" = solo el administrador)
SECCIONES = [("general", "Primeros pasos", None), ("prefact", "Pre-facturación", "prefact"), ("seros", "S.E.R.O.S.", "prefact"),
             ("atencion", "Atención al socio", "atencion"), ("factprof", "Facturación a profesionales", "factprof"),
             ("tareas", "Seguimiento de tareas", "tareas"), ("portal", "Portal de presentación", "prefact"),
             ("admin", "Administración", "admin")]
NOMBRES = {k: n for k, n, _ in SECCIONES}

ESQUEMA = """
CREATE TABLE IF NOT EXISTS ay_videos (id INTEGER PRIMARY KEY AUTOINCREMENT, seccion TEXT NOT NULL, titulo TEXT NOT NULL, descripcion TEXT NOT NULL DEFAULT '',
  archivo TEXT NOT NULL, bytes INTEGER NOT NULL DEFAULT 0, duracion INTEGER NOT NULL DEFAULT 0, orden INTEGER NOT NULL DEFAULT 0, creado TEXT NOT NULL, creado_por TEXT);
CREATE TABLE IF NOT EXISTS ay_faq (id INTEGER PRIMARY KEY AUTOINCREMENT, seccion TEXT NOT NULL, tema TEXT NOT NULL DEFAULT '', pregunta TEXT NOT NULL, respuesta TEXT NOT NULL,
  video_id INTEGER, orden INTEGER NOT NULL DEFAULT 0, activo INTEGER NOT NULL DEFAULT 1, modificado TEXT, modificado_por TEXT);
CREATE TABLE IF NOT EXISTS ay_votos (faq_id INTEGER NOT NULL, usuario TEXT NOT NULL, util INTEGER NOT NULL, fecha TEXT NOT NULL, PRIMARY KEY (faq_id, usuario));
CREATE TABLE IF NOT EXISTS ay_consultas (id INTEGER PRIMARY KEY AUTOINCREMENT, usuario TEXT NOT NULL, seccion TEXT NOT NULL, texto TEXT NOT NULL, creada TEXT NOT NULL,
  estado TEXT NOT NULL DEFAULT 'Pendiente', respuesta TEXT, respondida TEXT, respondio TEXT, faq_id INTEGER);
"""


def _ahora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _txt(v, largo):
    return re.sub(r"[ \t]+", " ", str(v or "")).strip()[:largo]


def preparar():
    os.makedirs(CARPETA, mode=0o700, exist_ok=True)
    with db.tx() as c:
        for sentencia in ESQUEMA.split(";"):
            if sentencia.strip():
                c.execute(sentencia)
        if not c.execute("SELECT 1 FROM ay_faq LIMIT 1").fetchone():
            from .ayuda_inicial import PREGUNTAS
            n = 0
            for seccion, tema, pregunta, respuesta in PREGUNTAS:
                n += 1
                c.execute("INSERT INTO ay_faq(seccion, tema, pregunta, respuesta, orden, modificado, modificado_por) VALUES (?,?,?,?,?,?,?)",
                          (seccion, tema, pregunta, respuesta.strip(), n, _ahora(), "sistema"))


def secciones_de(u):
    return [k for k, _, mod in SECCIONES if mod is None or (mod == "admin" and u["rol"] == "admin") or mod in u["modulos"]]


def _video(v):
    return {"id": v["id"], "seccion": v["seccion"], "titulo": v["titulo"], "descripcion": v["descripcion"], "duracion": v["duracion"],
            "bytes": v["bytes"], "orden": v["orden"], "creado": v["creado"]}


def ver(u):
    """Todo lo que ve un usuario: sus secciones con videos y preguntas, y las consultas que envió."""
    mias = secciones_de(u)
    videos = [_video(v) for v in db.q("SELECT * FROM ay_videos ORDER BY seccion, orden, id") if v["seccion"] in mias]
    votos = {v["faq_id"]: v["util"] for v in db.q("SELECT faq_id, util FROM ay_votos WHERE usuario=?", (u["usuario"],))}
    ids = {v["id"] for v in videos}
    faqs = [{"id": f["id"], "seccion": f["seccion"], "tema": f["tema"], "pregunta": f["pregunta"], "respuesta": f["respuesta"],
             "video_id": f["video_id"] if f["video_id"] in ids else None, "mi_voto": votos.get(f["id"])}
            for f in db.q("SELECT * FROM ay_faq WHERE activo=1 ORDER BY seccion, orden, id") if f["seccion"] in mias]
    return {"secciones": [{"id": k, "nombre": NOMBRES[k], "videos": sum(v["seccion"] == k for v in videos), "faqs": sum(f["seccion"] == k for f in faqs)} for k in mias],
            "videos": videos, "faqs": faqs, "admin": u["rol"] == "admin", "max_mb": MAX_VIDEO // (1024 * 1024),
            "consultas": db.q("SELECT id, seccion, texto, creada, estado, respuesta, respondida FROM ay_consultas WHERE usuario=? ORDER BY id DESC LIMIT 30", (u["usuario"],)),
            "pendientes": db.scalar("SELECT COUNT(*) FROM ay_consultas WHERE estado='Pendiente'") if u["rol"] == "admin" else 0}


def votar(u, fid, util):
    if not db.q1("SELECT 1 FROM ay_faq WHERE id=?", (fid,)):
        raise LookupError("No existe la pregunta.")
    with db.tx() as c:
        c.execute("INSERT INTO ay_votos(faq_id, usuario, util, fecha) VALUES (?,?,?,?) ON CONFLICT(faq_id, usuario) DO UPDATE SET util=excluded.util, fecha=excluded.fecha",
                  (fid, u["usuario"], 1 if util else 0, _ahora()))
    return {"ok": True}


def _mail(para, asunto, cuerpo):
    para = [m for m in para if atencion.mail_valido(m)]
    if para:
        atencion.enviar_mail(para, asunto, cuerpo, "ayuda", cuenta="TA")      # sale de la casilla de avisos automáticos


def consultar(u, d):
    seccion = d.get("seccion") if d.get("seccion") in secciones_de(u) else "general"
    texto = str(d.get("texto") or "").strip()[:2000]
    if len(texto) < 10:
        raise ValueError("Contanos tu consulta con un poco más de detalle.")
    with db.tx() as c:
        cid = c.execute("INSERT INTO ay_consultas(usuario, seccion, texto, creada) VALUES (?,?,?,?)", (u["usuario"], seccion, texto, _ahora())).lastrowid
    nombre = u.get("nombre") or u["usuario"]
    _mail([x["mail"] for x in db.q("SELECT mail FROM usuarios WHERE rol='admin' AND activo=1")], f"Nueva consulta en Ayuda · {NOMBRES[seccion]}",
          f"{nombre} envió una consulta desde la sección {NOMBRES[seccion]}:\n\n{texto}\n\nSe responde en Ayuda → Administrar ayuda.")
    return {"id": cid, "seccion": seccion}


# ───────────── administración ─────────────
def administrar():
    nom = {x["usuario"]: x["nombre"] or x["usuario"] for x in db.q("SELECT usuario, nombre FROM usuarios")}
    votos = {v["faq_id"]: v for v in db.q("SELECT faq_id, SUM(util) si, SUM(1-util) no FROM ay_votos GROUP BY faq_id")}
    cons = db.q("SELECT * FROM ay_consultas ORDER BY estado='Pendiente' DESC, id DESC LIMIT 200")
    for x in cons:
        x["nombre"] = nom.get(x["usuario"], x["usuario"])
    faqs = db.q("SELECT * FROM ay_faq ORDER BY seccion, orden, id")
    for f in faqs:
        f["si"], f["no"] = (votos.get(f["id"]) or {}).get("si") or 0, (votos.get(f["id"]) or {}).get("no") or 0
    usado = sum(v["bytes"] for v in db.q("SELECT bytes FROM ay_videos"))
    return {"consultas": cons, "faqs": faqs, "videos": [_video(v) for v in db.q("SELECT * FROM ay_videos ORDER BY seccion, orden, id")],
            "secciones": [{"id": k, "nombre": n} for k, n, _ in SECCIONES], "max_mb": MAX_VIDEO // (1024 * 1024), "usado_mb": round(usado / 1048576, 1)}


def _seccion(v):
    if v not in NOMBRES:
        raise ValueError("Elegí la sección.")
    return v


def guardar_faq(d, u, fid=None):
    seccion, tema = _seccion(d.get("seccion")), _txt(d.get("tema"), 60)
    pregunta, respuesta = _txt(d.get("pregunta"), 200), str(d.get("respuesta") or "").strip()[:4000]
    if len(pregunta) < 8 or len(respuesta) < 8:
        raise ValueError("Escribí la pregunta y su respuesta.")
    video = int(d["video_id"]) if d.get("video_id") else None
    if video and not db.q1("SELECT 1 FROM ay_videos WHERE id=?", (video,)):
        raise ValueError("El video elegido ya no existe.")
    with db.tx() as c:
        if fid:
            if not c.execute("SELECT 1 FROM ay_faq WHERE id=?", (fid,)).fetchone():
                raise LookupError("No existe la pregunta.")
            c.execute("UPDATE ay_faq SET seccion=?, tema=?, pregunta=?, respuesta=?, video_id=?, activo=?, orden=?, modificado=?, modificado_por=? WHERE id=?",
                      (seccion, tema, pregunta, respuesta, video, 0 if d.get("activo") is False else 1, int(d.get("orden") or 0), _ahora(), u["usuario"], fid))
        else:
            orden = (c.execute("SELECT MAX(orden) FROM ay_faq WHERE seccion=?", (seccion,)).fetchone()[0] or 0) + 1
            fid = c.execute("INSERT INTO ay_faq(seccion, tema, pregunta, respuesta, video_id, orden, modificado, modificado_por) VALUES (?,?,?,?,?,?,?,?)",
                            (seccion, tema, pregunta, respuesta, video, orden, _ahora(), u["usuario"])).lastrowid
    return {"id": fid, "seccion": seccion}


def borrar_faq(fid):
    with db.tx() as c:
        if not c.execute("DELETE FROM ay_faq WHERE id=?", (fid,)).rowcount:
            raise LookupError("No existe la pregunta.")
        c.execute("DELETE FROM ay_votos WHERE faq_id=?", (fid,))
    return {"ok": True}


def responder(cid, d, u):
    x = db.q1("SELECT * FROM ay_consultas WHERE id=?", (cid,))
    if not x:
        raise LookupError("No existe la consulta.")
    respuesta = str(d.get("respuesta") or "").strip()[:4000]
    if len(respuesta) < 5:
        raise ValueError("Escribí la respuesta.")
    faq = None
    if d.get("publicar"):          # la consulta pasa a ser una pregunta frecuente de su sección
        faq = guardar_faq({"seccion": x["seccion"], "tema": d.get("tema"), "pregunta": d.get("pregunta") or x["texto"][:200], "respuesta": respuesta}, u)["id"]
    with db.tx() as c:
        c.execute("UPDATE ay_consultas SET estado='Respondida', respuesta=?, respondida=?, respondio=?, faq_id=COALESCE(?, faq_id) WHERE id=?",
                  (respuesta, _ahora(), u["usuario"], faq, cid))
    _mail([db.scalar("SELECT mail FROM usuarios WHERE usuario=? AND activo=1", (x["usuario"],)) or ""], "Respondieron tu consulta de Ayuda",
          f"Tu consulta:\n{x['texto']}\n\nRespuesta:\n{respuesta}\n\nTambién la ves en la aplicación, en Ayuda → Mis consultas.")
    return {"id": cid, "usuario": x["usuario"], "faq_id": faq}


# ───────────── videos ─────────────
def nuevo_archivo():
    nombre = uuid.uuid4().hex + ".mp4"
    return nombre, os.path.join(CARPETA, nombre)


def descartar(nombre):
    ruta = os.path.join(CARPETA, os.path.basename(nombre))
    if os.path.isfile(ruta):
        os.remove(ruta)


def alta_video(d, nombre, tam, u):
    try:
        seccion, titulo = _seccion(d.get("seccion")), _txt(d.get("titulo"), 120)
        if len(titulo) < 4:
            raise ValueError("Escribí el título del video.")
        dur = max(0, min(int(float(d.get("duracion") or 0)), 6 * 3600))
    except (ValueError, TypeError):
        descartar(nombre)
        raise
    with db.tx() as c:
        orden = (c.execute("SELECT MAX(orden) FROM ay_videos WHERE seccion=?", (seccion,)).fetchone()[0] or 0) + 1
        vid = c.execute("INSERT INTO ay_videos(seccion, titulo, descripcion, archivo, bytes, duracion, orden, creado, creado_por) VALUES (?,?,?,?,?,?,?,?,?)",
                        (seccion, titulo, _txt(d.get("descripcion"), 200), nombre, tam, dur, orden, _ahora(), u["usuario"])).lastrowid
    return {"id": vid, "seccion": seccion, "titulo": titulo, "mb": round(tam / 1048576, 1)}


def editar_video(vid, d):
    seccion, titulo = _seccion(d.get("seccion")), _txt(d.get("titulo"), 120)
    if len(titulo) < 4:
        raise ValueError("Escribí el título del video.")
    with db.tx() as c:
        v = c.execute("SELECT orden, duracion FROM ay_videos WHERE id=?", (vid,)).fetchone()
        if not v:
            raise LookupError("No existe el video.")
        orden = int(d["orden"]) if d.get("orden") is not None else v["orden"]
        dur = max(0, min(int(float(d["duracion"])), 6 * 3600)) if d.get("duracion") else v["duracion"]
        c.execute("UPDATE ay_videos SET seccion=?, titulo=?, descripcion=?, orden=?, duracion=? WHERE id=?",
                  (seccion, titulo, _txt(d.get("descripcion"), 200), orden, dur, vid))
    return {"id": vid, "titulo": titulo}


def borrar_video(vid):
    v = db.q1("SELECT * FROM ay_videos WHERE id=?", (vid,))
    if not v:
        raise LookupError("No existe el video.")
    with db.tx() as c:
        c.execute("DELETE FROM ay_videos WHERE id=?", (vid,))
        c.execute("UPDATE ay_faq SET video_id=NULL WHERE video_id=?", (vid,))
    descartar(v["archivo"])
    return {"titulo": v["titulo"]}


def ruta_video(vid, u):
    v = db.q1("SELECT * FROM ay_videos WHERE id=?", (vid,))
    if not v or v["seccion"] not in secciones_de(u):
        raise LookupError("No existe el video.")
    ruta = os.path.join(CARPETA, os.path.basename(v["archivo"]))
    if not os.path.isfile(ruta):
        raise LookupError("El archivo del video no está en el servidor: hay que volver a subirlo.")
    return ruta
