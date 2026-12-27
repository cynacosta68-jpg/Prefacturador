"""Archivos descargados → prácticas en Administración.

  • Separación estricta por tipo (problema 2): un PDF cuyo encabezado indica otro tipo no se analiza.
  • Control de duplicados (problema 4): archivo repetido (SHA-256) y práctica repetida (clave única).
  • Domicilio / lugar de atención en cada práctica (problema 5).
"""
from __future__ import annotations

import hashlib
import os
import threading
from collections import Counter
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import session_scope

from ..audit import auditar, versionar
from ..models import ETIQUETA_TIPO, P_PENDIENTE, Archivo, Practica
from .control import controlar_archivo
from .parser_html import parsear_html
from .parser_pdf import normalizar_fila, parsear_pdf
from .unitario import ajustar as ajustar_unitario
from .unitario import tarifas_aprendidas


def clave_dedup(tipo: str, cuit: str | None, campos: dict, ocurrencia: int) -> str:
    f = campos.get("fecha_prestacion")
    # el código ORIGINAL del reporte (no el código EVWEB, que es editable y depende de la regla vigente)
    partes = [tipo, cuit or "", campos.get("rrn") or "", campos.get("codigo_original") or campos.get("cod_practica") or "",
              f.isoformat() if f else "", campos.get("afiliado_numero") or "", campos.get("tipo_importe") or ""]
    if not campos.get("rrn"):
        partes.append(str(campos.get("total") or ""))
    partes.append(str(ocurrencia))
    return hashlib.sha256("|".join(partes).encode()).hexdigest()


def _leer_archivo(archivo: Archivo):
    """Lee el reporte; si es un PDF "impreso" usa (y completa) el OCR guardado del archivo."""
    if archivo.formato == "html":
        return parsear_html(archivo.contenido)
    cache = dict(archivo.ocr_cache or {})
    antes = len(cache)
    from . import parser_pdf
    aid = archivo.id

    def guardar_parcial(c: dict) -> None:
        with session_scope() as db2:
            a2 = db2.get(Archivo, aid)
            if a2 is not None:
                a2.ocr_cache = c
    parser_pdf.GUARDAR_OCR = guardar_parcial
    try:
        res = parsear_pdf(archivo.contenido, cache)
    finally:
        parser_pdf.GUARDAR_OCR = None
    if len(cache) != antes:
        archivo.ocr_cache = cache
    fallidas = list(parser_pdf.OCR_FALLIDAS)
    res.ocr = bool(cache) or bool(fallidas)
    archivo.leido_ocr = res.ocr
    if res.ocr:
        res.advertencias.insert(0, f"PDF sin texto (impreso): leído por OCR ({len(cache)} página(s)). Revisar "
                                   "especialmente si el control marca diferencias.")
    if fallidas:
        res.advertencias.insert(1, f"El OCR no pudo leer {len(fallidas)} página(s): "
                                   f"{', '.join(map(str, fallidas[:15]))}{'…' if len(fallidas) > 15 else ''}. "
                                   "Usá \"Volver a leer\" para reintentarlas.")
    if res.ocr and not res.filas:
        raise RuntimeError(f"El OCR no reconoció ninguna fila ({len(fallidas)} página(s) sin leer). "
                           "Usá \"Volver a leer\" o subí el PDF original de Conexia")
    return res


def _identificar_archivo(db: Session, archivo: Archivo, res) -> None:
    """Reporte sin profesional (subido a mano y no reconocido al subirlo): se identifica por el CUIT leído o por el
    nombre del encabezado, se asigna el profesional y se renombra el archivo."""
    if archivo.profesional_id:
        return
    from ..bot.worker import nombre_archivo
    from ..models import Profesional
    from .parser_pdf import buscar_profesional, identificar_reporte
    perfiles = list(db.execute(select(Profesional.cuit, Profesional.nombre)).all())
    cuit = buscar_profesional(perfiles, res.cuit_reporte or archivo.cuit, None)
    if not cuit and archivo.formato == "pdf":
        ident = identificar_reporte(archivo.contenido)
        cuit = buscar_profesional(perfiles, ident["cuit"], ident["nombre"])
    if not cuit:
        return
    prof = db.scalar(select(Profesional).where(Profesional.cuit == cuit))
    if not prof:
        return
    archivo.cuit, archivo.profesional_id, archivo.profesional_nombre = prof.cuit, prof.id, prof.nombre
    etiqueta = {"PRACTICAS": "Prácticas", "PRACTICAS_ESP": "Prácticas Esp", "AMBULATORIO": "Ambulatorio"}.get(
        res.tipo_detectado or "", None)
    archivo.nombre_archivo = nombre_archivo(prof.nombre, archivo.tipo, None, archivo.formato or "pdf", False, etiqueta)
    for p in db.scalars(select(Practica).where(Practica.archivo_id == archivo.id, Practica.cuit.is_(None))):
        p.cuit, p.profesional_id, p.profesional_nombre = prof.cuit, prof.id, prof.nombre


