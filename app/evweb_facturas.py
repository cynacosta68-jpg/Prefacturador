"""Relevamiento de facturas emitidas en EVWEB (Facturación → Seguimiento de Facturas) y de su composición por profesional.

Lee las tablas por el texto de sus encabezados, no por posiciones fijas. Si la pantalla no es la esperada, guarda el HTML
que encontró en la carpeta de diagnóstico para poder ajustar el relevamiento sin adivinar."""
import os
import re
import time
from urllib.parse import urljoin

from .evweb_bot import EVWEB_URL

LISTA = "/frmConsultarFacturacion.aspx"
DETALLE = "/frmConsultarFacturacionDetalles.aspx?IdFacturacion={}"

# Devuelve las tablas del documento: encabezados y, por fila, el texto de cada celda (con el title si el texto está cortado) y su HTML.
JS_TABLAS = """() => [...document.querySelectorAll('table')].map(t => {
  const filas = [...t.querySelectorAll('tr')];
  const cab = filas.find(r => r.querySelectorAll('th').length) || filas[0];
  if (!cab) return null;
  const txt = c => { const a = (c.innerText || '').trim(), b = (c.getAttribute('title') || (c.querySelector('[title]') || {title: ''}).title || '').trim();
                     return a.endsWith('...') && b ? b : a; };
  return { cab: [...cab.children].map(c => (c.innerText || '').trim()),
           filas: filas.filter(r => r !== cab && r.querySelectorAll('td').length).map(r => ({ c: [...r.children].map(txt), h: r.outerHTML.slice(0, 6000) })) };
}).filter(Boolean)"""


# Busca el campo «Obra Social» del filtro (por su id, nombre, texto de ayuda o etiqueta) y el botón de buscar. Si es una lista, elige
# la opción del código; si es un campo de texto lo deja marcado para escribir el código.
JS_FILTRO = """(codigo) => {
  const visible = e => !!(e.offsetWidth || e.offsetHeight);
  const rot = e => { let t = [e.id, e.name, e.placeholder, e.title, e.getAttribute('aria-label')].join(' ');
    if (e.id) { const l = document.querySelector('label[for="' + e.id + '"]'); if (l) t += ' ' + l.innerText; }
    const c = e.closest('label, td, div'); if (c) t += ' ' + (c.innerText || '').slice(0, 60);
    return t.toLowerCase(); };
  const campos = [...document.querySelectorAll('select, input[type=text], input[type=search], input[type=number], input:not([type])')].filter(visible);
  const c = campos.find(e => /obra|o\\.?\\s?social|financiador/.test([e.id, e.name, e.placeholder].join(' ').toLowerCase())) || campos.find(e => /obra\\s*social/.test(rot(e)));
  if (!c) return '';
  const b = [...document.querySelectorAll('button, input[type=submit], input[type=button], a.btn')].filter(visible)
    .find(e => /buscar|consultar|filtrar|aplicar/i.test((e.innerText || e.value || e.title || '')));
  if (b) b.setAttribute('data-fp', 'buscar');
  if (c.tagName === 'SELECT') {
    const o = [...c.options].find(o => o.value === codigo || o.text.includes(codigo));
    if (!o) return 'sin-opcion';
    c.value = o.value; c.dispatchEvent(new Event('change', { bubbles: true })); return 'lista';
  }
  c.setAttribute('data-fp', 'os'); return 'texto';
}"""


def _filtrar(page, codigo):
    """Pone el código de la obra social en el filtro de la pantalla, si lo encuentra. Devuelve cómo lo hizo ('' si no hay filtro)."""
    for fr in page.frames:
        try:
            modo = fr.evaluate(JS_FILTRO, codigo)
        except Exception:
            continue
        if not modo or modo == "sin-opcion":
            if modo:
                return modo
            continue
        try:
            if modo == "texto":      # campo con sugerencias: se escribe el código y se elige «10077 - …» de la lista
                fr.fill("[data-fp=os]", "")
                fr.type("[data-fp=os]", codigo, delay=120)
                elegido = False
                for _ in range(8):
                    time.sleep(0.7)
                    if codigo in (fr.input_value("[data-fp=os]") or "") and " - " in fr.input_value("[data-fp=os]"):
                        elegido = True
                        break
                    sug = fr.locator("li, a, div, span, option").filter(has_text=re.compile(r"^\s*" + re.escape(codigo) + r"\s*-")).locator("visible=true")
                    if sug.count():
                        sug.last.click(timeout=3000)
                        elegido = True
                        break
                if not elegido:
                    fr.press("[data-fp=os]", "ArrowDown")
                    fr.press("[data-fp=os]", "Enter")
            if fr.locator("[data-fp=buscar]").count():
                time.sleep(0.5)
                fr.click("[data-fp=buscar]", timeout=5000)
        except Exception:
            pass
        time.sleep(4)
        return modo
    return ""


