"""Worker del bot. Corre en un hilo propio con su event loop.

  • Estado 100 % en la base: si el contenedor se reinicia, el job sigue desde la próxima tarea pendiente.
  • Un solo job a la vez (una sola IP → una sola sesión de navegador).
  • Tareas agrupadas por credencial (problema 1): todos los CUIT de un mismo usuario de Conexia seguidos.
  • Credencial inválida → se omiten sus demás tareas (evita logins fallidos repetidos, que bloquean IP).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import threading
import traceback
from datetime import datetime, timedelta

from sqlalchemy import select, update

from ..config import settings
from ..db import session_scope
from ..models import ETIQUETA_TIPO, Archivo, Credencial, Job, JobLog, JobTarea, Parametro
from ..periodo import mes_anio
from ..security import descifrar
from .throttle import Throttle

log = logging.getLogger("seros.worker")
ACTIVOS = ("pendiente", "ejecutando")


def jlog(job_id: int, msg: str, nivel: str = "INFO") -> None:
    log.info("[job %s] %s", job_id, msg)
    try:
        with session_scope() as db:
            db.add(JobLog(job_id=job_id, nivel=nivel, mensaje=msg[:2000]))
    except Exception:
        pass


def nombre_archivo(profesional: str, tipo: str, lugar: str | None, formato: str, varios_lugares: bool,
                   etiqueta: str | None = None) -> str:
    base = re.sub(r'[\\/:*?"<>|\r\n\t]', "", profesional or "SIN NOMBRE").strip()
    if varios_lugares and lugar:
        base += " - " + re.sub(r"\[.*?\]", "", re.sub(r'[\\/:*?"<>|]', "", lugar)).strip()[:40]
    return f"{base} ({etiqueta or ETIQUETA_TIPO[tipo]}).{formato}"


def recuperar_interrumpidos() -> None:
    """Al arrancar: lo que quedó 'ejecutando' vuelve a la cola para continuar donde se dejó."""
    with session_scope() as db:
        ids = list(db.scalars(select(Job.id).where(Job.estado == "ejecutando")))
        db.execute(update(JobTarea).where(JobTarea.estado == "ejecutando").values(estado="pendiente"))
        db.execute(update(Job).where(Job.estado == "ejecutando").values(estado="pendiente"))
    for i in ids:
        jlog(i, "Reinicio del servidor: el job continúa desde la última tarea pendiente.", "WARN")


class Worker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="seros-worker")
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        try:
            recuperar_interrumpidos()
        except Exception:
            log.exception("No se pudieron recuperar jobs")
        asyncio.run(self._loop())

    async def _loop(self):
        while not self._stop.is_set():
            job_id = None
            try:
                with session_scope() as db:
                    job_id = db.scalar(select(Job.id).where(Job.estado == "pendiente").order_by(Job.id).limit(1))
                if job_id:
                    await self._ejecutar(job_id)
                else:
                    await asyncio.sleep(3)
            except Exception as e:
                log.exception("Error en el worker")
                if job_id:
                    jlog(job_id, f"Error general: {e}", "ERROR")
                    with session_scope() as db:
                        j = db.get(Job, job_id)
                        if j and j.estado == "ejecutando":
                            j.estado, j.mensaje = "error", str(e)[:500]
                await asyncio.sleep(5)

    # ── control ──────────────────────────────────────────────────────────────
    def _estado(self, job_id: int) -> str:
        with session_scope() as db:
            j = db.get(Job, job_id)
            if j:
                j.heartbeat = datetime.utcnow()
                return j.estado
        return "cancelado"

    async def _debe_parar(self, job_id: int) -> bool:
        return self._stop.is_set() or self._estado(job_id) in ("pausado", "cancelado")

    async def _ejecutar(self, job_id: int) -> None:
        from playwright.async_api import async_playwright

        from . import navegador as nav

        with session_scope() as db:
            job = db.get(Job, job_id)
            job.estado, job.mensaje = "ejecutando", None
            job.started_at = job.started_at or datetime.utcnow()
            tipo, periodo = job.tipo, job.periodo
            p = db.get(Parametro, "bot.throttle")
            params = (p.valor if p else {}) | (job.params or {}).get("throttle", {})
        mes, anio = mes_anio(periodo)
        jlog(job_id, f"Inicio {ETIQUETA_TIPO[tipo]} — período {mes} {anio}")
        throttle = Throttle(params, lambda m: jlog(job_id, m), lambda: self._debe_parar(job_id))
        grupo_anterior = None
        procesadas = 0

        async with async_playwright() as pw:
            browser = ctx = None

            async def abrir():
                nonlocal browser, ctx
                if browser:
                    try:
                        await browser.close()
                    except Exception:
                        pass
                browser = await pw.chromium.launch(headless=settings.headless, args=[
                    "--no-sandbox", "--disable-blink-features=AutomationControlled", "--disable-dev-shm-usage",
                    "--disable-gpu", "--disable-extensions", "--no-first-run"])
                ctx = await browser.new_context(
                    viewport={"width": 1280, "height": 800}, locale="es-AR",
                    timezone_id="America/Argentina/Buenos_Aires", accept_downloads=True, ignore_https_errors=True,
                    user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"))

            await abrir()
            try:
                while True:
                    if await self._debe_parar(job_id):
                        jlog(job_id, "Job detenido por el usuario; el avance quedó guardado.")
                        return
                    with session_scope() as db:
                        t = db.scalar(select(JobTarea).where(JobTarea.job_id == job_id,
                                                             JobTarea.estado == "pendiente")
                                      .order_by(JobTarea.orden).limit(1))
                        if t is None:
                            break
                        t.estado, t.intentos = "ejecutando", t.intentos + 1
                        tarea = {"id": t.id, "grupo": t.grupo, "cuit": t.cuit, "nombre": t.profesional_nombre,
                                 "cred_id": t.credencial_id, "prof_id": t.profesional_id, "intentos": t.intentos}
                        cred = db.get(Credencial, t.credencial_id) if t.credencial_id else None
                        usuario = cred.usuario_conexia if cred else None
                        clave = descifrar(cred.clave_cifrada) if cred and cred.clave_cifrada else None

                    if grupo_anterior is not None:
                        esperar = throttle.entre_credenciales if tarea["grupo"] != grupo_anterior else throttle.entre_cuits
                        if await esperar():
                            self._devolver(tarea["id"])
                            continue
                    grupo_anterior = tarea["grupo"]
                    if procesadas and procesadas % int(throttle.p["reiniciar_navegador_cada"]) == 0:
                        await abrir()
                    procesadas += 1

                    if not usuario or not clave:
                        self._cerrar_tarea(tarea["id"], "omitida", "Credencial sin clave cargada")
                        continue
                    jlog(job_id, f"[{tarea['grupo']}] {tarea['nombre']} · CUIT {tarea['cuit']}")
                    try:
                        descargas = await asyncio.wait_for(
                            nav.procesar_cuit(ctx, settings.conexia_url, usuario, clave, tarea["cuit"], tipo,
                                              mes, anio, lambda m: jlog(job_id, "   " + m),
                                              throttle.antes_de_login),
                            timeout=float(throttle.p["timeout_por_cuit"]))
                        n = self._guardar(job_id, tarea, tipo, periodo, usuario, descargas)
                        self._cerrar_tarea(tarea["id"], "ok" if n else "sin_datos",
                                           f"{n} archivo(s)" if n else "Sin reporte para el período", n)
                        self._credencial_ok(tarea["cred_id"])
                        throttle.exito()
                    except nav.CredencialInvalida as e:
                        self._credencial_invalida(job_id, tarea, str(e))
                        throttle.exito()
                    except nav.PrestadorNoEncontrado as e:
                        self._cerrar_tarea(tarea["id"], "error", str(e))
                        throttle.exito()
                    except nav.Interrumpido:
                        self._devolver(tarea["id"])
                    except Exception as e:
                        msg = ("Tiempo máximo por CUIT superado" if isinstance(e, asyncio.TimeoutError)
                               else (str(e).strip().splitlines() or [type(e).__name__])[0])
                        throttle.registrar_error()
                        reintentar = tarea["intentos"] <= int(throttle.p["reintentos_por_cuit"])
                        self._cerrar_tarea(tarea["id"], "pendiente" if reintentar else "error", msg[:500])
                        jlog(job_id, f"   Error: {msg}" + (" — se reintentará" if reintentar else ""), "ERROR")
                        log.debug(traceback.format_exc())
                        await abrir()
                        if throttle.demasiados_errores:
                            with session_scope() as db:
                                j = db.get(Job, job_id)
                                j.estado = "pausado"
                                j.mensaje = ("Pausado automáticamente: demasiados errores seguidos (posible bloqueo "
                                             "de IP o Conexia caído). Reanudá más tarde.")
                            jlog(job_id, "Pausa automática por errores consecutivos.", "WARN")
                            return
                        if await throttle.por_error():
                            continue

                with session_scope() as db:
                    j = db.get(Job, job_id)
                    j.estado, j.finished_at = "finalizado", datetime.utcnow()
                jlog(job_id, "Job finalizado.")
            finally:
                try:
                    await browser.close()
                except Exception:
                    pass

    # ── persistencia de resultados ──────────────────────────────────────────
    def _guardar(self, job_id, tarea, tipo, periodo, usuario, descargas) -> int:
        n = 0
        varios = len({d.lugar for d in descargas}) > 1
        with session_scope() as db:
            for d in descargas:
                sha = hashlib.sha256(d.contenido).hexdigest()
                if db.scalar(select(Archivo.id).where(Archivo.sha256 == sha)):
                    jlog(job_id, "   Archivo idéntico ya descargado antes: se omite (duplicado).")
                    continue
                db.add(Archivo(job_id=job_id, tipo=tipo, periodo=periodo, profesional_id=tarea["prof_id"],
                               cuit=tarea["cuit"], profesional_nombre=tarea["nombre"], usuario_conexia=usuario,
                               lugar_atencion=d.lugar,
                               nombre_archivo=nombre_archivo(tarea["nombre"], tipo, d.lugar, d.formato, varios,
                                                             d.etiqueta or None),
                               formato=d.formato, contenido=d.contenido, sha256=sha, tamanio=len(d.contenido),
                               origen="bot"))
                n += 1
        return n

    def _cerrar_tarea(self, tarea_id: int, estado: str, msg: str | None = None, archivos: int = 0) -> None:
        with session_scope() as db:
            t = db.get(JobTarea, tarea_id)
            t.estado, t.mensaje = estado, msg
            t.archivos = (t.archivos or 0) + archivos

    def _devolver(self, tarea_id: int) -> None:
        with session_scope() as db:
            t = db.get(JobTarea, tarea_id)
            if t and t.estado == "ejecutando":
                t.estado = "pendiente"
                t.intentos = max(0, t.intentos - 1)

    def _credencial_ok(self, cred_id) -> None:
        if not cred_id:
            return
        with session_scope() as db:
            c = db.get(Credencial, cred_id)
            if c:
                c.ultimo_login_ok, c.ultimo_error = datetime.utcnow(), None
                if c.estado == "invalida":
                    c.estado = "ok"

    def _credencial_invalida(self, job_id, tarea, msg) -> None:
        with session_scope() as db:
            c = db.get(Credencial, tarea["cred_id"])
            if c:
                c.estado, c.ultimo_error = "invalida", msg
            t = db.get(JobTarea, tarea["id"])
            t.estado, t.mensaje = "error", "Credencial inválida"
            otras = db.scalars(select(JobTarea).where(JobTarea.job_id == job_id, JobTarea.estado == "pendiente",
                                                      JobTarea.credencial_id == tarea["cred_id"])).all()
            for o in otras:
                o.estado, o.mensaje = "omitida", "Credencial inválida (se evita reintentar para no bloquear la IP)"
        jlog(job_id, f"   Credencial {tarea['grupo']} inválida: se omiten {len(otras)} tarea(s) más.", "WARN")


_proceso_bot = None


def _main_bot() -> None:
    """Proceso aparte para el bot: Playwright y la descarga no le quitan tiempo a las pantallas."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s %(message)s")
    w = Worker()
    w.run()


