"""Navegación en Conexia SEROS (WebPrestador) con Playwright.

Conserva las técnicas que ya funcionaban en el bot anterior (frameset, búsqueda en frames reales +
iframes, Confirmar por JS, lectura de descargas en pestañas paralelas) y cambia:
  • Rutas separadas por tipo: Ambulatorio NUNCA entra a Prácticas Esp. y viceversa (problema 2).
  • Selección de prestador estricta por CUIT (antes caía a "primer nombre", riesgo de mezclar médicos).
  • Devuelve bytes: no escribe en disco; el worker lo guarda en la base.
"""
from __future__ import annotations

import asyncio
import io
import random
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from playwright.async_api import Page
from playwright.async_api import TimeoutError as PwTimeout

from ..models import AMBULATORIO, PRACTICAS_ESP

T = 25_000

RUTAS = {
    AMBULATORIO: {
        "hrefs": ["menuReporteTotWebFactuPres.do"],
        "secciones": ["Ambulatorio", "Reportes"],
        "textos": ["Reporte Facturación", "Reporte de Facturación", "Facturación"],
        "excluir_href": ["Radiologia", "Especialista"],
    },
    PRACTICAS_ESP: {  # sección "Prácticas Esp."
        "hrefs": ["menuReporteTotWebFactuEspecialista.do"],
        "secciones": ["Prácticas Esp.", "Prácticas Esp"],
        "textos": [],
        "excluir_href": ["Radiologia", "FactuPres"],
    },
    "PRACTICAS_SECCION": {  # sección "Prácticas" (WASSERMANN, BORELLI...): mismo circuito de prácticas
        "hrefs": ["menuReporteTotWebFactuRadiologia.do"],
        "secciones": ["Prácticas"],          # text-is: no confunde con "Solicitud de Prácticas" ni "Prácticas Esp."
        "textos": [],
        "excluir_href": ["Especialista", "FactuPres"],
    },
}
# "Iniciar Prácticas" baja los dos reportes de prácticas que tenga el profesional; nunca el de Ambulatorio
SUBREPORTES = {AMBULATORIO: [(AMBULATORIO, "Ambulatorio")],
               PRACTICAS_ESP: [(PRACTICAS_ESP, "Prácticas Esp"), ("PRACTICAS_SECCION", "Prácticas")]}


class CredencialInvalida(Exception):
    pass


class PrestadorNoEncontrado(Exception):
    pass


class LoginFallido(Exception):
    pass


class Interrumpido(Exception):
    """El usuario pausó/canceló mientras se esperaba para loguear."""


@dataclass
class Descarga:
    lugar: str | None
    contenido: bytes
    formato: str  # pdf | html
    etiqueta: str = ""   # "Ambulatorio" | "Prácticas Esp" | "Prácticas"


async def pausa(a=0.8, b=2.0):
    await asyncio.sleep(random.uniform(a, b))


def contextos(page: Page):
    return [page] + [page.frame_locator("iframe").nth(i) for i in range(3)]


async def _texto_frames(page: Page) -> str:
    txt = ""
    for fr in page.frames:
        try:
            if fr.url in ("about:blank", ""):
                continue
            t = (await fr.locator("body").inner_text(timeout=3_000)).lower()
            txt += " " + t
        except Exception:
            pass
    if not txt.strip():
        for ctx in contextos(page):
            try:
                txt += " " + (await ctx.locator("body").inner_text(timeout=2_000)).lower()
                break
            except Exception:
                pass
    return txt


async def que_veo(page: Page) -> str:
    try:
        url = page.url.lower()
        txt = await _texto_frames(page)
        if any(e in txt for e in ("sesión expirada", "session expired")):
            return "error"
        if "inválido" in txt or "invalido" in txt or "clave es inv" in txt or "incorrect" in txt:
            return "error_credenciales"
        if ("exportar" in txt and "consultar" in txt) or "seleccione el periodo" in txt:
            return "facturacion"
        if "cambiar prestador" in txt or ("bienvenido" in txt and "init" not in url):
            return "dashboard"
        if "lugar de atenci" in txt:
            return "lugar"
        if "seleccione el prestador" in txt or "init.do" in url:
            return "prestador"
        if "nombre usuario" in txt or "ingresar" in txt:
            return "login"
        if "seleccione una" in txt or "seleccione el" in txt:
            return "prestador"
        return "?"
    except Exception:
        return "?"


