"""Facturación a profesionales: seguimiento de los comprobantes individuales que algunas obras sociales exigen para pagar.

De cada factura global del Colegio se guarda la composición por profesional. A cada profesional se le solicita su factura
por mail; la responde con el comprobante adjunto (o lo sube el analista) y recién ahí se presenta a la obra social.
Estados de cada fila: Pendiente → Solicitada → Confeccionada → Completada. Cada paso queda en la trazabilidad."""
import html
import hashlib
import io
import json
import os
import re
import secrets
import uuid
import zipfile
from datetime import datetime, timedelta

from . import atencion, db
from .seguridad import ahora_txt

DIR = os.path.join(db.DATA_DIR, "factprof")
DIR_DIAG = os.path.join(DIR, "diagnostico")
ESTADOS = ("Pendiente", "Solicitada", "Confeccionada", "Completada")
AVANCE = {"Pendiente": 0, "Solicitada": 33, "Confeccionada": 66, "Completada": 100}
FCE, FVE = "Factura de crédito electrónica (FCE)", "Factura electrónica"
TOPE_FCE_INICIAL = "5549862"
ENLACE_DIAS, PLAZO_HABILES = 30, 2
# Cronograma de vencimientos de la FCE (plazo de pago de 45 días): presentación hasta el día 10 de cada mes → vencimiento a colocar en la factura.
CRONOGRAMA_FCE = {'2026-10': '2026-11-25', '2026-11': '2026-12-25', '2026-12': '2027-01-25', '2027-01': '2027-02-25', '2027-02': '2027-03-25', '2027-03': '2027-04-26', '2027-04': '2027-05-24', '2027-05': '2027-06-25', '2027-06': '2027-07-26', '2027-07': '2027-08-25', '2027-08': '2027-09-25', '2027-09': '2027-10-25', '2027-10': '2027-11-25', '2027-11': '2027-12-25', '2027-12': '2028-01-25', '2028-01': '2028-02-25', '2028-02': '2028-03-25'}


def vto_fce(hoy=None):
    """Vencimiento que corresponde a una FCE pedida hoy: hasta el día 10 va el del mes; desde el 11, el del mes siguiente. "" si el cronograma no llega."""
    h = hoy or datetime.now()
    a, m = (h.year, h.month) if h.day <= 10 else (h.year + h.month // 12, h.month % 12 + 1)
    return CRONOGRAMA_FCE.get(f"{a}-{m:02d}", "")
ENLACE_PRES_DIAS = 60        # vigencia del enlace con los comprobantes que recibe la obra social
MAX_COMP = 5 * 1024 * 1024
ZIP_MAX = 15 * 1024 * 1024
FIRMAS = {"pdf": (b"%PDF-",), "png": (b"\x89PNG\r\n\x1a\n",), "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",)}