# La tabla de composición muestra de a pocas filas: se le pide que muestre todas (si es una DataTable o tiene selector de cantidad).
JS_VER_TODO = """() => { const h = [];
  try { if (window.jQuery && jQuery.fn.dataTable) { jQuery.fn.dataTable.tables().forEach(t => jQuery(t).DataTable().page.len(-1).draw()); h.push('dt'); } } catch (e) {}
  document.querySelectorAll('select').forEach(s => { if (!/length|pagesize|page_size|registros|mostrar|cantidad/i.test(s.name + ' ' + s.id + ' ' + s.className)) return;
    const o = [...s.options]; const m = o.find(x => /todos|all|^-1$/i.test(x.value + ' ' + x.text)) || o.slice().sort((a, b) => (+b.value || 0) - (+a.value || 0))[0];
    if (m && s.value !== m.value) { s.value = m.value; s.dispatchEvent(new Event('change', { bubbles: true })); h.push('sel'); } });
  return h.join(','); }"""
JS_BAJAR = """() => { window.scrollTo(0, document.body.scrollHeight);
  document.querySelectorAll('div, section, main, tbody, table').forEach(e => { if (e.scrollHeight > e.clientHeight + 20) e.scrollTop = e.scrollHeight; }); }"""
JS_SIGUIENTE = """() => { const vis = e => !!(e.offsetWidth || e.offsetHeight);
  const off = e => e.disabled || /disabled|inactiv/i.test(e.className + ' ' + (e.parentElement ? e.parentElement.className : '')) || e.getAttribute('aria-disabled') === 'true';
  const c = [...document.querySelectorAll('a, button, li, span')].filter(vis);
  const b = c.find(e => /^(siguiente|next|sig\\.?|›|»|>|>>)$/i.test((e.innerText || '').trim()) || /(^|[_\\s-])next($|[_\\s-])/i.test(e.id + ' ' + e.className)
                        || /siguiente|next/i.test(e.title || e.getAttribute('aria-label') || ''));
  if (!b || off(b)) return false; b.click(); return true; }"""


# Paginado con números (1 2 3 …): clic en el número de página pedido, si existe.
JS_PAGINA = """(n) => { const vis = e => !!(e.offsetWidth || e.offsetHeight);
  const c = [...document.querySelectorAll('a, button, li, span, td')].filter(e => vis(e) && (e.innerText || '').trim() === String(n) && !e.querySelector('a, button'));
  const b = c.find(e => /Page\\$/.test(e.getAttribute('href') || '') || e.closest('[class*=pag i], [class*=Pag], [id*=pag i], [id*=Pag], tr.pager, nav'));
  if (!b) return false; b.click(); return true; }"""
# Carga por tandas al desplazarse: avisa el desplazamiento a quien lo esté escuchando y aprieta «ver más» si existe.
JS_MAS = """() => { ['scroll', 'wheel'].forEach(t => { window.dispatchEvent(new Event(t)); document.dispatchEvent(new Event(t, { bubbles: true })); });
  document.querySelectorAll('div, section, main, tbody, table').forEach(e => { if (e.scrollHeight > e.clientHeight) e.dispatchEvent(new Event('scroll', { bubbles: true })); });
  const vis = e => !!(e.offsetWidth || e.offsetHeight);
  const b = [...document.querySelectorAll('a, button, span, div')].filter(vis).find(e => !e.children.length && /^(ver|mostrar|cargar)\\s+(m[aá]s|todos?|todo)\\b/i.test((e.innerText || '').trim()));
  if (b) { b.click(); return true; } return false; }"""