async def login(page: Page, url: str, usuario: str, clave: str, log: Callable[[str], None]) -> None:
    for intento in range(3):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=T)
            listo = False
            for _ in range(20):
                try:
                    if await page.frame_locator("iframe").first.locator("input[name='usuario']").count() > 0:
                        listo = True
                        break
                except Exception:
                    pass
                await asyncio.sleep(1)
            if not listo:
                log(f"Formulario de login no cargó (intento {intento + 1}/3)")
                await pausa(3, 5)
                continue
            fr = page.frame_locator("iframe").first
            await fr.locator("input[name='usuario']").fill(usuario)
            await pausa(0.3, 0.7)
            await fr.locator("input[name='clave']").fill(clave)
            await pausa(0.3, 0.7)
            await fr.locator("#Continuar").click()
            for _ in range(25):
                await asyncio.sleep(1)
                u = page.url.lower()
                if "init.do" in u or "prestadorselected" in u:
                    break
                try:
                    if await page.frame_locator("iframe").first.locator("input[name='usuario']").count() == 0:
                        break
                except Exception:
                    break
            try:
                await page.wait_for_load_state("networkidle", timeout=12_000)
            except PwTimeout:
                pass
            estado = await que_veo(page)
            if estado in ("prestador", "lugar", "dashboard", "facturacion"):
                return
            if estado == "error_credenciales":
                raise CredencialInvalida("Usuario o clave inválidos")
            try:
                if await page.frame_locator("iframe").first.locator("input[name='usuario']").count() == 0 \
                        and len(page.frames) > 1:
                    return
            except Exception:
                pass
            log(f"Estado inesperado tras login: {estado}")
            await pausa(3, 5)
        except CredencialInvalida:
            raise
        except Exception as e:
            log(f"Login intento {intento + 1} error: {(str(e).strip().splitlines() or ['?'])[0]}")
            await pausa(3, 5)
    raise LoginFallido("Login fallido tras 3 intentos")


async def _frame_con_select(page: Page):
    for fr in page.frames:
        try:
            if fr.url not in ("about:blank", "") and await fr.locator("select").count() > 0:
                return fr
        except Exception:
            pass
    for ctx in contextos(page):
        try:
            if await ctx.locator("select").first.is_visible(timeout=3000):
                return ctx
        except Exception:
            pass
    return None


async def opciones_select(page: Page) -> list[dict]:
    ctx = await _frame_con_select(page)
    if ctx is None:
        return []
    out = []
    try:
        for o in await ctx.locator("select").first.locator("option").all():
            v = await o.get_attribute("value")
            t = (await o.inner_text()).strip()
            if v and "seleccione" not in t.lower():
                out.append({"value": v, "texto": t})
    except Exception:
        pass
    return out


async def confirmar_opcion(page: Page, valor: str) -> bool:
    ctx = await _frame_con_select(page)
    if ctx is None:
        return False
    try:
        await ctx.locator("select").first.select_option(value=valor)
        await pausa(0.4, 0.8)
        boton = None
        for sel in ("input[value='Confirmar']", "button:has-text('Confirmar')", "input[value*='Confirmar']",
                    "a:has-text('Confirmar')"):
            b = ctx.locator(sel)
            if await b.count() > 0:
                boton = b.first
                break
        if boton is not None:
            await boton.click()
        else:
            ok = await ctx.evaluate("""() => { for (var e of document.querySelectorAll('input,button,a')) {
                var t=(e.value||e.textContent||'').trim(); if (t==='Confirmar'){ e.click(); return true; } }
                return false; }""")
            if not ok:
                return False
        for _ in range(15):
            await asyncio.sleep(1)
            if await que_veo(page) in ("dashboard", "facturacion", "prestador", "lugar") or len(page.frames) > 2:
                return True
        return False
    except Exception:
        return False