# presentacion: "portal" = se sube al portal de la obra social y se completa con el número de lote; "mail" = se envía un ZIP por mail.
SECCIONES = {
    "MEDIFE": {"nombre": "MEDIFE", "codigo": "10077", "presentacion": "portal", "portal": "https://nexo10x.medife.com.ar/login", "fce": True, "claves": ("MEDIFE",), "exige": ("I.V.A",)},
    "SWISS": {"nombre": "SWISS MEDICAL", "codigo": "11062", "presentacion": "mail", "portal": "", "fce": True, "claves": ("SWISS",)},
    "OSDE": {"nombre": "OSDE", "codigo": "23032", "presentacion": "mail", "portal": "", "fce": True, "claves": ("OSDE", "O.S.D.E")},
    "SEROS": {"nombre": "SEROS", "codigo": "", "presentacion": "mail", "portal": "https://extranet.issys.gov.ar/ingreso/#/", "fce": False, "claves": ("SEROS", "S.E.R.O.S")},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS fp_config (clave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS fp_facturas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, seccion TEXT NOT NULL, numero TEXT NOT NULL, os_nombre TEXT, resp_fiscal TEXT,
    presentacion TEXT, emision TEXT, vencimiento TEXT, iva TEXT, total_facturado REAL, total_cobrar REAL NOT NULL,
    periodo_desde TEXT NOT NULL, periodo_hasta TEXT NOT NULL, id_evweb TEXT, origen TEXT, creado TEXT NOT NULL, creado_por TEXT,
    UNIQUE(seccion, numero)
);
CREATE TABLE IF NOT EXISTS fp_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT, factura_id INTEGER NOT NULL, profesional TEXT NOT NULL, matricula TEXT, resp_fiscal TEXT,
    exento REAL, gravado REAL, iva REAL, debitado REAL, total REAL NOT NULL, estado TEXT NOT NULL DEFAULT 'Pendiente',
    tipo_comp TEXT, mail TEXT, token_hash TEXT, token_vence TEXT, solicitada TEXT, solicitudes INTEGER NOT NULL DEFAULT 0, mail_estado TEXT,
    confeccionada TEXT, origen_comp TEXT, completada TEXT, presentacion_id INTEGER, lote TEXT
);
CREATE INDEX IF NOT EXISTS ix_fpit ON fp_items(factura_id);
CREATE INDEX IF NOT EXISTS ix_fptk ON fp_items(token_hash);
CREATE TABLE IF NOT EXISTS fp_archivos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL, archivo TEXT NOT NULL, nombre TEXT, bytes INTEGER, fecha TEXT, origen TEXT
);
CREATE TABLE IF NOT EXISTS fp_presentaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT, codigo TEXT UNIQUE NOT NULL, seccion TEXT NOT NULL, fecha TEXT NOT NULL, usuario TEXT,
    destino TEXT, cantidad INTEGER, total REAL, lote TEXT, mail_estado TEXT
);
CREATE TABLE IF NOT EXISTS fp_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL, fecha TEXT NOT NULL, usuario TEXT, tipo TEXT, detalle TEXT
);
CREATE INDEX IF NOT EXISTS ix_fpev ON fp_eventos(item_id)
"""


def preparar():
    os.makedirs(DIR_DIAG, mode=0o700, exist_ok=True)
    with db.tx() as c:
        for s in SCHEMA.split(";"):
            if s.strip():
                c.execute(s)
        c.execute("INSERT OR IGNORE INTO fp_config(clave, valor) VALUES ('tope_fce', ?)", (TOPE_FCE_INICIAL,))
        tiene = {r[1] for r in c.execute("PRAGMA table_info(fp_archivos)")}
        if "detalle" not in {r[1] for r in c.execute("PRAGMA table_info(fp_items)")}:      # SEROS: la fila tal como está en la extranet
            c.execute("ALTER TABLE fp_items ADD COLUMN detalle TEXT")
        tp = {r[1] for r in c.execute("PRAGMA table_info(fp_presentaciones)")}
        for col in ("token_hash", "token_vence"):            # enlace de descarga para la obra social
            if col not in tp:
                c.execute(f"ALTER TABLE fp_presentaciones ADD COLUMN {col} TEXT")
        if "vto_fce" not in {r[1] for r in c.execute("PRAGMA table_info(fp_items)")}:     # vencimiento de la FCE informado en la solicitud
            c.execute("ALTER TABLE fp_items ADD COLUMN vto_fce TEXT")
        for col in ("tipo", "pto_venta", "nro_comp", "concepto", "lectura", "letra", "vto"):       # datos del comprobante
            if col not in tiene:
                c.execute(f"ALTER TABLE fp_archivos ADD COLUMN {col} TEXT")


# ───────────────────────── utilidades ─────────────────────────

def _sec(s):
    s = str(s or "").upper()
    if s not in SECCIONES:
        raise ValueError("Sección inválida.")
    return s


def _txt(v, n=200):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def importe(v):
    """Acepta 1234567,89 · 1.234.567,89 · 1234567.89 · $ 1.234,5. Vacío = 0."""
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    t = re.sub(r"[^\d,.\-]", "", str(v or ""))
    if not t or t in "-.,":
        return 0.0
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.match(r"^-?\d{1,3}(\.\d{3})+$", t):      # 1.234.567 = miles
        t = t.replace(".", "")
    try:
        return round(float(t), 2)
    except ValueError:
        raise ValueError(f"Importe inválido: «{v}».") from None


def _fecha(v, rotulo, obligatoria=True):
    """dd/mm/aaaa o aaaa-mm-dd → aaaa-mm-dd."""
    t = str(v or "").strip()
    if not t and not obligatoria:
        return ""
    for f in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(t, f).strftime("%Y-%m-%d")
        except ValueError:
            pass
    raise ValueError(f"Cargá {rotulo} (dd/mm/aaaa).")


def _dma(f):
    return f"{f[8:10]}/{f[5:7]}/{f[:4]}" if f else ""


def _pesos(n):
    return "$ " + f"{float(n or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _evento(c, item_id, usuario, tipo, detalle=""):
    c.execute("INSERT INTO fp_eventos(item_id, fecha, usuario, tipo, detalle) VALUES (?,?,?,?,?)", (item_id, ahora_txt(), usuario, tipo, _txt(detalle, 500)))


def _mes_de(fecha):
    d = datetime.strptime(fecha, "%Y-%m-%d").date().replace(day=1)
    fin = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return d.isoformat(), fin.isoformat()


# ───────────────────────── configuración ─────────────────────────

CAMPOS_SEC = ("cuit", "cond_fiscal", "razon_social", "mails")


AUTOMATICAS = ("MEDIFE", "SWISS", "OSDE")


def _valores():
    return {r["clave"]: r["valor"] for r in db.q("SELECT clave, valor FROM fp_config")}


def _poner(**pares):
    with db.tx() as c:
        for k, val in pares.items():
            c.execute("INSERT INTO fp_config(clave, valor) VALUES (?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", (k.replace("__", "."), val))


SISTEMAS = {"evweb": "EVWEB", "seros": "la extranet de SEROS"}


def guardar_evweb(usuario, clave, sistema="evweb"):
    """Usuario para la actualización diaria (EVWEB o extranet de SEROS). La contraseña se guarda cifrada y no se devuelve nunca."""
    from . import financiadores
    usuario = _txt(usuario, 80)
    if not usuario or not clave:
        raise ValueError(f"Ingresá usuario y contraseña de {SISTEMAS[sistema]}.")
    if len(str(clave)) > 200:
        raise ValueError("La contraseña es demasiado larga.")
    _poner(**{f"{sistema}__usuario": usuario, f"{sistema}__clave": financiadores.cifrar(str(clave)), f"{sistema}__pausa": ""})
    return {"usuario": usuario}


def borrar_evweb(sistema="evweb"):
    _poner(**{f"{sistema}__usuario": "", f"{sistema}__clave": "", f"{sistema}__pausa": ""})
    return {"ok": True}


def credenciales_evweb(sistema="evweb"):
    """(usuario, contraseña) guardados, o None. Solo para uso interno del relevamiento."""
    from . import financiadores
    v = _valores()
    clave = financiadores.descifrar(v.get(f"{sistema}.clave", ""))
    return (v[f"{sistema}.usuario"], clave) if v.get(f"{sistema}.usuario") and clave else None


def pausar_auto(motivo, sistema="evweb"):
    _poner(**{f"{sistema}__pausa": _txt(motivo, 200)})


def registrar_auto(seccion, texto, automatica, avisos=(), diagnostico=""):
    _poner(**{f"auto__{seccion}__fecha": ahora_txt(), f"auto__{seccion}__texto": _txt(texto, 300), f"auto__{seccion}__modo": "automática" if automatica else "manual",
              f"auto__{seccion}__avisos": "\n".join(str(a)[:1800] for a in list(avisos)[:14]), f"auto__{seccion}__diag": str(diagnostico or "")[:80]})


def diagnosticos():
    """Últimas pantallas guardadas por los relevamientos, de la más nueva a la más vieja."""
    try:
        nombres = [n for n in os.listdir(DIR_DIAG) if re.fullmatch(r"[a-z-]+-\d{8}-\d{6}\.html", n)]
    except OSError:
        return []
    nombres.sort(key=lambda n: n[-20:], reverse=True)
    return [{"nombre": n, "fecha": f"{n[-20:-16]}-{n[-16:-14]}-{n[-14:-12]} {n[-11:-9]}:{n[-9:-7]}", "kb": round(os.path.getsize(os.path.join(DIR_DIAG, n)) / 1024)} for n in nombres[:15]]


def auto_hecha_hoy(sistema="evweb"):
    return _valores().get("auto.dia" if sistema == "evweb" else f"auto.dia.{sistema}") == ahora_txt()[:10]


def marcar_auto_hoy(sistema="evweb"):
    _poner(**{"auto__dia" if sistema == "evweb" else f"auto__dia__{sistema}": ahora_txt()[:10]})


def config():
    v = _valores()
    return {"evweb": {"usuario": v.get("evweb.usuario", ""), "pausa": v.get("evweb.pausa", "")},
            "seros": {"usuario": v.get("seros.usuario", ""), "pausa": v.get("seros.pausa", "")},
            "descartadas": {k: sorted(descartadas(k)) for k in SECCIONES},
            "auto": {k: {"fecha": v.get(f"auto.{k}.fecha", ""), "texto": v.get(f"auto.{k}.texto", ""), "modo": v.get(f"auto.{k}.modo", ""),
                         "avisos": [a for a in v.get(f"auto.{k}.avisos", "").split("\n") if a], "diag": v.get(f"auto.{k}.diag", "")} for k in AUTOMATICAS + ("SEROS",)},
            "tope_fce": float(v.get("tope_fce") or TOPE_FCE_INICIAL), "mail_configurado": atencion.mail_configurado("FP"), "mail_desde": atencion.cuenta_mail("FP")["desde"], "mail_propio": atencion.cuenta_mail("FP")["propia"],
            "secciones": {k: {"nombre": s["nombre"], "codigo": s["codigo"], "presentacion": s["presentacion"], "portal": s["portal"], "fce": s["fce"],
                              **{campo: v.get(f"{k}.{campo}", "") for campo in CAMPOS_SEC}} for k, s in SECCIONES.items()}}


def guardar_config(d):
    cambios = {}
    if "tope_fce" in d:
        t = importe(d["tope_fce"])
        if t <= 0:
            raise ValueError("El monto a partir del cual corresponde FCE debe ser mayor que cero.")
        cambios["tope_fce"] = f"{t:.2f}"
    if d.get("seccion"):
        s = _sec(d["seccion"])
        cuit = re.sub(r"\D", "", str(d.get("cuit") or ""))
        if cuit and len(cuit) != 11:
            raise ValueError("El CUIT debe tener 11 dígitos.")
        mails = [m.strip() for m in re.split(r"[,;\s]+", str(d.get("mails") or "")) if m.strip()]
        for m in mails:
            if not atencion.mail_valido(m):
                raise ValueError(f"«{m}» no es un mail válido.")
        if len(mails) > 12:
            raise ValueError("Se pueden cargar hasta 12 mails de destino.")
        cambios.update({f"{s}.cuit": cuit, f"{s}.cond_fiscal": _txt(d.get("cond_fiscal"), 80), f"{s}.razon_social": _txt(d.get("razon_social"), 160),
                        f"{s}.mails": ", ".join(mails)})
    with db.tx() as c:
        for k, val in cambios.items():
            c.execute("INSERT INTO fp_config(clave, valor) VALUES (?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", (k, val))
    return cambios


# ───────────────────────── facturas y composición ─────────────────────────

COLS_COMP = ("profesional", "matricula", "resp_fiscal", "exento", "gravado", "iva", "debitado", "total")


def leer_composicion(texto):
    """Texto copiado de la pantalla «Detalles de importes facturado por profesional» (columnas separadas por tabulador o por ;).
    Devuelve [{profesional, matricula, resp_fiscal, exento, gravado, iva, debitado, total}]."""
    filas = []
    for n, linea in enumerate(str(texto or "").replace("\r", "").split("\n"), 1):
        if not linea.strip():
            continue
        cel = [x.strip() for x in (linea.split("\t") if "\t" in linea else linea.split(";"))]
        if cel[0].lower().startswith("profesional"):
            continue
        if len(cel) < 8:
            raise ValueError(f"Fila {n}: se esperan 8 columnas (Profesional, Matrícula, Responsabilidad fiscal, Exento, Gravado, IVA, Debitado, Total a cobrar) y hay {len(cel)}.")
        if not cel[0]:
            raise ValueError(f"Fila {n}: falta el nombre del profesional.")
        filas.append({"profesional": _txt(cel[0], 160), "matricula": _txt(cel[1], 20).upper(), "resp_fiscal": _txt(cel[2], 80),
                      **{k: importe(cel[i]) for k, i in (("exento", 3), ("gravado", 4), ("iva", 5), ("debitado", 6), ("total", 7))}})
    return filas


def guardar_factura(seccion, d, filas, usuario, origen="manual"):
    """Alta de una factura global con su composición. Si ya existe (misma sección y número) no se duplica: devuelve duplicada=True."""
    s = _sec(seccion)
    numero = _txt(d.get("numero"), 40)
    if not numero:
        raise ValueError("Cargá el número de la factura global.")
    if s != "SEROS" and not re.match(r"^\d{4,5}-\d{8}$", numero):
        raise ValueError("El número de factura debe tener el formato 0000-00000000.")
    if not filas:
        raise ValueError("La composición no tiene filas.")
    if len(filas) > 3000:
        raise ValueError("La composición tiene demasiadas filas.")
    total_cobrar = importe(d.get("total_cobrar"))
    suma = round(sum(f["total"] for f in filas), 2)
    if not total_cobrar:
        total_cobrar = suma
    presentacion = _fecha(d.get("presentacion"), "la fecha de presentación", False)
    emision = _fecha(d.get("emision"), "la fecha de emisión", False)
    base = presentacion or emision or datetime.now().strftime("%Y-%m-%d")
    desde, hasta = _fecha(d.get("periodo_desde"), "", False), _fecha(d.get("periodo_hasta"), "", False)
    if not desde or not hasta:
        desde, hasta = _mes_de(base)
    if desde > hasta:
        raise ValueError("El período de la factura está al revés.")
    with db.tx() as c:
        if c.execute("SELECT 1 FROM fp_facturas WHERE seccion=? AND numero=?", (s, numero)).fetchone():
            return {"numero": numero, "duplicada": True}
        cur = c.execute("INSERT INTO fp_facturas(seccion, numero, os_nombre, resp_fiscal, presentacion, emision, vencimiento, iva, total_facturado, total_cobrar,"
                        " periodo_desde, periodo_hasta, id_evweb, origen, creado, creado_por) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (s, numero, _txt(d.get("os_nombre"), 160) or SECCIONES[s]["nombre"], _txt(d.get("resp_fiscal"), 80), presentacion, emision,
                         _fecha(d.get("vencimiento"), "la fecha de vencimiento", False), _txt(d.get("iva"), 10), importe(d.get("total_facturado")) or total_cobrar,
                         total_cobrar, desde, hasta, _txt(d.get("id_evweb"), 20), origen, ahora_txt(), usuario))
        fid = cur.lastrowid
        for f in filas:
            i = c.execute("INSERT INTO fp_items(factura_id, profesional, matricula, resp_fiscal, exento, gravado, iva, debitado, total) VALUES (?,?,?,?,?,?,?,?,?)",
                          (fid, f["profesional"], f["matricula"], f["resp_fiscal"], f["exento"], f["gravado"], f["iva"], f["debitado"], f["total"])).lastrowid
            _evento(c, i, usuario, "Relevada", f"Factura {numero} · {'relevamiento automático' if origen == 'bot' else 'carga manual'}")
    return {"id": fid, "numero": numero, "duplicada": False, "filas": len(filas), "suma": suma, "total_cobrar": total_cobrar,
            "cuadra": abs(suma - total_cobrar) < 0.05}


def agregar_seros(filas, usuario):
    """Suma al relevamiento de cada mes («SEROS mm/aaaa») los pagos sin comprobante que todavía no estén. Cada pago es una fila,
    identificada por su pedido y el CUIT. Devuelve {"nuevas": ["SEROS 10/2026 (+3)", …], "agregadas": n, "sin_padron": n}."""
    padron = {_re_d(p["cuit"]): p["cuenta"] for p in db.q("SELECT cuenta, cuit FROM as_profesionales") if _re_d(p["cuit"])}
    fuera = descartadas("SEROS")
    por_mes, sin_padron, detalles = {}, set(), {}
    for f in filas:
        total = importe(f.get("bruto"))
        m = re.fullmatch(r"(\d{2})/(\d{4})", str(f.get("concepto") or ""))
        if total <= 0 or not m:
            continue
        cuit = _re_d(f.get("cuit"))
        if cuit not in padron:
            sin_padron.add(cuit)
        clave = _txt(f"Pedido {f.get('pedido') or f.get('orden') or 's/n'} · CUIT {cuit}", 80)
        por_mes.setdefault((m.group(2), m.group(1)), {})[clave] = {
            "profesional": _txt(f.get("nombre"), 160), "matricula": (padron.get(cuit) or _txt(f.get("codigo"), 20)).upper(), "resp_fiscal": clave,
            "exento": total, "gravado": 0.0, "iva": 0.0, "debitado": 0.0, "total": total}
        if isinstance(f.get("detalle"), dict):
            detalles[((m.group(2), m.group(1)), clave)] = json.dumps({k: _txt(v, 200) for k, v in list(f["detalle"].items())[:24]}, ensure_ascii=False)
    nuevas, agregadas = [], 0
    for (anio, mes), items in sorted(por_mes.items()):
        numero = f"SEROS {mes}/{anio}"
        if numero in fuera:
            continue
        ya = db.q1("SELECT id FROM fp_facturas WHERE seccion='SEROS' AND numero=?", (numero,))
        if not ya:
            desde, hasta = _mes_de(f"{anio}-{mes}-01")
            guardar_factura("SEROS", {"numero": numero, "periodo_desde": desde, "periodo_hasta": hasta}, list(items.values()), usuario, "bot")
            nuevas.append(f"{numero} (+{len(items)})")
            agregadas += len(items)
            continue
        with db.tx() as c:
            tengo = {r["resp_fiscal"] for r in c.execute("SELECT resp_fiscal FROM fp_items WHERE factura_id=?", (ya["id"],)).fetchall()}
            faltan = [i for k, i in items.items() if k not in tengo]
            for f in faltan:
                i = c.execute("INSERT INTO fp_items(factura_id, profesional, matricula, resp_fiscal, exento, gravado, iva, debitado, total) VALUES (?,?,?,?,?,?,?,?,?)",
                              (ya["id"], f["profesional"], f["matricula"], f["resp_fiscal"], f["exento"], 0, 0, 0, f["total"])).lastrowid
                _evento(c, i, usuario, "Relevada", f"{numero} · relevamiento automático")
            if faltan:
                suma = c.execute("SELECT ROUND(SUM(total), 2) s FROM fp_items WHERE factura_id=?", (ya["id"],)).fetchone()["s"]
                c.execute("UPDATE fp_facturas SET total_cobrar=?, total_facturado=? WHERE id=?", (suma, suma, ya["id"]))
                nuevas.append(f"{numero} (+{len(faltan)})")
                agregadas += len(faltan)
    with db.tx() as c:           # la fila completa de la extranet, también para las que ya estaban relevadas
        for ((anio, mes), clave), det in detalles.items():
            c.execute("UPDATE fp_items SET detalle=? WHERE resp_fiscal=? AND factura_id=(SELECT id FROM fp_facturas WHERE seccion='SEROS' AND numero=?)",
                      (det, clave, f"SEROS {mes}/{anio}"))
    return {"nuevas": nuevas, "agregadas": agregadas, "sin_padron": len(sin_padron)}


def _re_d(t):
    return re.sub(r"\D", "", str(t or ""))


def _vencida(i, fer, ahora):
    """Solicitada hace más de 2 días hábiles sin comprobante."""
    return i["estado"] == "Solicitada" and bool(i["solicitada"]) and \
        atencion.habiles(datetime.strptime(i["solicitada"], "%Y-%m-%d %H:%M:%S"), ahora, fer) > PLAZO_HABILES * 86400


def panel(dias=1, seccion=""):
    """Panel de resumen: estado por obra social, novedades recibidas en el período y pendientes de acción."""
    dias = dias if dias in (1, 7, 31) else 1
    seccion = _sec(seccion) if seccion else ""
    fer, ahora, v = atencion.feriados(), datetime.now(), _valores()
    desde = (ahora - timedelta(days=dias - 1)).strftime("%Y-%m-%d 00:00:00")
    hoy = ahora.strftime("%Y-%m-%d 00:00:00")
    per = lambda r: f"{_dma(r['periodo_desde'])} al {_dma(r['periodo_hasta'])}" if r.get("periodo_desde") and r.get("periodo_hasta") else ""
    facts = db.q("SELECT id, seccion, numero, total_cobrar, periodo_desde, periodo_hasta, creado, origen FROM fp_facturas")
    por_f = {f["id"]: f for f in facts}
    its = db.q("SELECT id, factura_id, estado, total, solicitada, mail_estado FROM fp_items")
    suma = {}
    for i in its:
        suma[i["factura_id"]] = suma.get(i["factura_id"], 0) + i["total"]
    obras = []
    for k, s in SECCIONES.items():
        mias = [i for i in its if por_f[i["factura_id"]]["seccion"] == k and i["total"] > 0]
        est = {e: sum(1 for i in mias if i["estado"] == e) for e in ESTADOS}
        alertas = []
        venc = sum(1 for i in mias if _vencida(i, fer, ahora))
        nomail = sum(1 for i in mias if i["estado"] == "Solicitada" and i["mail_estado"] not in (None, "", "enviado", "enviando"))
        nocuadra = sum(1 for f in facts if f["seccion"] == k and abs(suma.get(f["id"], 0) - f["total_cobrar"]) >= 0.05)
        if venc:
            alertas.append(f"{venc} sin respuesta")
        if nomail:
            alertas.append(f"{nomail} mail no salió" if nomail == 1 else f"{nomail} mails no salieron")
        if nocuadra:
            alertas.append(f"{nocuadra} no cuadra" if nocuadra == 1 else f"{nocuadra} no cuadran")
        obras.append({"seccion": k, "nombre": s["nombre"], "estados": est, "filas": len(mias), "vencidas": venc,
                      "avance": round(sum(AVANCE[i["estado"]] for i in mias) / len(mias)) if mias else 0,
                      "total": round(sum(i["total"] for i in mias), 2), "falta": round(sum(i["total"] for i in mias if i["estado"] in ("Pendiente", "Solicitada")), 2),
                      "alertas": alertas, "relevamiento": {"fecha": v.get(f"auto.{k}.fecha", ""), "texto": v.get(f"auto.{k}.texto", "")}})
    # Novedades: lo que fue entrando, de lo más nuevo a lo más viejo.
    nov = []
    for a in db.q("SELECT a.fecha, a.origen, a.tipo, a.letra, a.pto_venta, a.nro_comp, i.profesional, i.total, f.seccion, f.numero, f.periodo_desde, f.periodo_hasta "
                  "FROM fp_archivos a JOIN fp_items i ON i.id=a.item_id JOIN fp_facturas f ON f.id=i.factura_id WHERE a.fecha>=?", (desde,)):
        nov.append({"fecha": a["fecha"], "seccion": a["seccion"], "novedad": "Factura recibida por mail" if a["origen"] == "mail" else "Factura cargada por el analista",
                    "detalle": _comp_txt(a), "profesional": a["profesional"], "factura": a["numero"], "periodo": per(a), "importe": a["total"]})
    if db.q1("SELECT 1 AS x FROM sqlite_master WHERE name='fp_nc_archivos'"):
        for a in db.q("SELECT a.fecha, a.tipo, a.pto_venta, a.nro_comp, n.importe, i.profesional, f.seccion, f.numero, f.periodo_desde, f.periodo_hasta FROM fp_nc_archivos a "
                      "JOIN fp_nc n ON n.id=a.nc_id JOIN fp_items i ON i.id=n.item_id JOIN fp_facturas f ON f.id=n.factura_id WHERE a.clase='nc' AND a.fecha>=?", (desde,)):
            nov.append({"fecha": a["fecha"], "seccion": a["seccion"], "novedad": "Nota de crédito recibida", "detalle": f"NC {a['pto_venta']}-{a['nro_comp']}" if a["nro_comp"] else "",
                        "profesional": a["profesional"], "factura": a["numero"], "periodo": per(a), "importe": a["importe"] or 0})
    for f in facts:
        if (f["creado"] or "") >= desde:
            nov.append({"fecha": f["creado"], "seccion": f["seccion"], "novedad": ("Relevamiento: " if f["origen"] == "bot" else "Carga manual: ") + ("pagos nuevos" if f["seccion"] == "SEROS" else "factura nueva"),
                        "detalle": "", "profesional": "", "factura": f["numero"], "periodo": per(f), "importe": f["total_cobrar"]})
    pres = {p["codigo"]: p for p in db.q("SELECT id, codigo, seccion, total FROM fp_presentaciones")}
    for d in db.q("SELECT substr(fecha,1,10) AS dia, MAX(fecha) AS fecha, entidad_id AS codigo, COUNT(*) AS n FROM auditoria WHERE accion='factprof.presentacion.descarga' AND fecha>=? "
                  "GROUP BY dia, entidad_id", (desde,)):
        p = pres.get(d["codigo"])
        if p:
            r = db.q1("SELECT MIN(f.numero) AS numero, MIN(f.periodo_desde) AS periodo_desde, MAX(f.periodo_hasta) AS periodo_hasta FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE i.presentacion_id=?", (p["id"],)) or {}
            nov.append({"fecha": d["fecha"], "seccion": p["seccion"], "novedad": f"La obra social descargó {d['n']} " + ("comprobante" if d["n"] == 1 else "comprobantes"),
                        "detalle": f"Presentación {d['codigo']}", "profesional": "", "factura": r.get("numero") or "", "periodo": per(r), "importe": p["total"]})
    nov.sort(key=lambda n: n["fecha"], reverse=True)
    de_hoy = sum(1 for n in nov if n["fecha"] >= hoy) if dias > 1 else len(nov)
    por_os = {k: sum(1 for n in nov if n["seccion"] == k) for k in SECCIONES}
    if seccion:
        nov = [n for n in nov if n["seccion"] == seccion]
    # Pendientes de acción.
    conf = {o["seccion"]: o["estados"]["Confeccionada"] for o in obras}
    ncs = db.q("SELECT estado, COUNT(*) AS n FROM fp_nc GROUP BY estado") if db.q1("SELECT 1 AS x FROM sqlite_master WHERE name='fp_nc'") else []
    nc = {r["estado"]: r["n"] for r in ncs}
    tot = lambda campo: sum(o[campo] for o in obras)
    filas = sum(o["filas"] for o in obras)
    return {"obras": obras, "novedades": nov[:300], "novedades_por_os": por_os, "dias": dias, "seccion": seccion,
            "indicadores": {"novedades_hoy": de_hoy, "pendientes": sum(o["estados"]["Pendiente"] for o in obras), "sin_respuesta": tot("vencidas"),
                            "para_presentar": sum(conf.values()), "falta": round(tot("falta"), 2), "total": round(tot("total"), 2),
                            "avance": round(sum(o["avance"] * o["filas"] for o in obras) / filas) if filas else 0},
            "totales": {e: sum(o["estados"][e] for o in obras) for e in ESTADOS},
            "pendientes": {"para_presentar": {SECCIONES[k]["nombre"]: n for k, n in conf.items() if n}, "para_resolicitar": {o["nombre"]: o["vencidas"] for o in obras if o["vencidas"]},
                           "nc": {"por_analizar": nc.get("Solicitado", 0), "reclamos": nc.get("Reclamado", 0), "sin_presentar": nc.get("NC recibida", 0)}}}


def listar_facturas(seccion):
    s = _sec(seccion)
    fer, ahora = atencion.feriados(), datetime.now()
    filas = db.q("SELECT * FROM fp_facturas WHERE seccion=? ORDER BY COALESCE(NULLIF(emision,''), creado) DESC, id DESC", (s,))
    items = {}
    for i in db.q("SELECT i.id, i.factura_id, i.estado, i.total, i.solicitada FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE f.seccion=?", (s,)):
        items.setdefault(i["factura_id"], []).append(i)
    for f in filas:
        its = items.get(f["id"], [])
        f["filas"] = len(its)
        f["suma"] = round(sum(i["total"] for i in its), 2)
        f["cuadra"] = abs(f["suma"] - f["total_cobrar"]) < 0.05
        f["estados"] = {e: sum(1 for i in its if i["estado"] == e) for e in ESTADOS}
        f["vencidas"] = sum(1 for i in its if _vencida(i, fer, ahora))
        f["avance"] = round(sum(AVANCE[i["estado"]] for i in its) / len(its)) if its else 0
    return filas


def _tipo_auto(seccion, total, tope):
    return FCE if SECCIONES[seccion]["fce"] and total >= tope else FVE


def detalle_factura(fid):
    f = db.q1("SELECT * FROM fp_facturas WHERE id=?", (fid,))
    if not f:
        raise LookupError("Factura inexistente.")
    fer, ahora, tope = atencion.feriados(), datetime.now(), config()["tope_fce"]
    mails = {p["cuenta"].upper(): (p["mail"] or "").strip() for p in db.q("SELECT cuenta, mail FROM as_profesionales")}
    arch = {}
    for a in db.q("SELECT a.id, a.item_id, a.nombre, a.bytes, a.fecha, a.origen FROM fp_archivos a JOIN fp_items i ON i.id=a.item_id WHERE i.factura_id=? ORDER BY a.id", (fid,)):
        arch.setdefault(a["item_id"], []).append(a)
    items = db.q("SELECT id, profesional, matricula, resp_fiscal, exento, gravado, iva, debitado, total, estado, tipo_comp, mail, solicitada, solicitudes, mail_estado,"
                 " confeccionada, origen_comp, completada, presentacion_id, lote, token_vence, detalle FROM fp_items WHERE factura_id=? ORDER BY profesional, id", (fid,))
    codigos = {p["id"]: p["codigo"] for p in db.q("SELECT id, codigo FROM fp_presentaciones")}
    for i in items:
        m = mails.get((i["matricula"] or "").upper(), "")
        i["mail_padron"] = atencion.mail_valido(m)
        i["en_padron"] = (i["matricula"] or "").upper() in mails
        i["vencida"] = _vencida(i, fer, ahora)
        i["tipo_auto"] = _tipo_auto(f["seccion"], i["total"], tope)
        i["archivos"] = arch.get(i["id"], [])
        i["presentacion"] = codigos.get(i["presentacion_id"], "")
        try:
            i["detalle"] = json.loads(i["detalle"]) if i["detalle"] else None
        except ValueError:
            i["detalle"] = None
    f["suma"] = round(sum(i["total"] for i in items), 2)
    f["cuadra"] = abs(f["suma"] - f["total_cobrar"]) < 0.05
    return {"factura": f, "items": items, "seccion": config()["secciones"][f["seccion"]], "tope_fce": tope}


def descartadas(seccion):
    """Facturas que alguien eliminó: el relevamiento no las vuelve a traer."""
    pre = f"descartada.{seccion}."
    return {r["clave"][len(pre):] for r in db.q("SELECT clave FROM fp_config WHERE clave LIKE ?", (pre + "%",))}


def restaurar_descartadas(seccion):
    s = _sec(seccion)
    n = len(descartadas(s))
    with db.tx() as c:
        c.execute("DELETE FROM fp_config WHERE clave LIKE ?", (f"descartada.{s}.%",))
    return {"cantidad": n}


def para_rehacer(seccion):
    """Facturas del relevamiento que quedaron con la composición incompleta y sin movimientos: se vuelven a leer. {numero: id}"""
    return {f["numero"]: f["id"] for f in listar_facturas(seccion)
            if f["origen"] == "bot" and not f["cuadra"] and f["estados"]["Pendiente"] == f["filas"]
            and not db.scalar("SELECT COUNT(*) FROM fp_nc WHERE factura_id=?", (f["id"],))}


def eliminar_factura(fid, usuario, descartar=True):
    """Solo si ninguna fila avanzó: sirve para corregir una carga equivocada."""
    with db.tx() as c:
        f = c.execute("SELECT * FROM fp_facturas WHERE id=?", (fid,)).fetchone()
        if not f:
            raise LookupError("Factura inexistente.")
        if c.execute("SELECT 1 FROM fp_items WHERE factura_id=? AND estado<>'Pendiente'", (fid,)).fetchone():
            raise ValueError("Esa factura ya tiene solicitudes o comprobantes: no se puede eliminar.")
        if c.execute("SELECT 1 FROM fp_nc WHERE factura_id=?", (fid,)).fetchone():
            raise ValueError("Esa factura tiene partidas en el análisis de notas de crédito: no se puede eliminar.")
        c.execute("DELETE FROM fp_eventos WHERE item_id IN (SELECT id FROM fp_items WHERE factura_id=?)", (fid,))
        c.execute("DELETE FROM fp_items WHERE factura_id=?", (fid,))
        c.execute("DELETE FROM fp_facturas WHERE id=?", (fid,))
        if descartar:
            c.execute("INSERT INTO fp_config(clave, valor) VALUES (?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
                      (f"descartada.{f['seccion']}.{f['numero']}", f"{ahora_txt()} · {usuario}"))
    return {"numero": f["numero"], "seccion": f["seccion"]}


def vaciar(seccion, usuario):
    """Empezar de cero en una obra social: borra todas sus facturas relevadas con lo que cuelga de ellas (filas, solicitudes, comprobantes,
    presentaciones y notas de crédito) y la lista de eliminadas, para que el próximo relevamiento traiga todo de nuevo. No se puede deshacer."""
    with db.tx() as c:
        fids = [r["id"] for r in c.execute("SELECT id FROM fp_facturas WHERE seccion=?", (seccion,))]
        m = ",".join("?" * len(fids)) or "NULL"
        iids = [r["id"] for r in c.execute(f"SELECT id FROM fp_items WHERE factura_id IN ({m})", fids)]
        mi = ",".join("?" * len(iids)) or "NULL"
        tiene_nc = bool(c.execute("SELECT 1 FROM sqlite_master WHERE name='fp_nc'").fetchone())
        archivos = [os.path.join(DIR, os.path.basename(r["archivo"])) for r in c.execute(f"SELECT archivo FROM fp_archivos WHERE item_id IN ({mi})", iids)]
        ncs = 0
        if tiene_nc:
            nids = [r["id"] for r in c.execute(f"SELECT id FROM fp_nc WHERE factura_id IN ({m})", fids)]
            mn = ",".join("?" * len(nids)) or "NULL"
            archivos += [os.path.join(DIR, "nc", os.path.basename(r["archivo"])) for r in c.execute(f"SELECT archivo FROM fp_nc_archivos WHERE nc_id IN ({mn})", nids)]
            c.execute(f"DELETE FROM fp_nc_archivos WHERE nc_id IN ({mn})", nids)
            c.execute(f"DELETE FROM fp_nc_eventos WHERE nc_id IN ({mn})", nids)
            c.execute(f"DELETE FROM fp_nc WHERE id IN ({mn})", nids)
            ncs = len(nids)
        c.execute(f"DELETE FROM fp_archivos WHERE item_id IN ({mi})", iids)
        c.execute(f"DELETE FROM fp_eventos WHERE item_id IN ({mi})", iids)
        c.execute(f"DELETE FROM fp_items WHERE id IN ({mi})", iids)
        c.execute(f"DELETE FROM fp_facturas WHERE id IN ({m})", fids)
        pres = c.execute("DELETE FROM fp_presentaciones WHERE seccion=?", (seccion,)).rowcount
        c.execute("DELETE FROM fp_config WHERE clave LIKE ?", (f"descartada.{seccion}.%",))
    borrados = 0
    for ruta in archivos:            # los comprobantes tienen datos personales: no quedan sueltos en el disco
        try:
            os.remove(ruta)
            borrados += 1
        except OSError:
            pass
    return {"facturas": len(fids), "filas": len(iids), "archivos": borrados, "presentaciones": pres, "notas_credito": ncs}


def trazabilidad(item_id):
    i = db.q1("SELECT i.*, f.numero, f.seccion FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE i.id=?", (item_id,))
    if not i:
        raise LookupError("Fila inexistente.")
    for k in ("token_hash",):
        i.pop(k, None)
    _leer_pendientes(item_id)
    return {"item": i, "eventos": db.q("SELECT fecha, usuario, tipo, detalle FROM fp_eventos WHERE item_id=? ORDER BY id", (item_id,)),
            "archivos": db.q("SELECT id, nombre, bytes, fecha, origen, tipo, letra, pto_venta, nro_comp, concepto, lectura, vto FROM fp_archivos WHERE item_id=? ORDER BY id", (item_id,))}


def _leer_pendientes(item_id):
    """Los comprobantes cargados antes de que existiera la lectura automática se leen la primera vez que se abren."""
    from . import comprobante_pdf
    for a in db.q("SELECT id, archivo FROM fp_archivos WHERE item_id=? AND lectura IS NULL", (item_id,)):
        d = {"estado": "sin_leer", "tipo": "", "letra": "", "pto_venta": "", "nro_comp": "", "concepto": ""}
        try:
            with open(os.path.join(DIR, os.path.basename(a["archivo"])), "rb") as fh:
                d = comprobante_pdf.leer(fh.read(MAX_COMP + 1), a["archivo"].rsplit(".", 1)[-1].lower())
        except OSError:
            pass
        with db.tx() as c:
            c.execute("UPDATE fp_archivos SET tipo=?, pto_venta=?, nro_comp=?, concepto=?, lectura=?, letra=? WHERE id=? AND lectura IS NULL",
                      (d["tipo"], d["pto_venta"], d["nro_comp"], d["concepto"], d["estado"], d["letra"], a["id"]))


def corregir_comprobante(aid, datos, usuario):
    """Datos del comprobante cargados o corregidos a mano (imágenes, PDF escaneados o lecturas equivocadas)."""
    pv, nro = re.sub(r"\D", "", str(datos.get("pto_venta") or "")), re.sub(r"\D", "", str(datos.get("nro_comp") or ""))
    if len(pv) > 5 or len(nro) > 8:
        raise ValueError("El punto de venta lleva hasta 5 dígitos y el número de comprobante hasta 8.")
    with db.tx() as c:
        a = c.execute("SELECT a.id, a.item_id, a.nombre FROM fp_archivos a WHERE a.id=?", (aid,)).fetchone()
        if not a:
            raise LookupError("Comprobante inexistente.")
        letra = str(datos.get("letra") or "").strip().upper()
        vto = _fecha(datos.get("vto"), "el vencimiento de la factura de crédito electrónica", False)
        c.execute("UPDATE fp_archivos SET tipo=?, pto_venta=?, nro_comp=?, concepto=?, letra=?, vto=?, lectura='manual' WHERE id=?",
                  (_txt(datos.get("tipo"), 60), str(int(pv)).zfill(4) if pv else "", nro.zfill(8) if nro else "", _txt(datos.get("concepto"), 300), letra if letra in LETRAS else "", vto, aid))
        _evento(c, a["item_id"], usuario, "Datos del comprobante", f"«{a['nombre']}» · {str(int(pv)).zfill(4) if pv else '—'}-{nro.zfill(8) if nro else '—'} · cargados a mano")
    return {"item_id": a["item_id"]}


# ───────────────────────── solicitud de la factura individual ─────────────────────────

def _texto_solicitud(f, i, sec, tipo):
    os_n = sec["razon_social"] or f["os_nombre"]
    seros = f["seccion"] == "SEROS"
    pedido = (re.match(r"Pedido ([^·]+)", i["resp_fiscal"] or "") or [None, ""])[1].strip() if seros else ""
    concepto = (f"Honorarios Profesionales_{sec['nombre']}_" + ((f"Pedido {pedido} " if pedido and pedido != "s/n" else "") if seros else f"Factura CMSC {f['numero']} ")
                + f"Período desde {_dma(f['periodo_desde'])} hasta {_dma(f['periodo_hasta'])}")
    p = [f"Estimado/a Dr./Dra. {i['profesional']}:",
         "Solicitamos tenga a bien emitir el siguiente comprobante electrónico desde ARCA:",
         ("t", "Tipo de comprobante", tipo),
         ("b", "Datos del destinatario", f"CUIT: {sec['cuit']}\nCondición fiscal: {sec['cond_fiscal']}\nRazón social: {os_n}"),
         ("tabla", "Datos del importe por facturar", [("Total factura", _pesos(i["total"]))] if seros else _tabla_importes(i, "Total factura")),
         ("t", "Concepto a facturar", concepto)]
    if tipo == FCE:
        if i.get("vto_fce"):
            p.append(("t", "Fecha de vencimiento del pago a colocar en la factura", _dma(i["vto_fce"])))
        p.append("Al ser una factura de crédito electrónica, debe colocar el CBU del emisor y elegir la opción de circulación abierta.")
    p.append(f"A partir de esta solicitud cuenta con {PLAZO_HABILES} (dos) días hábiles como máximo para el envío. "
             "Con el botón «Responder y adjuntar factura» nos la hace llegar sin necesidad de responder este mail.")
    return (f"Solicitud de factura · {f['numero']}" + (f" · Pedido {pedido}" if pedido and pedido != "s/n" else "")) if seros else \
        f"Solicitud de factura · {sec['nombre']} · Factura CMSC {f['numero']}", p


def _mail_estado(item_id, estado):
    with db.tx() as c:
        c.execute("UPDATE fp_items SET mail_estado=? WHERE id=?", (estado, item_id))
        if estado != "enviado":
            _evento(c, item_id, "sistema", "Mail no enviado", "El envío de mails no está configurado" if estado == "sin configurar" else "Falló el envío de la solicitud")


def solicitar(ids, tipo, usuario, url_base):
    """Manda la solicitud a cada profesional (mail del padrón). Sirve también para re-solicitar. Las filas sin mail válido no se solicitan
    y se informan. tipo: "" = según el tope de FCE; o FCE / FVE para forzarlo."""
    try:
        ids = list(dict.fromkeys(int(x) for x in (ids or [])))
    except (TypeError, ValueError):
        raise ValueError("Selección inválida.") from None
    if not ids:
        raise ValueError("Tildá al menos una fila.")
    if len(ids) > 500:
        raise ValueError("Se pueden solicitar hasta 500 por vez.")
    if tipo not in ("", FCE, FVE):
        raise ValueError("Tipo de comprobante inválido.")
    if not atencion.mail_configurado("FP"):
        raise ValueError("El envío de mails no está configurado: no se pueden solicitar facturas.")
    cfg = config()
    hechas, sin_mail, envios = [], [], []
    with db.tx() as c:
        for iid in ids:
            i = c.execute("SELECT * FROM fp_items WHERE id=?", (iid,)).fetchone()
            if not i:
                raise LookupError("Fila inexistente.")
            f = c.execute("SELECT * FROM fp_facturas WHERE id=?", (i["factura_id"],)).fetchone()
            sec = cfg["secciones"][f["seccion"]]
            if not (sec["cuit"] and sec["cond_fiscal"] and sec["razon_social"]):
                raise ValueError(f"Faltan los datos fiscales de {sec['nombre']} (CUIT, condición fiscal y razón social): cargalos en Configuración.")
            if i["estado"] not in ("Pendiente", "Solicitada"):
                raise ValueError(f"{i['profesional']}: ya tiene el comprobante ({i['estado'].lower()}), no hace falta solicitarlo.")
            if i["total"] <= 0:
                raise ValueError(f"{i['profesional']}: el total a cobrar es cero, no hay nada que facturar.")
            p = c.execute("SELECT mail FROM as_profesionales WHERE UPPER(cuenta)=?", ((i["matricula"] or "").upper(),)).fetchone()
            mail = (p["mail"] or "").strip() if p else ""
            if not atencion.mail_valido(mail):
                sin_mail.append(f"{i['matricula']} · {i['profesional']}")
                continue
            tipo_i = tipo or _tipo_auto(f["seccion"], i["total"], cfg["tope_fce"])
            token = secrets.token_urlsafe(16)
            vence = (datetime.now() + timedelta(days=ENLACE_DIAS)).strftime("%Y-%m-%d %H:%M:%S")
            otra = i["estado"] == "Solicitada"
            vto = vto_fce() if tipo_i == FCE and f["seccion"] == "MEDIFE" else ""       # el cronograma es de MEDIFE
            c.execute("UPDATE fp_items SET estado='Solicitada', tipo_comp=?, mail=?, token_hash=?, token_vence=?, solicitada=?, solicitudes=solicitudes+1, mail_estado='enviando', vto_fce=? WHERE id=?",
                      (tipo_i, mail, hashlib.sha256(token.encode()).hexdigest(), vence, ahora_txt(), vto, iid))
            _evento(c, iid, usuario, "Re-solicitada" if otra else "Solicitada", f"{tipo_i} · mail a {mail}" + (f" · vencimiento {_dma(vto)}" if vto else ""))
            i = {**dict(i), "vto_fce": vto}
            envios.append((iid, mail, dict(f), dict(i), sec, tipo_i, token))
            hechas.append(iid)
    for iid, mail, f, i, sec, tipo_i, token in envios:
        asunto, parrafos = _texto_solicitud(f, i, sec, tipo_i)
        enlace = f"{url_base.rstrip('/')}/factura/{token}"
        atencion.enviar_mail([mail], asunto, "\n\n".join([_plano(x) for x in parrafos] + ["Responder y adjuntar factura: " + enlace, "Facturación · Colegio Médico del Sur del Chubut"]),
                             f"{f['numero']} · {i['matricula']}", al_terminar=lambda estado, _i=iid: _mail_estado(_i, estado),
                             html_cuerpo=_html(parrafos, ("Responder y adjuntar factura", enlace)), cuenta="FP")
    return {"solicitadas": len(hechas), "sin_mail": sin_mail}


def _plano(p):
    """Versión de texto de un párrafo del mail. Los párrafos con formato son tuplas: ("t", título, valor), ("b", título, líneas) y ("tabla", título, filas)."""
    if isinstance(p, str):
        return p
    if p[0] == "t":
        return f"{p[1]}: {p[2]}"
    if p[0] == "b":
        return f"{p[1]}\n{p[2]}"
    return p[1] + "\n" + "\n".join(f"{r}: {v}" for r, v in p[2])


def _tabla_importes(i, total="Total"):
    """Filas de «Datos del importe»: neto gravado, IVA, exento y total. Los ceros se muestran."""
    return [("Neto gravado", _pesos(i.get("gravado") or 0)), ("IVA", _pesos(i.get("iva") or 0)), ("Exento", _pesos(i.get("exento") or 0)), (total, _pesos(i.get("total") or 0))]


def _html(parrafos, boton=None):
    """Cuerpo HTML de los mails de Facturación: títulos en negrita e importes en una tabla sin recuadros. Todo el texto se escapa acá."""
    e = lambda x: html.escape(str(x)).replace("\n", "<br>")
    partes = []
    for p in parrafos:
        if not p:
            continue
        if isinstance(p, str):
            partes.append(f'<p style="margin:0 0 14px">{e(p)}</p>')
        elif p[0] == "t":
            partes.append(f'<p style="margin:0 0 14px"><b>{e(p[1])}:</b> {e(p[2])}</p>')
        elif p[0] == "b":
            partes.append(f'<p style="margin:0 0 14px"><b>{e(p[1])}</b><br>{e(p[2])}</p>')
        else:
            filas = ""
            for n, (r, v) in enumerate(p[2]):
                ult = n == len(p[2]) - 1 and len(p[2]) > 1
                est = "padding:6px 0;border-top:%s;%s" % ("2px solid #98a2b3" if ult else "1px solid #e4e7ec" if n else "0", "font-weight:bold;" if ult or len(p[2]) == 1 else "")
                filas += f'<tr><td style="{est}">{e(r)}</td><td align="right" style="{est}padding-left:28px;white-space:nowrap">{e(v)}</td></tr>'
            partes.append(f'<p style="margin:0 0 6px"><b>{e(p[1])}</b></p><table cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin:0 0 16px;min-width:300px;font-size:14px">{filas}</table>')
    if boton:
        partes.append(f'<p style="margin:6px 0 18px"><a href="{html.escape(boton[1], quote=True)}" style="display:inline-block;background:#2f4a6d;color:#ffffff;'
                      f'text-decoration:none;font-weight:bold;padding:11px 20px;border-radius:6px">{html.escape(boton[0])}</a></p>')
    return ('<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;line-height:1.5;color:#1f2733;max-width:560px">'
            + "".join(partes) + '<p style="margin:18px 0 0;color:#667085">Facturación · Colegio Médico del Sur del Chubut</p></div>')


# ───────────────────────── comprobantes ─────────────────────────

def _validar(nombre, contenido):
    limpio = re.sub(r"[^\w .()-]", "_", os.path.basename(str(nombre or "").replace("\\", "/")))[:120]
    ext = limpio.rsplit(".", 1)[-1].lower() if "." in limpio else ""
    if ext not in FIRMAS:
        raise ValueError(f"«{limpio}»: el comprobante debe ser un archivo PDF, PNG o JPG.")
    if not contenido:
        raise ValueError(f"«{limpio}» está vacío.")
    if len(contenido) > MAX_COMP:
        raise ValueError(f"«{limpio}» supera los 5 MB.")
    if not any(contenido.startswith(x) for x in FIRMAS[ext]):
        raise ValueError(f"El contenido de «{limpio}» no corresponde a su tipo de archivo.")
    return "jpg" if ext == "jpeg" else ext, limpio


LETRAS = ("A", "B", "C", "M")


def datos_comprobante(d):
    """Valida los datos que el analista confirma al adjuntar: punto de venta (4 dígitos), número (8 dígitos), letra y tipo."""
    pv, nro = re.sub(r"\D", "", str(d.get("pto_venta") or "")), re.sub(r"\D", "", str(d.get("nro_comp") or ""))
    letra, tipo = str(d.get("letra") or "").strip().upper(), str(d.get("tipo") or "").strip()
    if not pv or len(pv) > 5 or int(pv) == 0:
        raise ValueError("Completá el punto de venta (cuatro dígitos).")
    if not nro or len(nro) > 8 or int(nro) == 0:
        raise ValueError("Completá el número de comprobante (ocho dígitos).")
    if letra not in LETRAS:
        raise ValueError("Elegí la letra del comprobante.")
    if tipo not in (FCE, FVE):
        raise ValueError("Elegí el tipo de comprobante.")
    vto = _fecha(d.get("vto"), "el vencimiento de la factura de crédito electrónica", False) if tipo == FCE else ""
    return {"pto_venta": str(int(pv)).zfill(4), "nro_comp": nro.zfill(8), "letra": letra, "tipo": tipo, "vto": vto}


def _adjuntar(c, item, nombre, contenido, origen, usuario, datos=None):
    if item["estado"] == "Completada":
        raise ValueError("Esa fila ya está completada: no admite más comprobantes.")
    if c.execute("SELECT COUNT(*) FROM fp_archivos WHERE item_id=?", (item["id"],)).fetchone()[0] >= 6:
        raise ValueError("Esa fila ya tiene el máximo de archivos (6).")
    ext, limpio = _validar(nombre, contenido)
    archivo = f"{uuid.uuid4().hex}.{ext}"
    ruta = os.path.join(DIR, archivo)
    with open(ruta, "wb") as fh:
        fh.write(contenido)
    os.chmod(ruta, 0o600)
    from . import comprobante_pdf
    d = comprobante_pdf.leer(contenido, ext)
    if datos:                    # lo que confirmó el analista manda sobre lo leído
        d.update(datos, estado="confirmado")
    c.execute("INSERT INTO fp_archivos(item_id, archivo, nombre, bytes, fecha, origen, tipo, pto_venta, nro_comp, concepto, lectura, letra, vto) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (item["id"], archivo, limpio, len(contenido), ahora_txt(), origen, d["tipo"], d["pto_venta"], d["nro_comp"], d["concepto"], d["estado"], d["letra"], d.get("vto") or ""))
    if item["estado"] != "Confeccionada":
        c.execute("UPDATE fp_items SET estado='Confeccionada', confeccionada=?, origen_comp=? WHERE id=?", (ahora_txt(), origen, item["id"]))
    _evento(c, item["id"], usuario, "Confeccionada" if item["estado"] != "Confeccionada" else "Comprobante agregado",
            f"«{limpio}» · {'enviado por el profesional desde el mail' if origen == 'mail' else 'cargado por el analista'}")
    return limpio


def adjuntar_analista(item_id, nombre, contenido, usuario, datos):
    datos = datos_comprobante(datos or {})
    with db.tx() as c:
        i = c.execute("SELECT * FROM fp_items WHERE id=?", (item_id,)).fetchone()
        if not i:
            raise LookupError("Fila inexistente.")
        if c.execute("SELECT seccion FROM fp_facturas WHERE id=?", (i["factura_id"],)).fetchone()["seccion"] != "MEDIFE":
            datos["vto"] = ""            # el vencimiento según cronograma solo se pide en MEDIFE
        elif datos["tipo"] == FCE and not datos["vto"]:
            raise ValueError("Cargá el vencimiento de la factura de crédito electrónica (dd/mm/aaaa).")
        limpio = _adjuntar(c, i, nombre, contenido, "analista", usuario, datos)
        _evento(c, i["id"], usuario, "Datos del comprobante", f"{datos['tipo']} {datos['letra']} {datos['pto_venta']}-{datos['nro_comp']}" + (f" · vencimiento {_dma(datos['vto'])}" if datos["vto"] else ""))
        f = c.execute("SELECT numero FROM fp_facturas WHERE id=?", (i["factura_id"],)).fetchone()
    return {"numero": f["numero"], "matricula": i["matricula"], "archivo": limpio}


def _por_token(c, token):
    if not re.match(r"^[A-Za-z0-9_-]{16,40}$", str(token or "")):
        return None
    return c.execute("SELECT * FROM fp_items WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()


def respuesta_info(token):
    """Lo que ve el profesional al abrir el enlace del mail. No expone nada más que su propia fila."""
    with db.tx() as c:
        i = _por_token(c, token)
        if not i:
            return None
        f = c.execute("SELECT numero, seccion, periodo_desde, periodo_hasta FROM fp_facturas WHERE id=?", (i["factura_id"],)).fetchone()
        n = c.execute("SELECT COUNT(*) FROM fp_archivos WHERE item_id=?", (i["id"],)).fetchone()[0]
    return {"profesional": i["profesional"], "os": SECCIONES[f["seccion"]]["nombre"], "factura": f["numero"], "tipo": i["tipo_comp"], "total": i["total"],
            "desglose": None if f["seccion"] == "SEROS" else {"gravado": i["gravado"] or 0, "iva": i["iva"] or 0, "exento": i["exento"] or 0},
            "periodo": f"{_dma(f['periodo_desde'])} al {_dma(f['periodo_hasta'])}", "recibidos": n,
            "cerrada": i["estado"] == "Completada", "vencido": (i["token_vence"] or "") < ahora_txt()}


def respuesta_registrar(token, nombre, contenido):
    with db.tx() as c:
        i = _por_token(c, token)
        if not i:
            raise LookupError("El enlace no es válido.")
        if i["estado"] == "Completada":
            raise ValueError("Esta factura ya fue presentada: no admite más comprobantes.")
        if (i["token_vence"] or "") < ahora_txt():
            raise ValueError("El enlace venció. Comunicate con Facturación del Colegio.")
        if not nombre:
            raise ValueError("Adjuntá la factura: es obligatoria.")
        limpio = _adjuntar(c, i, nombre, contenido, "mail", i["profesional"])
        f = c.execute("SELECT numero FROM fp_facturas WHERE id=?", (i["factura_id"],)).fetchone()
    return {"numero": f["numero"], "matricula": i["matricula"], "profesional": i["profesional"], "archivo": limpio}


def ruta_archivo(aid):
    a = db.q1("SELECT a.archivo, a.nombre, i.matricula FROM fp_archivos a JOIN fp_items i ON i.id=a.item_id WHERE a.id=?", (aid,))
    if not a or not re.match(r"^[0-9a-f]{32}\.(pdf|png|jpg)$", a["archivo"]):
        raise LookupError("Archivo inexistente.")
    ruta = os.path.join(DIR, a["archivo"])
    if not os.path.isfile(ruta):
        raise LookupError("El archivo ya no está en el servidor.")
    return ruta, a["nombre"], a["matricula"]


# ───────────────────────── presentación ─────────────────────────

def _confeccionadas(c, ids, modalidad):
    try:
        ids = list(dict.fromkeys(int(x) for x in (ids or [])))
    except (TypeError, ValueError):
        raise ValueError("Selección inválida.") from None
    if not ids:
        raise ValueError("Tildá al menos una fila.")
    if len(ids) > 500:
        raise ValueError("Se pueden presentar hasta 500 por vez.")
    items, seccion = [], None
    for iid in ids:
        i = c.execute("SELECT i.*, f.seccion, f.numero FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id WHERE i.id=?", (iid,)).fetchone()
        if not i:
            raise LookupError("Fila inexistente.")
        if i["estado"] != "Confeccionada":
            raise ValueError(f"{i['profesional']}: solo se presentan las filas con el comprobante adjunto (estado Confeccionada).")
        if seccion and i["seccion"] != seccion:
            raise ValueError("Las filas tildadas son de obras sociales distintas.")
        seccion = i["seccion"]
        items.append(i)
    if SECCIONES[seccion]["presentacion"] != modalidad:
        raise ValueError(f"{SECCIONES[seccion]['nombre']} se presenta por el portal con número de lote." if modalidad == "mail"
                         else f"{SECCIONES[seccion]['nombre']} se presenta enviando el ZIP por mail.")
    return items, seccion


def _codigo(c):
    n = c.execute("SELECT COUNT(*) FROM fp_presentaciones").fetchone()[0] + 1
    return f"P{n:06d}"


def _zip(c, items):
    """ZIP con los comprobantes de las filas. Cada archivo lleva matrícula y nombre para que la obra social lo identifique."""
    buf, usados = io.BytesIO(), set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i in items:
            archivos = c.execute("SELECT archivo, nombre FROM fp_archivos WHERE item_id=? ORDER BY id", (i["id"],)).fetchall()
            if not archivos:
                raise ValueError(f"{i['profesional']}: no tiene el comprobante adjunto.")
            for n, a in enumerate(archivos, 1):
                base = re.sub(r"[^\w .-]", "_", f"{i['matricula']}_{i['profesional']}")[:80]
                nombre = f"{base}{'_' + str(n) if len(archivos) > 1 else ''}.{a['archivo'].rsplit('.', 1)[-1]}"
                while nombre in usados:
                    nombre = "_" + nombre
                usados.add(nombre)
                with open(os.path.join(DIR, a["archivo"]), "rb") as fh:
                    z.writestr(nombre, fh.read())
    return buf.getvalue()


def zip_de(ids):
    with db.tx() as c:
        try:
            ids = [int(x) for x in ids]
        except (TypeError, ValueError):
            raise ValueError("Selección inválida.") from None
        items = [c.execute("SELECT * FROM fp_items WHERE id=?", (i,)).fetchone() for i in ids[:500]]
        if not items or any(i is None for i in items):
            raise LookupError("Fila inexistente.")
        return _zip(c, items)


def _pres_estado(pid, estado):
    with db.tx() as c:
        c.execute("UPDATE fp_presentaciones SET mail_estado=? WHERE id=?", (estado, pid))


def presentar_mail(ids, destinos, usuario, url_base=""):
    """SWISS, OSDE y SEROS: envía a los mails elegidos un enlace con los comprobantes tildados, para descargarlos uno a uno, y completa las filas."""
    if not atencion.mail_configurado("FP"):
        raise ValueError("El envío de mails no está configurado: no se puede enviar la presentación.")
    cfg = config()
    with db.tx() as c:
        items, seccion = _confeccionadas(c, ids, "mail")
        permitidos = [m.strip() for m in cfg["secciones"][seccion]["mails"].split(",") if m.strip()]
        destinos = [m for m in dict.fromkeys(str(x).strip() for x in (destinos or [])) if m]
        if not destinos:
            raise ValueError("Elegí al menos un mail de destino.")
        if any(m not in permitidos for m in destinos):
            raise ValueError("Solo se puede enviar a los mails cargados en Configuración para esa obra social.")
        for i in items:
            if not c.execute("SELECT 1 FROM fp_archivos WHERE item_id=?", (i["id"],)).fetchone():
                raise ValueError(f"{i['profesional']}: no tiene el comprobante adjunto.")
        codigo, total = _codigo(c), round(sum(i["total"] for i in items), 2)
        token = secrets.token_urlsafe(24)
        vence = (datetime.now() + timedelta(days=ENLACE_PRES_DIAS)).strftime("%Y-%m-%d %H:%M:%S")
        pid = c.execute("INSERT INTO fp_presentaciones(codigo, seccion, fecha, usuario, destino, cantidad, total, mail_estado, token_hash, token_vence) VALUES (?,?,?,?,?,?,?,'enviando',?,?)",
                        (codigo, seccion, ahora_txt(), usuario, ", ".join(destinos), len(items), total, hashlib.sha256(token.encode()).hexdigest(), vence)).lastrowid
        per = c.execute(f"SELECT MIN(periodo_desde) d, MAX(periodo_hasta) h FROM fp_facturas WHERE id IN ({','.join('?' * len(items))})", [i["factura_id"] for i in items]).fetchone()
        for i in items:
            c.execute("UPDATE fp_items SET estado='Completada', completada=?, presentacion_id=?, token_hash=NULL WHERE id=?", (ahora_txt(), pid, i["id"]))
            _evento(c, i["id"], usuario, "Completada", f"Presentación {codigo} enviada por mail a {', '.join(destinos)}")
        facturas = sorted({i["numero"] for i in items})
    nombre = SECCIONES[seccion]["nombre"]
    periodo = f"{_dma(per['d'])} al {_dma(per['h'])}" if per and per["d"] and per["h"] else ""
    enlace = f"{url_base.rstrip('/')}/presentacion/{token}"
    parrafos = ["Estimados:", f"Presentamos {len(items)} comprobante(s) de profesionales del Colegio Médico del Sur del Chubut correspondientes a {nombre}, "
                              f"factura(s) {', '.join(facturas)}, por un total de {_pesos(total)}."]
    if periodo:
        parrafos.append(f"Período: {periodo}")
    parrafos += [f"Código de presentación: {codigo}",
                 f"Con el botón «Ver y descargar comprobantes» se abre la lista con cada comprobante en PDF para descargarlo. El enlace está disponible por {ENLACE_PRES_DIAS} días."]
    atencion.enviar_mail(destinos, f"Presentación de comprobantes {codigo} · {nombre}" + (f" · Período {periodo}" if periodo else ""),
                         "\n\n".join(parrafos + ["Ver y descargar comprobantes: " + enlace, "Facturación · Colegio Médico del Sur del Chubut"]), codigo,
                         al_terminar=lambda estado: _pres_estado(pid, estado), html_cuerpo=_html(parrafos, ("Ver y descargar comprobantes", enlace)), cuenta="FP")
    return {"codigo": codigo, "cantidad": len(items), "destinos": destinos, "seccion": seccion}


def presentar_lote(ids, lote, usuario):
    """MEDIFE: se sube al portal y se completa recién al cargar el número de lote."""
    lote = _txt(lote, 40)
    if not re.match(r"^[\w./-]{2,40}$", lote):
        raise ValueError("Cargá el número de lote de MEDIFE.")
    with db.tx() as c:
        items, seccion = _confeccionadas(c, ids, "portal")
        codigo = _codigo(c)
        pid = c.execute("INSERT INTO fp_presentaciones(codigo, seccion, fecha, usuario, destino, cantidad, total, lote, mail_estado) VALUES (?,?,?,?,?,?,?,?,'')",
                        (codigo, seccion, ahora_txt(), usuario, "Portal", len(items), round(sum(i["total"] for i in items), 2), lote)).lastrowid
        for i in items:
            c.execute("UPDATE fp_items SET estado='Completada', completada=?, presentacion_id=?, lote=?, token_hash=NULL WHERE id=?", (ahora_txt(), pid, lote, i["id"]))
            _evento(c, i["id"], usuario, "Completada", f"Presentación {codigo} · subida al portal · lote {lote}")
    return {"codigo": codigo, "cantidad": len(items), "lote": lote, "seccion": seccion}


def _comp_txt(a):
    """«Factura A 0003-00000848», con lo que se sepa del comprobante."""
    if not a or not a.get("nro_comp"):
        return ""
    tipo = "FCE" if "crédito" in (a.get("tipo") or "").lower() and "factura" in (a.get("tipo") or "").lower() else ("NC" if "nota de crédito" in (a.get("tipo") or "").lower() else "Factura")
    return f"{tipo} {a.get('letra') or ''} {a.get('pto_venta') or ''}-{a['nro_comp']}".replace("  ", " ")


def listar_presentaciones():
    """Cada presentación con la(s) factura(s) de origen de la obra social y el comprobante de cada profesional."""
    pres = db.q("SELECT id, codigo, seccion, fecha, usuario, destino, cantidad, total, lote, mail_estado, token_vence FROM fp_presentaciones ORDER BY id DESC LIMIT 500")
    por = {}
    for i in db.q("SELECT i.id, i.presentacion_id, i.profesional, i.matricula, i.total, f.numero FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id "
                  "WHERE i.presentacion_id IS NOT NULL ORDER BY f.numero, i.profesional"):
        por.setdefault(i["presentacion_id"], []).append(i)
    ult = {}
    for a in db.q("SELECT a.item_id, a.tipo, a.letra, a.pto_venta, a.nro_comp FROM fp_archivos a JOIN fp_items i ON i.id=a.item_id WHERE i.presentacion_id IS NOT NULL ORDER BY a.id"):
        ult[a["item_id"]] = a            # el último archivo de cada fila es el vigente
    for p in pres:
        its = por.get(p["id"], [])
        p["facturas"] = sorted({i["numero"] for i in its})
        p["comprobantes"] = [{"profesional": i["profesional"], "matricula": i["matricula"], "total": i["total"], "factura": i["numero"], "comprobante": _comp_txt(ult.get(i["id"]))} for i in its]
        p["enlace_vigente"] = bool(p.pop("token_vence") or "") and not p["lote"]
    return pres


# ───────────────────────── enlace de descarga para la obra social ─────────────────────────

def _pres_por_token(c, token):
    if not re.match(r"^[A-Za-z0-9_-]{24,48}$", str(token or "")):
        return None
    p = c.execute("SELECT * FROM fp_presentaciones WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    return p if p and (p["token_vence"] or "") >= ahora_txt() else None


def presentacion_publica(token):
    """Lo que ve la obra social con el enlace del mail: solo los comprobantes de esa presentación."""
    with db.tx() as c:
        p = _pres_por_token(c, token)
        if not p:
            return None
        its = c.execute("SELECT i.id, i.profesional, i.matricula, i.total, f.numero, f.periodo_desde, f.periodo_hasta FROM fp_items i JOIN fp_facturas f ON f.id=i.factura_id "
                        "WHERE i.presentacion_id=? ORDER BY f.numero, i.profesional", (p["id"],)).fetchall()
        filas = []
        for i in its:
            arch = c.execute("SELECT id, nombre, bytes, tipo, letra, pto_venta, nro_comp FROM fp_archivos WHERE item_id=? ORDER BY id", (i["id"],)).fetchall()
            filas.append({"profesional": i["profesional"], "matricula": i["matricula"], "total": i["total"], "factura": i["numero"],
                          "comprobante": _comp_txt(dict(arch[-1])) if arch else "", "archivos": [{"id": a["id"], "nombre": a["nombre"], "bytes": a["bytes"]} for a in arch]})
    d, h = min((i["periodo_desde"] or "" for i in its), default=""), max((i["periodo_hasta"] or "" for i in its), default="")
    return {"codigo": p["codigo"], "os": SECCIONES[p["seccion"]]["nombre"], "fecha": p["fecha"], "total": p["total"], "cantidad": len(filas),
            "periodo": f"{_dma(d)} al {_dma(h)}" if d and h else "", "facturas": sorted({f["factura"] for f in filas}), "filas": filas, "vence": p["token_vence"]}


def presentacion_archivo(token, aid):
    """Un comprobante de la presentación. Solo entrega archivos que pertenecen a esa presentación."""
    with db.tx() as c:
        p = _pres_por_token(c, token)
        if not p:
            return None
        a = c.execute("SELECT a.archivo, a.nombre, a.pto_venta, a.nro_comp, i.matricula FROM fp_archivos a JOIN fp_items i ON i.id=a.item_id WHERE a.id=? AND i.presentacion_id=?", (aid, p["id"])).fetchone()
    if not a:
        return None
    ruta = os.path.join(DIR, os.path.basename(a["archivo"]))
    ext = a["archivo"].rsplit(".", 1)[-1].lower()
    nombre = re.sub(r"[^A-Za-z0-9_.-]", "", f"{p['codigo']}_{a['matricula'] or 's-m'}" + (f"_{a['pto_venta']}-{a['nro_comp']}" if a["nro_comp"] else f"_{aid}")) + "." + ext      # cada PDF con un nombre que lo identifica
    return (ruta, nombre, p["codigo"], a["matricula"]) if os.path.isfile(ruta) else None


def resumen():
    """Para la tarjeta de la pantalla de entrada."""
    fer, ahora = atencion.feriados(), datetime.now()
    its = db.q("SELECT estado, solicitada FROM fp_items")
    return {"pendientes": sum(1 for i in its if i["estado"] in ("Pendiente", "Solicitada")), "confeccionadas": sum(1 for i in its if i["estado"] == "Confeccionada"),
            "vencidas": sum(1 for i in its if _vencida(i, fer, ahora))}