# Cómo está armada la pantalla de la composición (sin nombres ni importes): paginado, selectores, textos del tipo «1 a 10 de 45».
JS_ESTRUCTURA = """() => { const t = [...document.querySelectorAll('table')].find(x => /matricula/i.test(x.innerText || '') && /profesional/i.test(x.innerText || ''));
  if (!t) return ''; const corto = (h, n) => (h || '').replace(/\\s+/g, ' ').slice(0, n);
  const cad = []; let e = t; for (let i = 0; i < 4 && e; i++, e = e.parentElement) { const s = getComputedStyle(e); cad.push(e.tagName + '#' + e.id + '.' + corto(e.className + '', 60) + '[' + s.overflowY + ' ' + e.clientHeight + '/' + e.scrollHeight + ']'); }
  const txt = [...document.querySelectorAll('span, div, td, label, a, p')].filter(x => !x.children.length && /(mostrando|registros|p[aá]gina|\\d+\\s*(a|al|-)\\s*\\d+\\s*de\\s*\\d+)/i.test(x.innerText || '') && (x.innerText || '').length < 90).slice(0, 3).map(x => x.innerText.trim());
  const pag = [...document.querySelectorAll('[class*=pag i], [id*=pag i], [class*=Pag], [id*=Pag], tfoot, [onclick*=Page], a[href*=Page]')].slice(0, 2).map(x => corto(x.outerHTML.replace(/>[^<]{4,}</g, '>…<'), 420));
  const sel = [...document.querySelectorAll('select')].map(x => x.id + '/' + x.name + '(' + x.options.length + ')').slice(0, 6);
  const scr = [...document.scripts].map(x => (x.src || '').split('/').pop()).filter(Boolean).slice(0, 14);
  const sig = t.nextElementSibling ? corto(t.nextElementSibling.outerHTML.replace(/>[^<]{4,}</g, '>…<'), 300) : '';
  const filas = t.querySelectorAll('tbody tr').length || t.querySelectorAll('tr').length;
  const ult = t.querySelector('tr:last-child'); const ultima = ult ? corto(ult.outerHTML.replace(/>[^<]{3,}</g, '>…<'), 260) : '';
  return 'tabla ' + cad.join(' < ') + ' · filas ' + filas + ' · ventana ' + innerHeight + '/' + document.documentElement.scrollHeight + ' · dataTable ' + !!(window.jQuery && jQuery.fn && jQuery.fn.dataTable)
    + ' · textos ' + JSON.stringify(txt) + ' · paginado ' + JSON.stringify(pag) + ' · selects ' + sel.join(',') + ' · después ' + sig + ' · última fila ' + ultima + ' · scripts ' + scr.join(','); }"""


# Selectores de cantidad por página que ofrecen «Todas» (en EVWEB: 10 / 20 / 30 / Todas).
JS_SELS = """() => [...document.querySelectorAll('select')].map(s => ({ id: s.id, name: s.name,
    actual: ((s.options[s.selectedIndex] || {}).text || '').trim(), todas: (([...s.options].find(o => /^\\s*tod[ao]s?\\s*$/i.test(o.text)) || {}).text || '') }))
  .filter(s => s.todas && /page|size|length|registros|cantidad|mostrar/i.test(s.id + ' ' + s.name))"""


def _ver_todas(page, prefiere=None):
    """Elige «Todas» en el selector de cantidad por página. Con varios selectores, usa el que cumple «prefiere» o el primero.
    Devuelve True si lo dejó en «Todas»."""
    for fr in page.frames:
        try:
            sels = fr.evaluate(JS_SELS)
        except Exception:
            continue
        if not sels:
            continue
        if prefiere:
            sels.sort(key=lambda s: 0 if re.search(prefiere, s["id"] + " " + s["name"], re.I) else 1)
        s = sels[0]
        if s["actual"].lower() == s["todas"].strip().lower():
            return True
        try:
            fr.select_option(f'select[id="{s["id"]}"]' if s["id"] else f'select[name="{s["name"]}"]', label=s["todas"], timeout=8000)
            return True
        except Exception:
            continue
    return False


