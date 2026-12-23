"""Análisis de notas de crédito de MEDIFE: débitos sobre las facturas individuales de los profesionales.

Recorrido de cada partida: Solicitado (se trae desde la composición con «Analizar débitos») → Analizado (motivo del débito y si corresponde)
→ si NO corresponde: Reclamado (mail a la obra social con la documentación) → el reclamo se acepta (Finalizada) o se rechaza (pasa a corresponder)
→ si corresponde: NC solicitada (mail al profesional) → NC recibida (adjunta) → Finalizada (subida al portal y tildada «Enviada»)."""
import hashlib
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta

from . import atencion, comprobante_pdf, db, factprof
from .seguridad import ahora_txt

DIR = os.path.join(factprof.DIR, "nc")
ESTADOS = ("Solicitado", "Analizado", "Reclamado", "NC solicitada", "NC recibida", "Finalizada")
CLASES = {"debito": "Solicitud de débito", "documentacion": "Documentación del reclamo", "nc": "Nota de crédito"}
NCE, NCF = "Nota de crédito electrónica", "Nota de crédito electrónica MiPyMEs (FCE)"
ADJ_MAX = 15 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS fp_nc (
    id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL UNIQUE, factura_id INTEGER NOT NULL, estado TEXT NOT NULL DEFAULT 'Solicitado',
    importe REAL, motivo_debito TEXT, corresponde TEXT, motivo_no TEXT, creado TEXT, creado_por TEXT, analizado TEXT,
    reclamado TEXT, reclamo_destino TEXT, reclamo_mail TEXT, reclamo_resultado TEXT,
    nc_tipo TEXT, nc_mail TEXT, nc_solicitada TEXT, nc_solicitudes INTEGER NOT NULL DEFAULT 0, nc_mail_estado TEXT, token_hash TEXT, token_vence TEXT,
    nc_recibida TEXT, finalizada TEXT
);
CREATE INDEX IF NOT EXISTS ix_fpnc_f ON fp_nc(factura_id);
CREATE INDEX IF NOT EXISTS ix_fpnc_t ON fp_nc(token_hash);
CREATE TABLE IF NOT EXISTS fp_nc_archivos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, nc_id INTEGER NOT NULL, clase TEXT NOT NULL, archivo TEXT NOT NULL, nombre TEXT, bytes INTEGER, fecha TEXT, origen TEXT,
    tipo TEXT, pto_venta TEXT, nro_comp TEXT, concepto TEXT, lectura TEXT
);
CREATE TABLE IF NOT EXISTS fp_nc_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, nc_id INTEGER NOT NULL, fecha TEXT NOT NULL, usuario TEXT, tipo TEXT, detalle TEXT
)
"""


def preparar():
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with db.tx() as c:
        for s in SCHEMA.split(";"):
            if s.strip():
                c.execute(s)
        tiene = {r[1] for r in c.execute("PRAGMA table_info(fp_nc)")}
        if "exento" not in tiene:            # desglose del débito; los importes ya cargados quedan como exento
            for col in ("gravado", "iva", "exento"):
                c.execute(f"ALTER TABLE fp_nc ADD COLUMN {col} REAL")
            c.execute("UPDATE fp_nc SET gravado=0, iva=0, exento=importe WHERE importe IS NOT NULL")


def _evento(c, nid, usuario, tipo, detalle=""):
    c.execute("INSERT INTO fp_nc_eventos(nc_id, fecha, usuario, tipo, detalle) VALUES (?,?,?,?,?)", (nid, ahora_txt(), usuario, tipo, detalle))


def _nc(c, nid):
    n = c.execute("SELECT * FROM fp_nc WHERE id=?", (nid,)).fetchone()
    if not n:
        raise LookupError("Partida inexistente.")
    return n


def _ids(ids):
    try:
        ids = list(dict.fromkeys(int(x) for x in (ids or [])))
    except (TypeError, ValueError):
        raise ValueError("Selección inválida.") from None
    if not ids:
        raise ValueError("Tildá al menos una fila.")
    if len(ids) > 500:
        raise ValueError("Hasta 500 por vez.")
    return ids


# ───────────────────────── traer partidas desde la composición ─────────────────────────

def agregar(ids, usuario):
    """«Analizar débitos»: duplica las filas tildadas de la composición en el análisis de NC. Las que ya estaban no se repiten."""
    nuevas, ya = 0, 0
    with db.tx() as c:
        for iid in _ids(ids):
            i = c.execute("SELECT i.*, f.seccion, f.numero FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE i.id=?", (iid,)).fetchone()
            if not i:
                raise LookupError("Fila inexistente.")
            if i["seccion"] != "MEDIFE":
                raise ValueError("El análisis de notas de crédito es solo para MEDIFE.")
            if c.execute("SELECT 1 FROM fp_nc WHERE item_id=?", (iid,)).fetchone():
                ya += 1
                continue
            deb = round(i["debitado"] or 0, 2) or None
            nid = c.execute("INSERT INTO fp_nc(item_id, factura_id, estado, importe, gravado, iva, exento, creado, creado_por) VALUES (?,?,?,?,?,?,?,?,?)",
                            (iid, i["factura_id"], "Solicitado", deb, 0 if deb else None, 0 if deb else None, deb, ahora_txt(), usuario)).lastrowid
            _evento(c, nid, usuario, "Solicitado", f"Traída desde la factura {i['numero']} para analizar débitos")
            nuevas += 1
    return {"nuevas": nuevas, "ya_estaban": ya}


def quitar(nid, usuario):
    """Saca del análisis una partida traída por error. Solo mientras está en Solicitado y sin archivos."""
    with db.tx() as c:
        n = _nc(c, nid)
        if n["estado"] != "Solicitado" or c.execute("SELECT 1 FROM fp_nc_archivos WHERE nc_id=?", (nid,)).fetchone():
            raise ValueError("Esa partida ya tiene gestión hecha: no se puede quitar.")
        c.execute("DELETE FROM fp_nc_eventos WHERE nc_id=?", (nid,))
        c.execute("DELETE FROM fp_nc WHERE id=?", (nid,))
    return {"factura_id": n["factura_id"]}


# ───────────────────────── consultas ─────────────────────────

def listar():
    """Resumen por factura general de MEDIFE que tiene partidas en análisis."""
    filas = db.q("SELECT f.id, f.numero, f.os_nombre, f.presentacion, f.emision, f.total_cobrar, COUNT(n.id) AS partidas, COALESCE(SUM(n.importe),0) AS importe, "
                 + ", ".join(f"SUM(n.estado='{e}') AS e{k}" for k, e in enumerate(ESTADOS))
                 + " FROM fp_nc n JOIN fp_facturas f ON f.id=n.factura_id GROUP BY f.id ORDER BY f.emision DESC, f.numero DESC")
    for f in filas:
        f["estados"] = {e: f.pop(f"e{k}") or 0 for k, e in enumerate(ESTADOS)}
    return {"filas": filas, "estados": ESTADOS}


def detalle(fid):
    f = db.q1("SELECT id, numero, os_nombre, presentacion, emision, vencimiento, total_cobrar, periodo_desde, periodo_hasta FROM fp_facturas WHERE id=? AND seccion='MEDIFE'", (fid,))
    if not f:
        raise LookupError("Factura inexistente.")
    ncs = db.q("SELECT n.id, n.estado, n.importe, n.corresponde, n.motivo_debito, n.nc_tipo, n.nc_mail_estado, n.reclamo_mail, i.profesional, i.matricula, i.total, i.debitado, "
               "(SELECT COUNT(*) FROM fp_nc_archivos a WHERE a.nc_id=n.id) AS archivos "
               "FROM fp_nc n JOIN fp_items i ON i.id=n.item_id WHERE n.factura_id=? ORDER BY i.profesional", (fid,))
    return {"factura": f, "partidas": ncs, "portal": factprof.SECCIONES["MEDIFE"]["portal"]}


def ver(nid):
    n = db.q1("SELECT n.*, i.profesional, i.matricula, i.total, i.debitado, i.tipo_comp, f.numero, f.periodo_desde, f.periodo_hasta "
              "FROM fp_nc n JOIN fp_items i ON i.id=n.item_id JOIN fp_facturas f ON f.id=n.factura_id WHERE n.id=?", (nid,))
    if not n:
        raise LookupError("Partida inexistente.")
    n.pop("token_hash", None)
    cfg = factprof._valores()
    p = db.q1("SELECT mail FROM as_profesionales WHERE UPPER(cuenta)=?", ((n["matricula"] or "").upper(),))
    return {"nc": n, "archivos": db.q("SELECT id, clase, nombre, bytes, fecha, origen, tipo, pto_venta, nro_comp, concepto, lectura FROM fp_nc_archivos WHERE nc_id=? ORDER BY id", (nid,)),
            "eventos": db.q("SELECT fecha, usuario, tipo, detalle FROM fp_nc_eventos WHERE nc_id=? ORDER BY id", (nid,)),
            "factura_prof": db.q("SELECT tipo, pto_venta, nro_comp FROM fp_archivos WHERE item_id=? AND COALESCE(nro_comp,'')<>'' ORDER BY id DESC LIMIT 1", (n["item_id"],)),
            "reclamo_mails": cfg.get("nc.reclamo_mails", ""), "mail_profesional": (p or {}).get("mail") or "",
            "portal": factprof.SECCIONES["MEDIFE"]["portal"], "clases": CLASES, "tipos_nc": [NCE, NCF]}


# ───────────────────────── análisis ─────────────────────────

def analizar(nid, d, usuario):
    """Motivo del débito, importe y si corresponde o no. Con eso la partida pasa a Analizado."""
    motivo = factprof._txt(d.get("motivo_debito"), 600)
    corresponde = str(d.get("corresponde") or "").lower()
    motivo_no = factprof._txt(d.get("motivo_no"), 600)
    if any(d.get(k) not in (None, "") for k in ("gravado", "iva", "exento")):
        grav, iva, exe = (round(factprof.importe(d.get(k) or 0), 2) for k in ("gravado", "iva", "exento"))
    else:                                    # un importe único se toma como exento
        grav, iva, exe = 0.0, 0.0, round(factprof.importe(d.get("importe")), 2)
    if min(grav, iva, exe) < 0:
        raise ValueError("Los importes del débito no pueden ser negativos.")
    imp = round(grav + iva + exe, 2)
    if not motivo:
        raise ValueError("Indicá el motivo del débito.")
    if corresponde not in ("si", "no"):
        raise ValueError("Indicá si el débito corresponde o no.")
    if imp <= 0:
        raise ValueError("Indicá el importe del débito: neto gravado, IVA o exento.")
    if corresponde == "no" and not motivo_no:
        raise ValueError("Indicá por qué no corresponde el débito.")
    with db.tx() as c:
        n = _nc(c, nid)
        if n["estado"] not in ("Solicitado", "Analizado"):
            raise ValueError(f"La partida ya está en «{n['estado']}»: el análisis no se puede cambiar.")
        tot = c.execute("SELECT total FROM fp_items WHERE id=?", (n["item_id"],)).fetchone()["total"]
        if imp > round(tot, 2) + 0.005:
            raise ValueError("El débito no puede superar el total a cobrar de la partida.")
        c.execute("UPDATE fp_nc SET estado='Analizado', motivo_debito=?, importe=?, gravado=?, iva=?, exento=?, corresponde=?, motivo_no=?, analizado=? WHERE id=?",
                  (motivo, imp, grav, iva, exe, corresponde, motivo_no if corresponde == "no" else "", ahora_txt(), nid))
        _evento(c, nid, usuario, "Analizado", f"{'Corresponde' if corresponde == 'si' else 'No corresponde'} · débito de {factprof._pesos(imp)} (gravado {factprof._pesos(grav)}, IVA {factprof._pesos(iva)}, exento {factprof._pesos(exe)}) · {motivo}"
                + (f" · {motivo_no}" if corresponde == "no" else ""))
    return {"estado": "Analizado"}


def _guardar_archivo(c, n, clase, nombre, contenido, origen, usuario):
    if clase not in CLASES:
        raise ValueError("Tipo de adjunto inválido.")
    if n["estado"] == "Finalizada":
        raise ValueError("La gestión está finalizada: no admite más archivos.")
    if c.execute("SELECT COUNT(*) FROM fp_nc_archivos WHERE nc_id=?", (n["id"],)).fetchone()[0] >= 12:
        raise ValueError("Esa partida ya tiene el máximo de archivos (12).")
    if clase == "nc" and (n["corresponde"] != "si" or n["estado"] not in ("Analizado", "NC solicitada", "NC recibida")):
        raise ValueError("La nota de crédito se adjunta cuando el débito corresponde (después del análisis o de un reclamo rechazado).")
    ext, limpio = factprof._validar(nombre, contenido)
    archivo = f"{uuid.uuid4().hex}.{ext}"
    ruta = os.path.join(DIR, archivo)
    with open(ruta, "wb") as fh:
        fh.write(contenido)
    os.chmod(ruta, 0o600)
    d = comprobante_pdf.leer(contenido, ext) if clase == "nc" else {"tipo": "", "pto_venta": "", "nro_comp": "", "concepto": "", "estado": ""}
    c.execute("INSERT INTO fp_nc_archivos(nc_id, clase, archivo, nombre, bytes, fecha, origen, tipo, pto_venta, nro_comp, concepto, lectura) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              (n["id"], clase, archivo, limpio, len(contenido), ahora_txt(), origen, d["tipo"], d["pto_venta"], d["nro_comp"], d["concepto"], d["estado"]))
    if clase == "nc":
        if n["estado"] != "NC recibida":
            c.execute("UPDATE fp_nc SET estado='NC recibida', nc_recibida=? WHERE id=?", (ahora_txt(), n["id"]))
    _evento(c, n["id"], usuario, "NC recibida" if clase == "nc" and n["estado"] != "NC recibida" else "Archivo agregado",
            f"{CLASES[clase]} · «{limpio}» · {'enviada por el profesional desde el mail' if origen == 'mail' else 'cargada por el analista'}")
    return limpio


def adjuntar(nid, clase, nombre, contenido, usuario):
    with db.tx() as c:
        n = _nc(c, nid)
        return {"archivo": _guardar_archivo(c, n, clase, nombre, contenido, "analista", usuario), "clase": clase}


def ruta_archivo(aid):
    a = db.q1("SELECT archivo, nombre FROM fp_nc_archivos WHERE id=?", (aid,))
    if not a:
        raise LookupError("Archivo inexistente.")
    ruta = os.path.join(DIR, os.path.basename(a["archivo"]))
    if not os.path.isfile(ruta):
        raise LookupError("El archivo ya no está disponible.")
    return ruta, a["nombre"]


# ───────────────────────── reclamo a la obra social ─────────────────────────

def _reclamo_estado(nid, estado):
    with db.tx() as c:
        c.execute("UPDATE fp_nc SET reclamo_mail=? WHERE id=?", (estado, nid))
        if estado != "enviado":
            _evento(c, nid, "sistema", "Mail no enviado", "El envío de mails no está configurado" if estado == "sin configurar" else "Falló el envío del reclamo")


def reclamar(nid, destinos, usuario):
    """El débito no corresponde: manda el reclamo a MEDIFE con la documentación adjunta. Sirve también para reenviarlo."""
    if not atencion.mail_configurado("FP"):
        raise ValueError("El envío de mails no está configurado: no se puede reclamar.")
    destinos = [m for m in dict.fromkeys(x.strip() for x in re.split(r"[,;\s]+", str(destinos or "")) if x.strip())]
    if not destinos or len(destinos) > 6 or any(not atencion.mail_valido(m) for m in destinos):
        raise ValueError("Indicá entre uno y seis mails válidos de MEDIFE para el reclamo.")
    with db.tx() as c:
        n = _nc(c, nid)
        if n["corresponde"] != "no" or n["estado"] not in ("Analizado", "Reclamado"):
            raise ValueError("Se reclama cuando la partida está analizada y el débito no corresponde.")
        arch = c.execute("SELECT clase, archivo, nombre FROM fp_nc_archivos WHERE nc_id=? AND clase IN ('debito','documentacion') ORDER BY id", (nid,)).fetchall()
        i = c.execute("SELECT i.profesional, i.matricula, i.total, f.numero, f.periodo_desde, f.periodo_hasta FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE i.id=?",
                      (n["item_id"],)).fetchone()
        adjuntos, peso = [], 0
        for a in arch:
            with open(os.path.join(DIR, os.path.basename(a["archivo"])), "rb") as fh:
                b = fh.read()
            peso += len(b)
            adjuntos.append((a["nombre"], b))
        if peso > ADJ_MAX:
            raise ValueError("Los adjuntos superan los 15 MB que admite el mail.")
        otra = n["estado"] == "Reclamado"
        c.execute("UPDATE fp_nc SET estado='Reclamado', reclamado=?, reclamo_destino=?, reclamo_mail='enviando' WHERE id=?", (ahora_txt(), ", ".join(destinos), nid))
        c.execute("INSERT INTO fp_config(clave, valor) VALUES ('nc.reclamo_mails', ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", (", ".join(destinos),))
        _evento(c, nid, usuario, "Reclamo reenviado" if otra else "Reclamado", f"Mail a {', '.join(destinos)} " + (f"con {len(adjuntos)} adjunto(s)" if adjuntos else "sin adjuntos"))
        n, i = dict(n), dict(i)
    parrafos = ["Estimados:",
                f"Reclamamos el débito de {factprof._pesos(n['importe'])} aplicado a {i['profesional']} (matrícula {i['matricula']}) en la factura {i['numero']} "
                f"del Colegio Médico del Sur del Chubut, período {factprof._dma(i['periodo_desde'])} al {factprof._dma(i['periodo_hasta'])}.",
                f"Motivo informado del débito: {n['motivo_debito']}", f"Motivo por el que no corresponde: {n['motivo_no']}",
                ("Adjuntamos la documentación de respaldo y solicitamos la revisión del débito." if adjuntos else "Solicitamos la revisión del débito.")]
    atencion.enviar_mail(destinos, f"Reclamo de débito · MEDIFE · Factura CMSC {i['numero']} · {i['profesional']}",
                         "\n\n".join(parrafos + ["Facturación · Colegio Médico del Sur del Chubut"]), f"NC {i['numero']} · {i['matricula']}",
                         al_terminar=lambda estado: _reclamo_estado(nid, estado), html_cuerpo=factprof._html(parrafos), adjuntos=adjuntos, cuenta="FP")
    return {"estado": "Reclamado", "destinos": destinos}


def resolver_reclamo(nid, resultado, usuario):
    """Respuesta de MEDIFE al reclamo. Aceptado: el débito se levanta y la gestión termina. Rechazado: el débito queda firme y hay que pedir la NC."""
    if resultado not in ("aceptado", "rechazado"):
        raise ValueError("Resultado inválido.")
    with db.tx() as c:
        n = _nc(c, nid)
        if n["estado"] != "Reclamado":
            raise ValueError("La partida no está reclamada.")
        if resultado == "aceptado":
            c.execute("UPDATE fp_nc SET estado='Finalizada', reclamo_resultado='aceptado', finalizada=? WHERE id=?", (ahora_txt(), nid))
            _evento(c, nid, usuario, "Finalizada", "MEDIFE aceptó el reclamo: el débito no corresponde, no hace falta nota de crédito")
        else:
            c.execute("UPDATE fp_nc SET estado='Analizado', corresponde='si', reclamo_resultado='rechazado' WHERE id=?", (nid,))
            _evento(c, nid, usuario, "Reclamo rechazado", "MEDIFE mantuvo el débito: corresponde solicitar la nota de crédito")
    return {"estado": "Finalizada" if resultado == "aceptado" else "Analizado"}


# ───────────────────────── solicitud de la NC al profesional ─────────────────────────

def _nc_mail_estado(nid, estado):
    with db.tx() as c:
        c.execute("UPDATE fp_nc SET nc_mail_estado=? WHERE id=?", (estado, nid))
        if estado != "enviado":
            _evento(c, nid, "sistema", "Mail no enviado", "El envío de mails no está configurado" if estado == "sin configurar" else "Falló el envío de la solicitud")


def solicitar_nc(nid, tipo, usuario, url_base):
    """Pide la nota de crédito al profesional con el mismo mensaje de la solicitud de factura. Sirve también para re-solicitar."""
    if not atencion.mail_configurado("FP"):
        raise ValueError("El envío de mails no está configurado: no se puede solicitar la nota de crédito.")
    sec = factprof.config()["secciones"]["MEDIFE"]
    if not (sec["cuit"] and sec["cond_fiscal"] and sec["razon_social"]):
        raise ValueError("Faltan los datos fiscales de MEDIFE (CUIT, condición fiscal y razón social): cargalos en Configuración.")
    with db.tx() as c:
        n = _nc(c, nid)
        if n["corresponde"] != "si" or n["estado"] not in ("Analizado", "NC solicitada"):
            raise ValueError("La nota de crédito se solicita cuando la partida está analizada y el débito corresponde.")
        i = c.execute("SELECT i.id, i.profesional, i.matricula, i.total, i.tipo_comp, f.numero, f.periodo_desde, f.periodo_hasta FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE i.id=?",
                      (n["item_id"],)).fetchone()
        if tipo not in (NCE, NCF):
            tipo = NCF if i["tipo_comp"] == factprof.FCE else NCE
        p = c.execute("SELECT mail FROM as_profesionales WHERE UPPER(cuenta)=?", ((i["matricula"] or "").upper(),)).fetchone()
        mail = (p["mail"] or "").strip() if p else ""
        if not atencion.mail_valido(mail):
            raise ValueError(f"{i['profesional']} no tiene un mail válido en el Padrón: no se le puede solicitar la nota de crédito.")
        fc = c.execute("SELECT tipo, letra, pto_venta, nro_comp FROM fp_archivos WHERE item_id=? AND COALESCE(nro_comp,'')<>'' ORDER BY id DESC LIMIT 1", (i["id"],)).fetchone()
        if not fc and c.execute("SELECT 1 FROM fp_archivos WHERE item_id=?", (i["id"],)).fetchone():
            raise ValueError("La factura del profesional no tiene cargados el punto de venta y el número: completalos en la composición (Ver → Corregir datos) para referenciarla en la nota de crédito.")
        token = secrets.token_urlsafe(16)
        vence = (datetime.now() + timedelta(days=factprof.ENLACE_DIAS)).strftime("%Y-%m-%d %H:%M:%S")
        otra = n["estado"] == "NC solicitada"
        c.execute("UPDATE fp_nc SET estado='NC solicitada', nc_tipo=?, nc_mail=?, token_hash=?, token_vence=?, nc_solicitada=?, nc_solicitudes=nc_solicitudes+1, nc_mail_estado='enviando' WHERE id=?",
                  (tipo, mail, hashlib.sha256(token.encode()).hexdigest(), vence, ahora_txt(), nid))
        _evento(c, nid, usuario, "NC re-solicitada" if otra else "NC solicitada", f"{tipo} · mail a {mail}")
        n, i, fc = dict(n), dict(i), dict(fc) if fc else None
    asociado = " ".join(x for x in (fc["tipo"] or "Factura", fc["letra"] or "", f"N.º {fc['pto_venta']}-{fc['nro_comp']}") if x) if fc else "la factura emitida oportunamente por esta liquidación"
    parrafos = [f"Estimado/a Dr./Dra. {i['profesional']}:",
                "Solicitamos tenga a bien emitir el siguiente comprobante electrónico desde ARCA:",
                ("t", "Tipo de comprobante", tipo),
                ("b", "Datos del destinatario", f"CUIT: {sec['cuit']}\nCondición fiscal: {sec['cond_fiscal']}\nRazón social: {sec['razon_social']}"),
                ("tabla", "Datos del importe", factprof._tabla_importes({"gravado": n["gravado"], "iva": n["iva"], "exento": n["exento"], "total": n["importe"]}, "Total de la nota de crédito")),
                ("t", "Comprobante asociado (factura que emitió y que esta nota de crédito debe referenciar)", asociado),
                ("t", "Concepto", f"Débito {sec['nombre']}_Factura CMSC {i['numero']} Período desde {factprof._dma(i['periodo_desde'])} hasta {factprof._dma(i['periodo_hasta'])}. Motivo: {n['motivo_debito']}")]
    if tipo == NCF:
        parrafos.append("Al ser una nota de crédito electrónica MiPyMEs, debe asociarla a la factura de crédito electrónica original.")
    parrafos.append(f"A partir de esta solicitud cuenta con {factprof.PLAZO_HABILES} (dos) días hábiles como máximo para el envío. "
                    "Con el botón «Responder y adjuntar nota de crédito» nos la hace llegar sin necesidad de responder este mail.")
    enlace = f"{url_base.rstrip('/')}/factura/{token}"
    atencion.enviar_mail([mail], f"Solicitud de nota de crédito · MEDIFE · Factura CMSC {i['numero']}",
                         "\n\n".join([factprof._plano(x) for x in parrafos] + ["Responder y adjuntar nota de crédito: " + enlace, "Facturación · Colegio Médico del Sur del Chubut"]),
                         f"NC {i['numero']} · {i['matricula']}", al_terminar=lambda estado: _nc_mail_estado(nid, estado),
                         html_cuerpo=factprof._html(parrafos, ("Responder y adjuntar nota de crédito", enlace)), cuenta="FP")
    return {"estado": "NC solicitada", "mail": mail, "tipo": tipo}


def _por_token(c, token):
    if not re.match(r"^[A-Za-z0-9_-]{16,40}$", str(token or "")):
        return None
    return c.execute("SELECT * FROM fp_nc WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()


def respuesta_info(token):
    """Lo que ve el profesional al abrir el enlace del mail de solicitud de NC. Solo su propia partida."""
    with db.tx() as c:
        n = _por_token(c, token)
        if not n:
            return None
        i = c.execute("SELECT i.profesional, f.numero, f.periodo_desde, f.periodo_hasta FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE i.id=?", (n["item_id"],)).fetchone()
        rec = c.execute("SELECT COUNT(*) FROM fp_nc_archivos WHERE nc_id=? AND clase='nc'", (n["id"],)).fetchone()[0]
    return {"nc": True, "profesional": i["profesional"], "os": "MEDIFE", "factura": i["numero"], "tipo": n["nc_tipo"], "total": n["importe"],
            "desglose": {"gravado": n["gravado"] or 0, "iva": n["iva"] or 0, "exento": n["exento"] or 0},
            "periodo": f"{factprof._dma(i['periodo_desde'])} al {factprof._dma(i['periodo_hasta'])}", "recibidos": rec,
            "cerrada": n["estado"] == "Finalizada", "vencido": (n["token_vence"] or "") < ahora_txt()}


def respuesta_registrar(token, nombre, contenido):
    with db.tx() as c:
        n = _por_token(c, token)
        if not n:
            raise LookupError("El enlace no es válido.")
        if n["estado"] == "Finalizada":
            raise ValueError("Esta nota de crédito ya fue presentada: no admite más comprobantes.")
        if (n["token_vence"] or "") < ahora_txt():
            raise ValueError("El enlace venció. Comunicate con Facturación del Colegio.")
        if not nombre:
            raise ValueError("Adjuntá la nota de crédito: es obligatoria.")
        i = c.execute("SELECT i.profesional, i.matricula, f.numero FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE i.id=?", (n["item_id"],)).fetchone()
        limpio = _guardar_archivo(c, n, "nc", nombre, contenido, "mail", i["profesional"])
    return {"numero": i["numero"], "matricula": i["matricula"], "profesional": i["profesional"], "archivo": limpio}


def enviada(nid, usuario):
    """La NC ya se subió al portal de MEDIFE: se tilda «Enviada» y la gestión queda finalizada."""
    with db.tx() as c:
        n = _nc(c, nid)
        if n["estado"] != "NC recibida":
            raise ValueError("Para marcarla como enviada tiene que estar adjunta la nota de crédito.")
        c.execute("UPDATE fp_nc SET estado='Finalizada', finalizada=?, token_hash=NULL WHERE id=?", (ahora_txt(), nid))
        _evento(c, nid, usuario, "Finalizada", "Nota de crédito subida al portal de MEDIFE y marcada como enviada")
    return {"estado": "Finalizada"}