def analizar_archivo(db: Session, archivo: Archivo, usuario: str | None) -> dict:
    res = _leer_archivo(archivo)
    _identificar_archivo(db, archivo, res)
    adv = list(res.advertencias)
    archivo.tipo_detectado = res.tipo_detectado

    familia = {"PRACTICAS": "PRACTICAS_ESP"}
    if res.tipo_detectado and familia.get(res.tipo_detectado, res.tipo_detectado) != archivo.tipo:
        adv.insert(0, f"El reporte parece de {ETIQUETA_TIPO.get(res.tipo_detectado, res.tipo_detectado)} "
                      f"y se esperaba {ETIQUETA_TIPO[archivo.tipo]}: no se analizó para no mezclar datos.")
        archivo.analizado, archivo.analizado_at, archivo.filas, archivo.advertencias = True, datetime.utcnow(), 0, adv
        auditar(db, usuario, "archivo.rechazado_tipo", "archivo", archivo.id, {"nombre": archivo.nombre_archivo})
        return {"archivo_id": archivo.id, "nuevas": 0, "duplicadas": 0, "advertencias": adv}
    if not res.tipo_detectado:
        adv.append("No se pudo confirmar el tipo por el encabezado del reporte; revisar.")
    if res.cuit_reporte and archivo.cuit and res.cuit_reporte != archivo.cuit:
        adv.append(f"El encabezado menciona el CUIT {res.cuit_reporte} (el profesional es {archivo.cuit}).")

    if res.domicilio:
        archivo.domicilio = res.domicilio
    if res.lugar_atencion and not archivo.lugar_atencion:
        archivo.lugar_atencion = res.lugar_atencion
    archivo.resumen_reporte = res.resumen if (res.resumen.get("codigos") or res.resumen.get("general")) else None
    descripciones = {k: v.get("_descripcion") for k, v in (res.resumen.get("codigos") or {}).items()}

    existentes = dict(db.execute(select(Practica.dedup_key, Practica.id).where(Practica.cuit == archivo.cuit,
                                                                              Practica.tipo == archivo.tipo)).all())
    ocurrencias: Counter = Counter()
    vinculadas: list[int] = []
    nuevas = dup = 0

    # 1) normalizar todas las filas; 2) ajustar al importe unitario del reporte; 3) guardar
    items = []
    for d in res.filas:
        c = normalizar_fila(d, archivo.tipo)
        notas = c.pop("_notas", [])
        c["total_fact"] = c["total"]
        items.append({"d": d, "c": c, "notas": notas})
    codigos = sorted({it["c"].get("codigo_original") for it in items if it["c"].get("codigo_original")})
    ajuste = ajustar_unitario(archivo.tipo, items, res.resumen,
                              tarifas_aprendidas(db, codigos) if archivo.tipo == "PRACTICAS_ESP" else {}, ocr=res.ocr)
    if ajuste["ajustadas"]:
        adv.append(f"Importe unitario: {ajuste['ajustadas']} práctica(s) ajustadas al valor unitario del reporte "
                   f"(el PDF imprimía importes cortados)" + (f"; {ajuste['aproximadas']} con división honorario/gasto "
                                                             f"aproximada" if ajuste["aproximadas"] else "") + ".")
    if ajuste["no_ajustables"]:
        adv.append("Importe unitario: no se pudieron ajustar " + ", ".join(ajuste["no_ajustables"][:10])
                   + (" y otras" if len(ajuste["no_ajustables"]) > 10 else "") + " (lo impreso no encaja con el unitario).")

    for it in items:
        d, campos, notas = it["d"], it["c"], it["notas"]
        if not campos.get("descripcion") and campos.get("codigo_original"):
            campos["descripcion"] = descripciones.get(campos["codigo_original"])
        base = (campos.get("rrn"), campos.get("cod_practica"), campos.get("fecha_prestacion"),
                campos.get("afiliado_numero"), campos.get("tipo_importe"))
        ocurrencias[base] += 1
        key = clave_dedup(archivo.tipo, archivo.cuit, campos, ocurrencias[base])
        if key in existentes:
            dup += 1
            if existentes[key]:
                vinculadas.append(existentes[key])
            continue
        # importe considerado = honorario + gasto; el Total Fact. del reporte queda como dato informativo
        campos["total"] = (campos["honorario"] or 0) + (campos["gasto"] or 0)
        crudo = {k: v for k, v in d.items() if not k.startswith("_")}
        crudo["_estrategia"] = d.get("_estrategia")
        crudo["_texto"] = d.get("_texto")
        crudo["_notas"] = notas
        p = Practica(tipo=archivo.tipo, periodo=archivo.periodo, estado=P_PENDIENTE, archivo_id=archivo.id,
                     profesional_id=archivo.profesional_id, cuit=archivo.cuit,
                     profesional_nombre=archivo.profesional_nombre, lugar_atencion=archivo.lugar_atencion,
                     domicilio=d.get("_domicilio") or archivo.domicilio or archivo.lugar_atencion,
                     datos_origen=crudo, dedup_key=key, version=1,
                     observaciones="; ".join(notas)[:2000] or None, **campos)
        db.add(p)
        versionar(db, p, "extraida", usuario, nueva=True)
        existentes[key] = p.id
        nuevas += 1

    archivo.vinculadas = sorted(set(vinculadas)) or None
    db.flush()
    archivo.criterio_honorario = "TOTAL_FACT" if archivo.tipo == "PRACTICAS_ESP" else None
    control = controlar_archivo(db, archivo)
    # La regla "honorario = Saldo" ya no se aplica sola: si la fila tiene anticipo, el saldo deja afuera ese anticipo y
    # el total deja de coincidir con el PDF. Queda como acción manual (Control de totales → Tomar honorarios de Saldo).
    if control["estado"] == "DIFERENCIA":
        adv.insert(0, "Control de totales: " + control["mensaje"] + ". Revisar antes de emitir.")
    elif control["estado"] == "SIN_TOTALES":
        adv.append("Control de totales: el reporte no trae totales legibles.")
    if not res.filas:
        adv.append("El reporte no tiene filas de detalle (¿sin prestaciones en el período?).")

    archivo.analizado, archivo.analizado_at, archivo.error_lectura = True, datetime.utcnow(), None
    archivo.filas, archivo.duplicadas, archivo.advertencias = len(res.filas), dup, adv
    auditar(db, usuario, "archivo.analizado", "archivo", archivo.id,
            {"nombre": archivo.nombre_archivo, "nuevas": nuevas, "duplicadas": dup})
    return {"archivo_id": archivo.id, "nombre": archivo.nombre_archivo, "nuevas": nuevas,
            "duplicadas": dup, "advertencias": adv, "control": control["estado"]}