def _composicion(page, necesarias, total=None):
    """Composición completa de una factura. Regla: poner «Todas» en el paginador y esperar a que EVWEB recargue; se da por completa
    cuando la suma de «Total a cobrar» coincide con el total de la factura. Si no hay «Todas», pasa de página con «>»."""
    from .factprof import importe
    idx, cab, filas = _tabla(page.frames, necesarias)
    if not idx:
        return None, None, []
    ct, cp = _col(cab, "totalacobrar"), _col(cab, "profesional")

    def completa(fs):
        if total is None or ct is None or cp is None:
            return False
        return abs(sum(importe(r["c"][ct]) for r in fs if ct < len(r["c"]) and not r["c"][cp].strip().lower().startswith("total")) - total) < 0.05

    if completa(filas):
        return idx, cab, filas
    if _ver_todas(page, r"usu|prof"):
        cant, quieta = len(filas), 0
        for _ in range(150):         # con cientos de filas EVWEB tarda en recargar
            time.sleep(1)
            i2, c2, f2 = _tabla(page.frames, necesarias)
            if not i2:
                continue
            if completa(f2):
                return i2, c2, f2
            if len(f2) != cant:
                cant, quieta, filas = len(f2), 0, f2
            else:
                quieta += 1
                if quieta >= 30:
                    break
    junta = {}
    for r in filas:
        junta.setdefault(tuple(r["c"]), r)
    for _ in range(600):             # sin «Todas» (o no alcanzó): página por página con «>»
        if completa(list(junta.values())):
            return idx, cab, list(junta.values())
        paso = False
        for fr in page.frames:
            try:
                paso = fr.evaluate(JS_SIGUIENTE) or paso
            except Exception:
                pass
        if not paso:
            break
        nuevas = False
        for _ in range(24):
            time.sleep(0.5)
            _i, _c, fs = _tabla(page.frames, necesarias)
            antes = len(junta)
            for r in fs:
                junta.setdefault(tuple(r["c"]), r)
            if len(junta) > antes:
                nuevas = True
                break
        if not nuevas:
            break
    if completa(list(junta.values())):
        return idx, cab, list(junta.values())
    i3, c3, f3 = _composicion_tanteo(page, necesarias)
    return (i3, c3, f3) if len(f3) > len(junta) else (idx, cab, list(junta.values()))


def _composicion_tanteo(page, necesarias):
    """Último recurso para pantallas con otro paginado: pide ver todo, baja y pasa de página juntando las filas."""
    idx, cab, filas = _tabla(page.frames, necesarias)
    if not idx:
        return None, None, []
    junta = {}

    def sumar():
        _i, _c, fs = _tabla(page.frames, necesarias)
        antes = len(junta)
        for r in fs:
            junta.setdefault(tuple(r["c"]), r)
        return len(junta) > antes

    sumar()
    grande = page.viewport_size
    try:                         # con la ventana baja, la tabla necesita desplazarse y carga el resto (como en una pantalla común)
        page.set_viewport_size({"width": 1366, "height": 520})
    except Exception:
        pass
    for fr in page.frames:
        try:
            if fr.evaluate(JS_VER_TODO):
                time.sleep(2.5)
        except Exception:
            pass
    sumar()
    quietas, pagina = 0, 1
    for _ in range(120):
        for fr in page.frames:
            try:
                fr.evaluate(JS_BAJAR)
                fr.evaluate(JS_MAS)
            except Exception:
                pass
        try:
            page.mouse.move(683, 300)
            page.mouse.wheel(0, 2500)
            page.keyboard.press("End")
        except Exception:
            pass
        time.sleep(0.8)
        if sumar():
            quietas = 0
            continue
        paso_num = False
        for fr in page.frames:
            try:
                paso_num = fr.evaluate(JS_PAGINA, pagina + 1) or paso_num
            except Exception:
                pass
        if paso_num:
            pagina += 1
            time.sleep(2.2)
            if sumar():
                quietas = 0
                continue
        paso = False
        for fr in page.frames:
            try:
                paso = fr.evaluate(JS_SIGUIENTE) or paso
            except Exception:
                pass
        if paso:
            time.sleep(1.8)
        if sumar():
            quietas = 0
            continue
        quietas += 1
        if quietas >= 2:
            break
    try:
        if grande:
            page.set_viewport_size(grande)
    except Exception:
        pass
    return idx, cab, list(junta.values())