async def seleccionar_prestador(page: Page, cuit: str) -> None:
    opts = await opciones_select(page)
    if not opts:
        raise PrestadorNoEncontrado("La credencial no muestra prestadores")
    elegido = next((o for o in opts if cuit in o["texto"].replace("-", "")), None)
    if not elegido and len(opts) == 1:
        elegido = opts[0]
    if not elegido:
        raise PrestadorNoEncontrado(f"CUIT {cuit} no figura entre los prestadores de esta credencial")
    if not await confirmar_opcion(page, elegido["value"]):
        raise PrestadorNoEncontrado("No se pudo confirmar el prestador")


async def enlaces_de_reportes(page: Page) -> list[str]:
    """Para diagnóstico: los reportes que ofrece el menú de este prestador."""
    out = []
    for fr in page.frames:
        try:
            for a in await fr.locator("a[href*='menuReporte']").all():
                out.append(((await a.inner_text()) or "").strip() + " → " + ((await a.get_attribute("href")) or ""))
        except Exception:
            pass
    return out[:20]


async def ir_a_reporte(page: Page, tipo: str, log: Callable[[str], None]) -> bool:
    ruta = RUTAS[tipo]
    todos = list(page.frames) + [page.frame_locator("iframe").nth(i) for i in range(3)]
    for ctx in todos:
        try:
            if await ctx.locator("a").count() == 0:
                continue
            # expandir SOLO las secciones de este tipo (text-is = coincidencia exacta)
            sel = ", ".join(f"a:text-is('{h}')" for h in ruta["secciones"])
            exp = ctx.locator(sel)
            for i in range(await exp.count()):
                try:
                    if await exp.nth(i).is_visible(timeout=800):
                        await exp.nth(i).click()
                        await pausa(0.3, 0.6)
                except Exception:
                    pass
            candidatos = []
            for h in ruta["hrefs"]:
                candidatos.append(ctx.locator(f"a[href*='{h}']"))
            for t in ruta["textos"]:
                candidatos.append(ctx.locator(f"a:has-text('{t}')"))
            for loc in candidatos:
                for j in range(await loc.count()):
                    lk = loc.nth(j)
                    href = (await lk.get_attribute("href")) or ""
                    if any(x.lower() in href.lower() for x in ruta["excluir_href"]):
                        continue
                    try:
                        if await lk.is_visible(timeout=1000):
                            await lk.click()
                        else:
                            await lk.evaluate("a => a.click()")
                    except Exception:
                        continue
                    await pausa(1.5, 2.5)
                    for _ in range(10):
                        await asyncio.sleep(1)
                        if await que_veo(page) == "facturacion":
                            return True
                    log("Clic en el reporte hecho, pero el formulario no apareció")
        except Exception as e:
            log(f"ir_a_reporte: {(str(e).strip().splitlines() or ['?'])[0]}")
    return False


def _js_form(mes: str, anio: str, formato: str) -> str:
    return f"""
    () => {{
        var I = {{mes:false, anio:false, ok:false, err:[]}};
        var sM=null, sA=null;
        for (var s of document.querySelectorAll('select')) {{
            var ts = Array.from(s.options).map(o => o.text.trim());
            if (ts.includes('{mes}')) sM = s;
            if (ts.includes('{anio}')) sA = s;
        }}
        function elegir(s, v) {{ for (var i=0;i<s.options.length;i++) if (s.options[i].text.trim()===v) {{
            s.selectedIndex=i; s.dispatchEvent(new Event('change',{{bubbles:true}})); return true; }} return false; }}
        if (sM) I.mes = elegir(sM, '{mes}'); else I.err.push('Mes');
        if (sA) I.anio = elegir(sA, '{anio}'); else I.err.push('Año');
        var rs = document.querySelectorAll('input[type="radio"]');
        var el = document.querySelector('input[type=radio][name="tipoReporte"][value="{formato}"]')
              || document.querySelector('input[type=radio][value="{formato}"]');
        if (!el && rs.length > 1) el = rs['{formato}'==='PDF' ? 0 : 1];
        if (!el && rs.length === 1) el = rs[0];
        if (el) {{ for (var r of rs) r.checked=false; el.checked=true; el.click();
                   el.dispatchEvent(new Event('change',{{bubbles:true}})); I.ok=true; }}
        else I.err.push('Formato');
        return I;
    }}"""