# ── Análisis en segundo plano (no bloquea la pantalla; cada archivo se guarda por separado) ──
_lock = threading.Lock()
LATIDO_MAX_S = 300          # sin novedades en 5 min (el OCR avisa por página): el proceso murió


class _Progreso(dict):
    """Progreso de una tarea larga guardado en la tabla parametros (clave "progreso:<nombre>")."""

    def __init__(self, nombre: str, datos: dict):
        super().__init__(datos)
        self.nombre = nombre

    def guardar(self) -> None:
        from ..models import Parametro
        self["latido"] = datetime.utcnow().isoformat()
        self["pid"] = os.getpid()
        with session_scope() as db:
            p = db.get(Parametro, "progreso:" + self.nombre)
            if p is None:
                db.add(Parametro(clave="progreso:" + self.nombre, valor=dict(self)))
            else:
                p.valor = dict(self)


def _proceso_vivo(pid: int) -> bool:
    """¿Sigue trabajando el proceso que analiza? (un proceso muerto puede quedar como "zombi" hasta que se lo recoge)."""
    try:
        import multiprocessing
        multiprocessing.active_children()          # recoge los procesos hijos que ya terminaron
    except Exception:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except Exception:
        return True
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except Exception:
        return True


def _leer(nombre: str) -> dict:
    from ..models import Parametro
    with session_scope() as db:
        p = db.get(Parametro, "progreso:" + nombre)
        st = dict(p.valor) if p and p.valor else {"estado": "inactivo"}
    if st.get("estado") == "ejecutando":
        muerto = False
        vigilado = any(t.name.startswith("vigila-") and t.is_alive() for t in threading.enumerate())
        if st.get("pid") and st.get("pid") != os.getpid() and not vigilado:
            muerto = not _proceso_vivo(int(st["pid"]))
        viejo = st.get("latido") and \
            (datetime.utcnow() - datetime.fromisoformat(st["latido"])).total_seconds() > LATIDO_MAX_S
        if muerto or viejo:
            st["estado"] = "interrumpido"
    return st


class _Vista(dict):
    """Compatibilidad: _estado[tipo] lee/escribe el progreso guardado en la base."""

    def get(self, k, default=None):
        st = _leer(k)
        return default if st.get("estado") == "inactivo" else st

    def __getitem__(self, k):
        return _leer(k)


_estado = _Vista()