def _abrir_detalle(page, numero):
    """Abre la composición desde la lista: engranaje de la fila → «Ver detalles». Devuelve True si pudo hacer los clics."""
    for fr in page.frames:
        try:
            fila = fr.locator("tr").filter(has_text=numero).last
            if not fila.count():
                continue
            fila.locator("button, a, [data-bs-toggle], [data-toggle], i, svg, img").locator("visible=true").first.click(timeout=5000)
            time.sleep(0.8)
            ver = fr.get_by_text(re.compile(r"ver\s+detalles?", re.I)).locator("visible=true")
            if not ver.count():
                continue
            ver.first.click(timeout=5000)
            return True
        except Exception:
            continue
    return False


JS_CAMPOS = """() => { const c = [...document.querySelectorAll('input:not([type=hidden]), select, textarea')].filter(e => /obra|social|os\\b|financ|busq|filtro|periodo|fecha/i.test(e.id + ' ' + e.name + ' ' + (e.placeholder || '')));
  return c.slice(0, 25).map(e => e.tagName[0] + ':' + e.id + (e.offsetWidth ? '' : '(oculto)') + (e.placeholder ? '[' + e.placeholder.slice(0, 30) + ']' : '')).join(' ; ')
    + ' · botones ' + [...document.querySelectorAll('button, input[type=submit], input[type=button], a.btn')].slice(0, 12).map(e => (e.id || '') + '«' + (e.innerText || e.value || '').trim().slice(0, 14) + '»' + (e.offsetWidth ? '' : '(oculto)')).join(' ; '); }"""


def _lista(page, codigo, progreso, res, avisar=True):
    """Abre Seguimiento de Facturas, filtra por la obra social y devuelve la tabla (idx, cab, filas)."""
    page.goto(urljoin(page.url, LISTA), timeout=60000)
    necesarias = ("factura", "obrasocial")
    idx, cab, filas = None, None, []
    for _ in range(8):       # el contenido se carga dentro de un marco; la tabla puede aparecer recién al buscar
        time.sleep(2)
        idx, cab, filas = _tabla(page.frames, necesarias)
        if idx or any("ConsultarFacturacion" in (f.url or "") and f != page.main_frame for f in page.frames):
            break
    if codigo:               # en EVWEB se filtra poniendo el código de la obra social
        if avisar:
            progreso(f"Filtrando por la obra social {codigo}…", 0.16)
        filtro = _filtrar(page, codigo)
        res["filtrado"] = filtro in ("texto", "lista")
        if filtro in ("texto", "lista"):
            for _ in range(12):
                idx, cab, filas = _tabla(page.frames, necesarias)
                if idx and filas:
                    break
                time.sleep(2)
        elif avisar and filtro == "sin-opcion":
            res["avisos"].append(f"La lista de obras sociales de EVWEB no tiene el código {codigo}.")
        elif avisar:
            res["avisos"].append("No encontré el campo para filtrar por obra social: leí la lista tal como la muestra EVWEB.")
            for fr in page.frames:       # cómo está armado el buscador (solo nombres de campos), para poder ajustarlo
                try:
                    e_ = fr.evaluate(JS_CAMPOS)
                    if e_:
                        res["avisos"].append(("Campos del buscador: " + e_)[:1500])
                except Exception:
                    pass
    if idx and _ver_todas(page):         # la lista también viene de a 10: se piden todas
        cant, quieta = len(filas), 0
        for _ in range(90):
            time.sleep(1)
            i2, c2, f2 = _tabla(page.frames, necesarias)
            if not i2:
                continue
            if len(f2) != cant:
                cant, quieta, idx, cab, filas = len(f2), 0, i2, c2, f2
            else:
                quieta += 1
                if quieta >= (6 if cant > 10 else 15):
                    break
    return idx, cab, filas


def _norm(t):
    return re.sub(r"[^a-z]", "", str(t or "").lower().replace("ó", "o").replace("í", "i").replace("é", "e").replace("á", "a").replace("ú", "u"))


def _tabla(frames, necesarias):
    """Primera tabla (en cualquier marco) cuyos encabezados incluyen todas las columnas necesarias. Devuelve (índices por columna, filas)."""
    for fr in frames:
        try:
            tablas = fr.evaluate(JS_TABLAS)
        except Exception:
            continue
        for t in tablas:
            cab = [_norm(x) for x in t["cab"]]
            if all(any(c.startswith(n) for c in cab) for n in necesarias):
                return True, cab, t["filas"]
    return None, None, []