def _pdf_de_bytes(b: bytes) -> bytes | None:
    if b[:4] == b"%PDF":
        return b
    if b[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(b)) as zf:
            for n in zf.namelist():
                if n.lower().endswith(".pdf"):
                    return zf.read(n)
    return None


def _html_de_bytes(b: bytes) -> bytes | None:
    if b[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(b)) as zf:
            for n in zf.namelist():
                if n.lower().endswith((".html", ".htm")):
                    return zf.read(n)
        return None
    return b if b"<table" in b[:200000].lower() else None


async def descargar(page: Page, mes: str, anio: str, formato: str, log: Callable[[str], None]) -> bytes | None:
    """Completa período + formato, aprieta Consultar y captura el archivo (página, pestaña o red)."""
    try:
        try:
            await page.wait_for_load_state("networkidle", timeout=10_000)
        except PwTimeout:
            pass
        ctx = await _frame_con_select(page)
        if ctx is None:
            log("Formulario del reporte sin selects")
            return None
        info = await ctx.evaluate(_js_form(mes, anio, formato))
        if not info["mes"] or not info["anio"]:
            log(f"No se pudo elegir el período {mes} {anio}: {info['err']}")
            return None
        await pausa(0.3, 0.6)

        holder: dict = {"popups": [], "urls": []}
        ev = asyncio.Event()

        def on_dl(d):
            if "dl" not in holder:
                holder["dl"] = d
                ev.set()

        def on_resp(r):
            u = (r.url or "").lower()
            if (u.endswith((".zip", ".pdf", ".html")) or "reportes/output" in u or "factu" in u) \
                    and r.url not in holder["urls"]:
                holder["urls"].append(r.url)

        def on_page(p):
            holder["popups"].append(p)
            p.on("download", on_dl)
            p.on("response", on_resp)

        page.on("download", on_dl)
        page.on("response", on_resp)
        page.context.on("page", on_page)
        try:
            boton = None
            for sel in ("input[value='Consultar']", "input[value*='Consultar']", "button:has-text('Consultar')",
                        "a:has-text('Consultar')"):
                b = ctx.locator(sel)
                if await b.count() > 0:
                    boton = b.first
                    break
            if boton is not None:
                try:
                    await boton.click()
                except Exception:
                    await boton.click(force=True)
            else:
                await ctx.evaluate("""() => { for (var e of document.querySelectorAll('input,button,a')) {
                    var t=(e.value||e.textContent||'').trim().toLowerCase();
                    if (t.includes('consultar')) { e.click(); return true; } } return false; }""")
            try:
                await asyncio.wait_for(ev.wait(), timeout=30)
            except asyncio.TimeoutError:
                pass
            await pausa(1.0, 1.5)
        finally:
            for tgt, evn, cb in ((page, "download", on_dl), (page, "response", on_resp),
                                 (page.context, "page", on_page)):
                try:
                    tgt.remove_listener(evn, cb)
                except Exception:
                    pass

        extraer = _pdf_de_bytes if formato == "PDF" else _html_de_bytes
        crudo: bytes | None = None
        if "dl" in holder:
            with tempfile.TemporaryDirectory() as td:
                ruta = Path(td) / "descarga.bin"
                await holder["dl"].save_as(str(ruta))
                crudo = extraer(ruta.read_bytes())
        if crudo is None:
            cands = list(holder["urls"]) + [p.url for p in holder["popups"] if p.url and not p.url.startswith("about:")]
            for u in cands:
                try:
                    r = await page.context.request.get(u)
                    if r.ok and (crudo := extraer(await r.body())):
                        break
                except Exception:
                    pass
        for p in holder["popups"]:
            try:
                await p.close()
            except Exception:
                pass
        return crudo
    except (PwTimeout, asyncio.TimeoutError):
        log(f"Timeout al descargar ({formato}) — ¿sin datos para {mes} {anio}?")
        return None
    except Exception as e:
        log(f"Error al descargar ({formato}): {(str(e).strip().splitlines() or ['?'])[0]}")
        return None