def _proceso(nombre: str, args: tuple) -> None:
    """Punto de entrada de un proceso aparte (no traba las pantallas mientras se leen PDF)."""
    import logging
    logging.basicConfig(level=logging.INFO)
    if os.getenv("SEROS_PRUEBA_PROCESO_FALLA"):     # solo para tests: simula un contenedor que corta el proceso
        os._exit(3)
    clave = args[0] if nombre == "analisis" else "REVISION"
    st = _Progreso(clave, _leer(clave))
    st["arranco"] = True
    st.guardar()                       # anota su pid: así la pantalla sabe que arrancó y si muere
    if nombre == "analisis":
        _correr(*args)
    else:
        _correr_revision(*args)


def _motivo_salida(codigo) -> str:
    if codigo in (-9, 137):
        return "el servidor cortó el proceso (falta de memoria)"
    if codigo in (-11, 139):
        return "el proceso falló al leer el PDF (error interno de la librería)"
    return f"el proceso terminó inesperadamente (código {codigo})"


def _lanzar(nombre: str, args: tuple) -> None:
    """Corre el análisis/revisión en un proceso aparte, vigilado hasta el final:
    • si no arranca (algunos contenedores no lo permiten), se corre en un hilo de la aplicación, como antes;
    • si muere a mitad de un reporte (p. ej. falta de memoria), ese reporte queda marcado como "no se pudo leer" con el
      motivo y el análisis SIGUE con los demás en un proceso nuevo. Un PDF problemático no frena al resto."""
    import logging
    import multiprocessing
    import time
    log = logging.getLogger("seros.analisis")
    clave = args[0] if nombre == "analisis" else "REVISION"
    ids = list(args[1] if nombre == "analisis" else args[0])
    usuario = args[2] if nombre == "analisis" else args[1]

    def armar(resto: list[int]) -> tuple:
        return (clave, resto, usuario) if nombre == "analisis" else (resto, usuario)

    def iniciar(resto: list[int]):
        try:
            p = multiprocessing.get_context("spawn").Process(target=_proceso, args=(nombre, armar(resto)),
                                                              daemon=True, name=f"seros-{nombre}")
            p.start()
            return p
        except Exception as e:
            log.exception("No se pudo iniciar el proceso de %s: %s", nombre, e)
            return None

    def en_hilo(resto: list[int]) -> None:
        st = _Progreso(clave, _leer(clave))
        st["modo"], st["arranco"] = "hilo", True
        st.guardar()
        (_correr if nombre == "analisis" else _correr_revision)(*armar(resto))

    def vigilar():
        resto = ids
        p = iniciar(resto)
        reinicios = 0
        while True:
            if p is None:
                return en_hilo(resto)
            arranco = False
            for _ in range(45):                        # ¿arrancó?
                time.sleep(1)
                if _leer_crudo(clave).get("arranco") or not p.is_alive():
                    arranco = _leer_crudo(clave).get("arranco")
                    break
            if not arranco and not p.is_alive():
                log.error("El proceso de %s no arrancó (%s). Se corre en un hilo de la aplicación.",
                          nombre, _motivo_salida(p.exitcode))
                return en_hilo(resto)
            while p.is_alive():                        # vigilancia hasta el final
                time.sleep(2)
            st = _Progreso(clave, _leer_crudo(clave))
            if st.get("estado") != "ejecutando":
                return                                 # terminó normalmente
            motivo = _motivo_salida(p.exitcode)
            actual = st.get("trabajando_id")
            log.error("El proceso de %s se cortó %s: %s", nombre,
                      f"leyendo el reporte {actual}" if actual else "", motivo)
            if actual and nombre == "analisis":
                _marcar_error(int(actual), Exception(f"Se cortó al leerlo: {motivo}. Podés reintentarlo solo."))
            if actual:
                st["errores"] = st.get("errores", 0) + 1
                st["hechos"] = st.get("hechos", 0) + 1
                st.setdefault("detalle", []).append({"archivo_id": actual, "nombre": st.get("trabajando"),
                                                     "nuevas": 0, "duplicadas": 0, "estado": "ERROR",
                                                     "advertencias": [f"Se cortó al leerlo: {motivo}"],
                                                     "control": "ERROR", "error": motivo})
            hechos_ids = set(int(x) for x in st.get("hechos_ids", []))
            if actual:
                hechos_ids.add(int(actual))
            resto = [i for i in resto if i not in hechos_ids]
            st["trabajando"], st["trabajando_id"], st["arranco"] = None, None, False
            if not resto or reinicios >= 20:
                st["estado"], st["fin"] = "finalizado", datetime.utcnow().isoformat()
                st.guardar()
                return
            st.guardar()
            reinicios += 1
            p = iniciar(resto)                         # sigue con los demás

    threading.Thread(target=vigilar, daemon=True, name=f"vigila-{nombre}").start()


def _leer_crudo(nombre: str) -> dict:
    """Progreso tal cual está guardado (sin la detección de proceso muerto)."""
    from ..models import Parametro
    with session_scope() as db:
        p = db.get(Parametro, "progreso:" + nombre)
        return dict(p.valor) if p and p.valor else {"estado": "inactivo"}