def _diagnostico(page, carpeta, nombre):
    try:
        os.makedirs(carpeta, mode=0o700, exist_ok=True)
        partes = []
        for fr in page.frames:
            try:
                partes.append(f"<!-- MARCO: {fr.url} -->\n" + fr.content())
            except Exception:
                pass
        ruta = os.path.join(carpeta, nombre)
        with open(ruta, "w", encoding="utf-8") as fh:
            fh.write("\n\n".join(partes))
        os.chmod(ruta, 0o600)
        return nombre
    except Exception:
        return ""


def _col(cab, *nombres):
    for n in nombres:
        for i, c in enumerate(cab):
            if c.startswith(n):
                return i
    return None


def relevar(usuario, clave, claves_os, ya_cargadas, progreso, carpeta_diag, headless=True, maximo=12, codigo="", mes="", exige=(), cancelado=None):
    """claves_os: textos que identifican a la obra social en la columna «Obra Social» (p. ej. ("MEDIFE",)).
    ya_cargadas: números de factura que ya están en la app (no se vuelven a abrir).
    Devuelve {"facturas": [{numero, os_nombre, ..., filas: [...]}], "avisos": [...], "error": str|None, "diagnostico": archivo|""}."""
    from playwright.sync_api import sync_playwright

    res = {"facturas": [], "avisos": [], "error": None, "diagnostico": ""}
    sello = time.strftime("%Y%m%d-%H%M%S")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless, args=["--no-sandbox"])
        page = browser.new_context(viewport={"width": 1920, "height": 1080}).new_page()
        try:
            progreso("Iniciando sesión en EVWEB…", 0.05)
            page.goto(EVWEB_URL, timeout=60000)
            page.fill("input[name='UserName']", usuario)
            page.fill("#Password", clave)
            page.click("button[type='submit']")
            try:
                page.wait_for_load_state("domcontentloaded", timeout=20000)
            except Exception:
                pass
            time.sleep(2)
            if "Login" in (page.url or ""):
                raise RuntimeError("Login fallido: verificá usuario y contraseña de EVWEB.")
            progreso("Abriendo Seguimiento de Facturas…", 0.12)
            idx, cab, filas = _lista(page, codigo, progreso, res)
            filtrado = res.pop("filtrado", False)
            if not idx and filtrado:     # se buscó y EVWEB no mostró ninguna factura
                res["diagnostico"] = _diagnostico(page, carpeta_diag, f"lista-{sello}.html")
                res["avisos"].append(f"EVWEB no mostró facturas al buscar la obra social {codigo}.")
                return res
            if not idx:
                res["diagnostico"] = _diagnostico(page, carpeta_diag, f"lista-{sello}.html")
                raise RuntimeError("No encontré la tabla de facturas en «Seguimiento de Facturas» (la pantalla no es la esperada).")
            c_fac, c_os, c_tot = _col(cab, "factura"), _col(cab, "obrasocial"), _col(cab, "totalacobrar", "totalacob", "acobrar")
            if c_tot is None:
                res["diagnostico"] = _diagnostico(page, carpeta_diag, f"lista-{sello}.html")
                raise RuntimeError("La lista de facturas no trae la columna «Total a cobrar».")
            otras = {k: _col(cab, n) for k, n in (("resp_fiscal", "rfiscal"), ("presentacion", "presentacion"), ("emision", "emision"),
                                                  ("vencimiento", "vencimiento"), ("iva", "iva"), ("total_facturado", "totalfacturado"))}
            candidatas = []
            for f in filas:
                c = f["c"]
                if max(c_fac, c_os, c_tot) >= len(c):
                    continue
                m = re.search(r"\d{4,5}-\d{8}", c[c_fac])
                if not m or not any(k.upper() in c[c_os].upper() for k in claves_os):
                    continue
                if exige and not any(k.upper() in c[c_os].upper() for k in exige):       # p. ej. solo la obra social «(I.V.A.)»
                    continue
                ident = re.search(r"IdFacturacion=(\d+)", f["h"]) or re.search(r"(?:Detalle|Ver|Consultar)\w*\(\s*'?(\d+)", f["h"])
                candidatas.append({"numero": m.group(0), "os_nombre": c[c_os], "total_cobrar": c[c_tot], "id_evweb": ident.group(1) if ident else "",
                                   **{k: (c[i] if i is not None and i < len(c) else "") for k, i in otras.items()}})
            if mes:                  # solo las emitidas en el mes pedido (AAAA-MM); si no trae emisión, vale la presentación
                def _mes(f):
                    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", f.get("emision") or "") or re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", f.get("presentacion") or "")
                    return f"{m.group(3)}-{int(m.group(2)):02d}" if m else ""
                todas = len(candidatas)
                candidatas = [f for f in candidatas if _mes(f) in (mes, "")]
                res["avisos"].append(f"Emitidas en {mes[5:]}/{mes[:4]}: {len(candidatas)} de {todas} facturas de la obra social.")
            nuevas = [f for f in candidatas if f["numero"] not in ya_cargadas]
            if not candidatas and not mes:       # puede ser cierto, o que el filtro no se haya aplicado: queda la pantalla para revisarlo
                res["diagnostico"] = _diagnostico(page, carpeta_diag, f"lista-{sello}.html")
            res["avisos"].append(f"Facturas de la obra social en pantalla: {len(candidatas)} · ya cargadas: {len(candidatas) - len(nuevas)} · nuevas: {len(nuevas)}")
            if len(nuevas) > maximo:
                res["avisos"].append(f"Se relevan las {maximo} más recientes; el resto queda para el próximo relevamiento.")
                nuevas = nuevas[:maximo]
            for n, f in enumerate(nuevas):
                if cancelado and cancelado():
                    res["detenido"] = True
                    res["avisos"].append(f"Detenido a pedido: se leyeron {n} de {len(nuevas)} facturas nuevas.")
                    break
                progreso(f"Composición de la factura {f['numero']} ({n + 1}/{len(nuevas)})…", 0.2 + 0.7 * n / max(1, len(nuevas)))
                if f["id_evweb"]:
                    page.goto(urljoin(page.url, DETALLE.format(f["id_evweb"])), timeout=60000)
                else:                # sin enlace en la fila: engranaje → «Ver detalles», volviendo a la lista para cada factura
                    if n:
                        _lista(page, codigo, progreso, res, avisar=False)
                    if not _abrir_detalle(page, f["numero"]):
                        res["diagnostico"] = _diagnostico(page, carpeta_diag, f"lista-{sello}.html")
                        raise RuntimeError(f"Encontré la factura {f['numero']} pero no pude abrir «Ver detalles».")
                idx, cab, filas_d = None, None, []
                for _ in range(15):
                    time.sleep(2)
                    from .factprof import importe as _imp
                    idx, cab, filas_d = _composicion(page, ("profesional", "matricula", "totalacobrar"), _imp(f["total_cobrar"]))
                    if idx:
                        break
                if not idx:
                    res["diagnostico"] = _diagnostico(page, carpeta_diag, f"detalle-{sello}.html")
                    raise RuntimeError(f"No encontré la composición por profesional de la factura {f['numero']}.")
                cols = {k: _col(cab, n) for k, n in (("profesional", "profesional"), ("matricula", "matricula"), ("resp_fiscal", "responsabilidad"),
                                                     ("exento", "exento"), ("gravado", "gravado"), ("iva", "iva"), ("debitado", "debitado"), ("total", "totalacobrar"))}
                f["filas"] = [{k: (r["c"][i] if i is not None and i < len(r["c"]) else "") for k, i in cols.items()}
                              for r in filas_d if cols["profesional"] < len(r["c"]) and r["c"][cols["profesional"]].strip()
                              and not r["c"][cols["profesional"]].strip().lower().startswith("total")]
                from .factprof import importe
                if abs(sum(importe(x["total"]) for x in f["filas"]) - importe(f["total_cobrar"])) >= 0.05 and not res["diagnostico"]:
                    res["diagnostico"] = _diagnostico(page, carpeta_diag, f"detalle-{sello}.html")      # para ver por qué no cuadra
                    for fr in page.frames:
                        try:
                            e_ = fr.evaluate(JS_ESTRUCTURA)
                            if e_:
                                res["avisos"].append(f"Estructura de la composición de {f['numero']} ({len(f['filas'])} filas leídas): {e_}"[:1800])
                        except Exception:
                            pass
                res["facturas"].append(f)
            return res
        except Exception as e:
            if not res["diagnostico"]:
                res["diagnostico"] = _diagnostico(page, carpeta_diag, f"error-{sello}.html")
            res["error"] = str(e)
            return res
        finally:
            browser.close()