async def _entrar(ctx_browser, url: str, usuario: str, clave: str, cuit: str,
                  lugar_value: str | None, log, antes_de_login) -> tuple[Page, list[dict]]:
    """Login fresco + prestador por CUIT. Devuelve la página y los lugares disponibles (si hay)."""
    page = await ctx_browser.new_page()
    await page.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
    if await antes_de_login():
        await page.close()
        raise Interrumpido()
    await login(page, url, usuario, clave, log)
    estado = await que_veo(page)
    if estado == "prestador":
        await seleccionar_prestador(page, cuit)
        await pausa(0.5, 1.0)
        estado = await que_veo(page)
    lugares: list[dict] = []
    if estado == "lugar":
        lugares = await opciones_select(page)
        valor = lugar_value or (lugares[0]["value"] if lugares else None)
        if valor is None or not await confirmar_opcion(page, valor):
            await page.close()
            raise PrestadorNoEncontrado("No se pudo seleccionar el lugar de atención")
    return page, lugares


async def procesar_cuit(ctx_browser, url: str, usuario: str, clave: str, cuit: str, tipo: str,
                        mes: str, anio: str, log: Callable[[str], None], antes_de_login) -> list[Descarga]:
    """Por cada lugar de atención del CUIT: entrar, ir al reporte del tipo pedido y bajar el PDF."""
    resultados: list[Descarga] = []
    page, lugares = await _entrar(ctx_browser, url, usuario, clave, cuit, None, log, antes_de_login)
    pendientes = lugares[1:] if len(lugares) > 1 else []
    lugar_txt = lugares[0]["texto"] if lugares else None
    while True:
        try:
            encontrados = 0
            for ruta, etiqueta in SUBREPORTES[tipo]:
                if not await ir_a_reporte(page, ruta, log):
                    continue
                encontrados += 1
                data = await descargar(page, mes, anio, "PDF", log)
                formato = "pdf"
                if data is None and tipo == AMBULATORIO:
                    log("PDF no disponible; se intenta HTML de respaldo")
                    if await ir_a_reporte(page, ruta, log):
                        data = await descargar(page, mes, anio, "HTML", log)
                        formato = "html"
                if data:
                    resultados.append(Descarga(lugar_txt, data, formato, etiqueta))
                    log(f"Descargado {etiqueta} ({formato}){' — ' + lugar_txt if lugar_txt else ''}")
                else:
                    log(f"Sin reporte de {etiqueta} para {mes} {anio}{' en ' + lugar_txt if lugar_txt else ''}")
            if not encontrados:
                menu = await enlaces_de_reportes(page)
                log("El menú no tiene el reporte de este tipo" + (f" en {lugar_txt}" if lugar_txt else "")
                    + (". Reportes disponibles: " + " | ".join(menu) if menu else ""))
        finally:
            try:
                await page.close()
            except Exception:
                pass
        if not pendientes:
            break
        lugar = pendientes.pop(0)
        lugar_txt = lugar["texto"]
        await pausa(4, 8)
        page, _ = await _entrar(ctx_browser, url, usuario, clave, cuit, lugar["value"], log, antes_de_login)
    return resultados