def estado_analisis(tipo: str) -> dict:
    return _leer(tipo)


def _ids_a_analizar(db: Session, tipo: str, periodo: str | None, forzar: bool,
                    archivo_ids: list[int] | None) -> list[int]:
    q = select(Archivo.id).where(Archivo.tipo == tipo)
    if archivo_ids:
        q = q.where(Archivo.id.in_(archivo_ids))
    else:
        if periodo:
            q = q.where(Archivo.periodo == periodo)
        if not forzar:
            q = q.where(Archivo.analizado.is_(False))
    return list(db.scalars(q.order_by(Archivo.id)))


def _marcar_error(aid: int, err: Exception) -> str:
    msg = (str(err).strip().splitlines() or [type(err).__name__])[0][:500] or type(err).__name__
    with session_scope() as db:
        a = db.get(Archivo, aid)
        a.analizado, a.analizado_at, a.filas, a.duplicadas = True, datetime.utcnow(), 0, 0
        a.error_lectura, a.control_estado, a.control_fallas = msg, "ERROR", 0
        a.advertencias = [f"No se pudo leer el PDF: {msg}"]
    return msg


def _avisar_ocr(st: "_Progreso", nombre: str | None):
    from . import parser_pdf

    def aviso(n, total):
        st["trabajando"] = (f"{nombre or 'Reporte'}: PDF sin texto, preparando OCR de {total} página(s)…" if n == 0
                            else f"{nombre or 'Reporte'}: leyendo por OCR, página {n} de {total}")
        st.guardar()
    parser_pdf.AVANCE_OCR = aviso


def _correr(tipo: str, ids: list[int], usuario: str | None) -> None:
    st = _Progreso(tipo, _leer(tipo))
    for aid in ids:
        nombre = None
        try:
            with session_scope() as db:
                a = db.get(Archivo, aid)
                nombre = a.nombre_archivo
                st["trabajando"], st["trabajando_id"] = nombre, aid
                st.guardar()
                _avisar_ocr(st, nombre)
                if os.getenv("SEROS_PRUEBA_MATAR_EN") and os.getenv("SEROS_PRUEBA_MATAR_EN") in (nombre or ""):
                    import signal                        # solo para tests: simula que el servidor corta el proceso
                    os.kill(os.getpid(), signal.SIGKILL)
                r = analizar_archivo(db, a, usuario)
            st["nuevas"] += r["nuevas"]
            st["duplicadas"] += r["duplicadas"]
            if r.get("control") == "DIFERENCIA":
                st["con_diferencias"] += 1
            if r["advertencias"]:
                st["detalle"].append(r)
        except Exception as e:  # un PDF dañado no frena el resto
            msg = _marcar_error(aid, e)
            st["errores"] += 1
            st["detalle"].append({"archivo_id": aid, "nombre": nombre, "nuevas": 0, "duplicadas": 0,
                                  "advertencias": [f"No se pudo leer: {msg}"], "control": "ERROR"})
        st["hechos"] += 1
        st["hechos_ids"] = (st.get("hechos_ids") or []) + [aid]
        st["trabajando_id"] = None
        st["detalle"] = st["detalle"][-300:]
        st.guardar()
    st["estado"], st["fin"], st["trabajando"] = "finalizado", datetime.utcnow().isoformat(), None
    st.guardar()
    try:
        with session_scope() as db:
            auditar(db, usuario, "practicas.analizar", "tipo", tipo,
                    {k: st[k] for k in ("total", "nuevas", "duplicadas", "errores", "con_diferencias")})
    except Exception:
        pass


def iniciar_analisis(tipo: str, periodo: str | None, usuario: str | None, forzar: bool = False,
                     archivo_ids: list[int] | None = None, esperar: bool = False) -> dict:
    with _lock:
        actual = _leer(tipo)
        if actual.get("estado") == "ejecutando":
            return actual
        with session_scope() as db:
            ids = _ids_a_analizar(db, tipo, periodo, forzar, archivo_ids)
        _Progreso(tipo, {"estado": "ejecutando", "tipo": tipo, "total": len(ids), "hechos": 0, "nuevas": 0,
                         "duplicadas": 0, "errores": 0, "con_diferencias": 0, "detalle": [],
                         "inicio": datetime.utcnow().isoformat(), "fin": None}).guardar()
    if esperar or not ids:
        _correr(tipo, ids, usuario)
    else:
        _lanzar("analisis", (tipo, ids, usuario))
    return estado_analisis(tipo)


# ── Revisión de reportes ya cargados (sin duplicar prácticas) ────────────────
NOTA_SOBRANTE = "No figura al releer el reporte: revisar"