_hilo_bot: Worker | None = None


def iniciar_worker() -> None:
    """El bot corre en un proceso aparte; si ese proceso muere al arrancar, se usa un hilo (como antes)."""
    global _proceso_bot
    import multiprocessing
    import time
    if worker_vivo():
        return
    try:
        _proceso_bot = multiprocessing.get_context("spawn").Process(target=_main_bot, daemon=True, name="seros-bot")
        _proceso_bot.start()
    except Exception as e:
        log.exception("No se pudo iniciar el proceso del bot: %s", e)
        _proceso_bot = None

    def vigilar():
        global _hilo_bot
        time.sleep(30)
        if _proceso_bot is not None and _proceso_bot.is_alive():
            return
        log.error("El proceso del bot no quedó corriendo (código %s). Se usa un hilo de la aplicación.",
                  _proceso_bot.exitcode if _proceso_bot else None)
        _hilo_bot = Worker()
        _hilo_bot.start()
    threading.Thread(target=vigilar, daemon=True, name="vigila-bot").start()


def detener_worker() -> None:
    if _proceso_bot and _proceso_bot.is_alive():
        _proceso_bot.terminate()
    if _hilo_bot:
        _hilo_bot.stop()


def worker_vivo() -> bool:
    return bool((_proceso_bot and _proceso_bot.is_alive()) or (_hilo_bot and _hilo_bot.is_alive()))


def heartbeat_viejo(j: Job) -> bool:
    return bool(j.heartbeat and datetime.utcnow() - j.heartbeat > timedelta(minutes=5))