def reajustar_archivo(db: Session, archivo: Archivo, usuario: str | None) -> dict:
    """Relee el PDF con el lector y los controles actuales y pone al día lo ya guardado de ese reporte:
    corrige importes, agrega líneas que falten, marca las que sobren (sin borrarlas) y vuelve a controlar.
    Las prácticas emitidas o eliminadas no se modifican."""
    from ..models import P_ELIMINADA, P_EMITIDA
    res = _leer_archivo(archivo)
    _identificar_archivo(db, archivo, res)
    if res.tipo_detectado and {"PRACTICAS": "PRACTICAS_ESP"}.get(res.tipo_detectado, res.tipo_detectado) != archivo.tipo:
        # reporte de otro tipo (se rechazó al analizar para no mezclar): no se carga tampoco al revisar
        return {"actualizadas": 0, "agregadas": 0, "sin_cambios": 0, "protegidas": 0, "sobrantes": 0, "cambiadas": 0,
                "protegidas_emitidas": 0, "aproximadas": 0, "no_ajustables": [], "estado": "TIPO_DISTINTO"}
    items = []
    for d in res.filas:
        c = normalizar_fila(d, archivo.tipo)
        notas = c.pop("_notas", [])
        c["total_fact"] = c["total"]
        items.append({"d": d, "c": c, "notas": notas})
    codigos = sorted({it["c"].get("codigo_original") for it in items if it["c"].get("codigo_original")})
    st = ajustar_unitario(archivo.tipo, items, res.resumen,
                          tarifas_aprendidas(db, codigos) if archivo.tipo == "PRACTICAS_ESP" else {}, ocr=res.ocr)
    if res.resumen.get("codigos") or res.resumen.get("general"):
        archivo.resumen_reporte = res.resumen      # resumen releído (unitario, totales cortados)
    if res.domicilio:
        archivo.domicilio = res.domicilio
    descripciones = {k: v.get("_descripcion") for k, v in (res.resumen.get("codigos") or {}).items()}

    propias = list(db.scalars(select(Practica).where(Practica.archivo_id == archivo.id).order_by(Practica.id)))
    por_clave = {p.dedup_key: p for p in propias}
    # respaldo para prácticas guardadas con una versión anterior del lector (otra clave)
    por_rasgos: dict[tuple, list] = {}
    for p in propias:
        por_rasgos.setdefault((p.rrn, p.codigo_original, (p.tipo_importe or "")), []).append(p)
    ajenas = dict(db.execute(select(Practica.dedup_key, Practica.id).where(
        Practica.cuit == archivo.cuit, Practica.tipo == archivo.tipo,
        or_(Practica.archivo_id.is_(None), Practica.archivo_id != archivo.id))).all())

    usadas: set[int] = set()
    codigos_del_pdf = {it["c"].get("codigo_original") for it in items}
    from ..models import PracticaVersion
    editadas_a_mano = set(db.scalars(select(PracticaVersion.practica_id).where(
        PracticaVersion.practica_id.in_([p.id for p in propias] or [0]),
        or_(PracticaVersion.accion.like("edicion%"), PracticaVersion.accion.like("restaurada%")))))
    vinculadas = set(int(x) for x in (archivo.vinculadas or []))
    ocurrencias: Counter = Counter()
    r = {"actualizadas": 0, "agregadas": 0, "sin_cambios": 0, "protegidas": 0, "sobrantes": 0}
    for it in items:
        c = it["c"]
        if not c.get("descripcion") and c.get("codigo_original"):
            c["descripcion"] = descripciones.get(c["codigo_original"])
        base = (c.get("rrn"), c.get("cod_practica"), c.get("fecha_prestacion"), c.get("afiliado_numero"),
                c.get("tipo_importe"))
        ocurrencias[base] += 1
        key = clave_dedup(archivo.tipo, archivo.cuit, c, ocurrencias[base])
        p = por_clave.get(key)
        respaldo = False
        if p is None or p.id in usadas:
            p, respaldo = None, True
            cand = [x for x in por_rasgos.get((c.get("rrn"), c.get("codigo_original"), c.get("tipo_importe") or ""), [])
                    if x.id not in usadas]
            if not cand and c.get("rrn"):
                # guardada mal leída (p. ej. sin código): se reconoce por RRN si es la única libre con ese RRN
                cand = [x for x in propias if x.rrn == c.get("rrn") and x.id not in usadas
                        and (x.tipo_importe or "") == (c.get("tipo_importe") or "")
                        and x.codigo_original not in codigos_del_pdf]
                cand = cand if len(cand) == 1 else []
            p = cand[0] if cand else None
        if p is None:
            if key in ajenas:                       # ya cargada desde otro reporte (otra credencial)
                vinculadas.add(ajenas[key])
                continue
            campos = dict(c)
            campos["total"] = (campos["honorario"] or 0) + (campos["gasto"] or 0)
            crudo = {k: v for k, v in it["d"].items() if not k.startswith("_")}
            crudo.update(_estrategia=it["d"].get("_estrategia"), _texto=it["d"].get("_texto"), _notas=it["notas"])
            nueva = Practica(tipo=archivo.tipo, periodo=archivo.periodo, estado=P_PENDIENTE, archivo_id=archivo.id,
                             profesional_id=archivo.profesional_id, cuit=archivo.cuit,
                             profesional_nombre=archivo.profesional_nombre, lugar_atencion=archivo.lugar_atencion,
                             domicilio=it["d"].get("_domicilio") or archivo.domicilio or archivo.lugar_atencion,
                             datos_origen=crudo, dedup_key=key, version=1,
                             observaciones=("; ".join(it["notas"] + ["Agregada al revisar el reporte"]))[:2000],
                             **campos)
            db.add(nueva)
            versionar(db, nueva, "agregada_en_revision", usuario, nueva=True)
            usadas.add(nueva.id)
            r["agregadas"] += 1
            continue
        usadas.add(p.id)
        nuevos = {"honorario": c["honorario"], "gasto": c["gasto"], "total_fact": c["total_fact"],
                  "saldo": c["saldo"], "anticipo": c["anticipo"]}
        if respaldo or p.id not in editadas_a_mano:
            # la identificación también sale del PDF (corrige lecturas viejas: cantidad 130, nombre con el domicilio,
            # descripción con el CUIT...), salvo que alguien la haya editado a mano: eso se respeta
            nuevos.update({k: c.get(k) for k in ("codigo_original", "cod_practica", "descripcion", "cantidad",
                                                 "afiliado_numero", "afiliado_denominacion", "fecha_prestacion",
                                                 "tipo_importe")})
            if not nuevos["descripcion"]:
                nuevos.pop("descripcion")
        if all(getattr(p, k) == v for k, v in nuevos.items()) and p.dedup_key == key:
            r["sin_cambios"] += 1
            continue
        if p.estado in (P_EMITIDA, P_ELIMINADA):
            r["protegidas"] += 1
            continue
        for k, v in nuevos.items():
            setattr(p, k, v)
        p.total = (p.honorario or 0) + (p.gasto or 0)
        if key not in por_clave:
            p.dedup_key = key                      # clave al día con el lector actual
        notas = [n for n in it["notas"]] or [x for x in (p.observaciones or "").split("; ")
                                             if x and x != NOTA_SOBRANTE and not x.startswith("Ajustado al importe")]
        p.observaciones = "; ".join(notas)[:2000] or None
        versionar(db, p, "revision", usuario)
        r["actualizadas"] += 1

    for p in propias:                              # guardadas que el PDF ya no muestra: se marcan, no se borran
        if p.id not in usadas and p.estado not in (P_EMITIDA, P_ELIMINADA):
            r["sobrantes"] += 1
            if NOTA_SOBRANTE not in (p.observaciones or ""):
                p.observaciones = "; ".join(x for x in ((p.observaciones or ""), NOTA_SOBRANTE) if x)[:2000]
                versionar(db, p, "marcada_sobrante", usuario)
    archivo.vinculadas = sorted(vinculadas) or None
    archivo.filas = len(res.filas)
    archivo.analizado, archivo.error_lectura = True, None
    if archivo.tipo == "PRACTICAS_ESP":
        archivo.criterio_honorario = "TOTAL_FACT"
    db.flush()
    estado = controlar_archivo(db, archivo)["estado"]
    auditar(db, usuario, "archivo.revision", "archivo", archivo.id,
            {**r, "aproximadas": st["aproximadas"], "estado": estado})
    return {**r, "cambiadas": r["actualizadas"] + r["agregadas"], "protegidas_emitidas": r["protegidas"],
            "aproximadas": st["aproximadas"], "no_ajustables": st["no_ajustables"], "estado": estado}


# ── Revisión masiva en segundo plano ────────────────────────────────────────
def estado_revision() -> dict:
    return _leer("REVISION")


def _correr_revision(ids: list[int], usuario: str | None) -> None:
    st = _Progreso("REVISION", _leer("REVISION"))
    for aid in ids:
        nombre = None
        try:
            with session_scope() as db:
                a = db.get(Archivo, aid)
                nombre = a.nombre_archivo
                antes = a.control_estado
                st["trabajando"], st["trabajando_id"] = nombre, aid
                st.guardar()
                _avisar_ocr(st, nombre)
                if not a.analizado or a.control_estado == "ERROR":
                    r = analizar_archivo(db, a, usuario)
                    r = {"agregadas": r["nuevas"], "actualizadas": 0, "protegidas": 0, "sobrantes": 0,
                         "estado": a.control_estado}
                else:
                    r = reajustar_archivo(db, a, usuario)
            for k in ("actualizadas", "agregadas", "protegidas", "sobrantes"):
                st[k] += r.get(k, 0)
            ok = r["estado"] in ("OK", "OK_PARCIAL")
            st["coinciden" if ok else "con_diferencia" if r["estado"] == "DIFERENCIA" else "otros"] += 1
            if ok and antes == "DIFERENCIA":
                st["corregidos"] += 1
            if r["estado"] == "DIFERENCIA" or r.get("sobrantes"):
                st["detalle"].append({"archivo_id": aid, "nombre": nombre, "estado": r["estado"],
                                      "sobrantes": r.get("sobrantes", 0)})
        except Exception as e:
            st["errores"] += 1
            st["detalle"].append({"archivo_id": aid, "nombre": nombre, "estado": "ERROR",
                                  "error": (str(e).strip().splitlines() or [type(e).__name__])[0][:300]})
        st["hechos"] += 1
        st["hechos_ids"] = (st.get("hechos_ids") or []) + [aid]
        st["trabajando_id"] = None
        st["detalle"] = st["detalle"][-300:]
        st.guardar()
    st["estado"], st["fin"], st["trabajando"] = "finalizado", datetime.utcnow().isoformat(), None
    st.guardar()
    try:
        with session_scope() as db:
            auditar(db, usuario, "control.revision_masiva", None, None,
                    {k: st[k] for k in ("total", "actualizadas", "agregadas", "protegidas", "sobrantes",
                                        "coinciden", "con_diferencia", "corregidos", "errores")})
    except Exception:
        pass


def iniciar_revision(periodo: str | None, tipo: str | None, usuario: str | None, esperar: bool = False) -> dict:
    with _lock:
        actual = _leer("REVISION")
        if actual.get("estado") == "ejecutando":
            return actual
        with session_scope() as db:
            q = select(Archivo.id)
            if periodo:
                q = q.where(Archivo.periodo == periodo)
            if tipo:
                q = q.where(Archivo.tipo == tipo)
            ids = list(db.scalars(q.order_by(Archivo.id)))
        _Progreso("REVISION", {"estado": "ejecutando", "periodo": periodo, "total": len(ids), "hechos": 0,
                               "actualizadas": 0, "agregadas": 0, "protegidas": 0, "sobrantes": 0, "coinciden": 0,
                               "con_diferencia": 0, "otros": 0, "corregidos": 0, "errores": 0, "detalle": [],
                               "inicio": datetime.utcnow().isoformat(), "fin": None}).guardar()
    if esperar or not ids:
        _correr_revision(ids, usuario)
    else:
        _lanzar("revision", (ids, usuario))
    return estado_revision()



def recalcular_claves(db: Session) -> int:
    """Rehace la clave anti-duplicados de TODAS las prácticas (cualquier estado) con la regla vigente.
    Es un dato interno: no cambia importes, códigos ni estados."""
    from collections import Counter
    filas = list(db.scalars(select(Practica).order_by(Practica.archivo_id, Practica.id)))
    ocurr: Counter = Counter()
    nuevas: dict[int, str] = {}
    for p in filas:
        campos = {"rrn": p.rrn, "codigo_original": p.codigo_original, "cod_practica": p.cod_practica,
                  "fecha_prestacion": p.fecha_prestacion, "afiliado_numero": p.afiliado_numero,
                  "tipo_importe": p.tipo_importe, "total": p.total_fact or p.total}
        base = (p.archivo_id, p.rrn, p.codigo_original, p.fecha_prestacion, p.afiliado_numero, p.tipo_importe)
        ocurr[base] += 1
        nuevas[p.id] = clave_dedup(p.tipo, p.cuit, campos, ocurr[base])
    usadas: set[str] = set()
    cambiadas = 0
    for p in filas:
        k = nuevas[p.id]
        if k in usadas:            # dos prácticas iguales en distintos reportes: la segunda conserva su clave
            continue
        usadas.add(k)
        if p.dedup_key != k:
            p.dedup_key = "tmp-" + str(p.id)
            cambiadas += 1
    db.flush()
    for p in filas:
        if p.dedup_key == "tmp-" + str(p.id):
            p.dedup_key = nuevas[p.id]
    db.flush()
    return cambiadas


def migrar_claves_una_vez() -> None:
    """Al arrancar una versión nueva: claves anti-duplicados con el código original (una sola vez)."""
    import logging
    from ..models import Parametro
    try:
        with session_scope() as db:
            if db.get(Parametro, "migracion:claves_codigo_original"):
                return
            n = recalcular_claves(db)
            db.add(Parametro(clave="migracion:claves_codigo_original", valor={"cambiadas": n,
                                                                             "fecha": datetime.utcnow().isoformat()}))
        logging.getLogger("seros").info("Claves anti-duplicados actualizadas: %s", n)
    except Exception:
        logging.getLogger("seros").exception("No se pudieron actualizar las claves anti-duplicados")
