"""Relevamiento de SEROS en la extranet del ISSyS (Autogestión de Prestadores → Pagos realizados).

Recorre los prestadores de la asociación que no estén de baja y, de cada uno, toma los pagos que todavía no tienen comprobante
presentado por el total (la cruz roja de la última columna). De cada fila guarda el Bruto, el concepto (mes) y el pedido.

La página se dibuja en el navegador, así que todo se busca por los textos que ve la persona. Si algo no aparece como se espera,
se guarda lo que había en pantalla en la carpeta de diagnóstico."""
import os
import re
import time

from .evweb_facturas import JS_BAJAR, JS_SIGUIENTE, _diagnostico

SEROS_URL = os.environ.get("SEROS_URL", "https://extranet.issys.gov.ar/ingreso/#/")
SEROS_APP = os.environ.get("SEROS_APP", "https://extranet.issys.gov.ar/AutogestionPrestadores/#/pagos-realizados")

RE_MIEMBRO = r"^(.+?)\s*\((\d+\s*-\s*\d+)\)\s*-\s*CUIT\s*(\d{11})\b"

# Prestadores en pantalla: [descripción, de baja]. Se lee el texto visible renglón por renglón (las celdas de una fila van en el mismo renglón).
JS_MIEMBROS = r"""() => { const re = /^(.+?)\s*\((\d+\s*-\s*\d+)\)\s*-\s*CUIT\s*(\d{11})\b.*$/i, out = [];
  const ls = (document.body.innerText || '').split('\n').map(l => l.trim());
  ls.forEach((l, i) => { const celdas = l.split('\t').map(x => x.trim()); const d = celdas.find(x => re.test(x)); if (!d) return;
    let sig = ''; for (let j = i + 1; j < ls.length && j < i + 3; j++) if (ls[j]) { sig = ls[j]; break; }
    out.push([d, /de\s+baja/i.test(l) || /^\(?\s*de\s+baja\s*\)?$/i.test(sig)]); });
  return out; }"""

# Tabla «Resumen de Pagos Realizados»: resuelve los encabezados de varios pisos y, por fila, el texto de cada celda y la marca de la última
# columna («no» = cruz roja, «si» = tilde verde, «?» = no se pudo distinguir), mirando el color con que se dibuja el ícono.
JS_PAGOS = r"""() => {
  const marca = td => { if (!td) return '?'; const h = td.innerHTML.toLowerCase(); let rojo = false, verde = false;
    const dentro = [...td.querySelectorAll('*')];      // solo lo que está dibujado dentro de la celda: los bordes y el fondo de la celda no cuentan
    (dentro.length ? dentro : [td]).forEach(e => { const s = getComputedStyle(e);
      [s.color, s.fill, s.stroke].concat(e === td ? [] : [s.backgroundColor]).forEach(v => { const m = /rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?/.exec(v || '');
        if (!m || m[4] === '0') return; const r = +m[1], g = +m[2], b = +m[3];
        if (r > g + 50 && r > b + 50) rojo = true; if (g > r + 25 && g > b + 15) verde = true; }); });
    const tx = h + ' ' + [...td.querySelectorAll('[title], [alt], [aria-label]')].map(e => (e.title || '') + ' ' + (e.alt || '') + ' ' + (e.getAttribute('aria-label') || '')).join(' ').toLowerCase();
    const x = /times|xmark|x-circle|cancel|close|clear|danger|highlight_off|block|error|cross|remove|rojo|falta|pendiente|no present/.test(tx), ok = /check|done|success|tick|verde|presentado|completo/.test(tx) && !/no present/.test(tx);
    const g = (td.innerText || '').trim();
    if (!dentro.length && /^[✗✘×xX✕✖]$/.test(g)) return 'no';
    if (!dentro.length && /^[✓✔]$/.test(g)) return 'si';
    if (x && !ok) return 'no';                          // el nombre del ícono manda sobre el color
    if (ok && !x) return 'si';
    if ((rojo && !verde) || (x && !ok && !verde)) return 'no';
    if ((verde && !rojo) || (ok && !x && !rojo)) return 'si';
    return '?'; };
  if (/buscar-pagos/i.test(location.href)) return null;
  for (const t of document.querySelectorAll('table')) { if (!/comprobante/i.test(t.innerText || '')) continue;
    let cab = [...t.querySelectorAll('thead tr')]; if (!cab.length) cab = [...t.querySelectorAll('tr')].filter(r => r.querySelector('th'));
    if (!cab.length) continue;
    const g = [];
    cab.forEach((r, y) => { g[y] = g[y] || []; let x = 0;
      [...r.children].forEach(c => { while (g[y][x] !== undefined) x++;
        const cs = +c.getAttribute('colspan') || 1, rs = +c.getAttribute('rowspan') || 1, tx = (c.innerText || '').replace(/\s+/g, ' ').trim();
        for (let dy = 0; dy < rs; dy++) { g[y + dy] = g[y + dy] || []; for (let dx = 0; dx < cs; dx++) g[y + dy][x + dx] = tx; }
        x += cs; }); });
    const n = Math.max(...g.map(f => f.length)), cols = [];
    for (let x = 0; x < n; x++) { const p = []; g.forEach(f => { if (f[x] && p[p.length - 1] !== f[x]) p.push(f[x]); }); cols.push(p.join(' | ')); }
    if (!cols.some(c => /bruto/i.test(c)) || !cols.some(c => /concepto/i.test(c))) continue;
    // Filas de datos: se reconocen por lo que traen (muchas celdas, con importes y fechas), estén en esta tabla o en otra pegada a ella.
    const plata = /^-?\$?\s?[\d.]+,\d{2}$/, esFila = r => { const c = [...r.children]; if (c.length < 12) return false;
      const tx = c.map(x => (x.innerText || '').replace(/\s+/g, ' ').trim()); return tx.filter(x => plata.test(x)).length >= 3 && tx.some(x => /^\d+\/\d{4}$/.test(x)); };
    // La marca está en la celda que solo tiene un ícono (sin texto); a su derecha puede haber botones como «Comprobantes fact.».
    const celdaMarca = c => { for (let i = c.length - 1; i >= Math.max(0, c.length - 9); i--) { const td = c[i];
        if ((td.innerText || '').trim().length <= 2 && td.querySelector('svg, i, img, fa-icon, mat-icon, span[class*=icon], [class*=bi-]')) return td; } return c[c.length - 1]; };
    let filas = [...t.querySelectorAll('tr')].filter(esFila);
    if (!filas.length) filas = [...document.querySelectorAll('tr, [role=row]')].filter(esFila);
    return { cols, filas: filas.map(r => { const c = [...r.children]; return { c: c.map(td => (td.innerText || '').replace(/\s+/g, ' ').trim()), m: marca(celdaMarca(c)) }; }) };
  }
  return null; }"""


SIN_PAGOS = r"(sin|no (se encontraron|hay|posee|existen|registra)).{0,40}(pagos|resultados|registros|datos)"

# Cómo está armada la última celda de una fila (el ícono), sin datos de personas: sirve para ajustar la lectura de la cruz y la tilde.
JS_MUESTRA = r"""() => { for (const t of document.querySelectorAll('table')) { if (!/bruto/i.test(t.innerText || '')) continue;
    const vistos = new Set(), out = [];
    [...t.querySelectorAll('tbody tr')].forEach(r => { const cs = [...r.children]; let td = r.lastElementChild; if (!td) return;
      for (let i = cs.length - 1; i >= Math.max(0, cs.length - 9); i--) if ((cs[i].innerText || '').trim().length <= 2 && cs[i].querySelector('svg, i, img, fa-icon, mat-icon, span[class*=icon], [class*=bi-]')) { td = cs[i]; break; } const e = td.querySelector('*') || td, s = getComputedStyle(e);
      const h = td.innerHTML.replace(/\s+/g, ' ').replace(/ d="[^"]*"/g, '').trim().slice(0, 260) + ' ‖ color ' + s.color + ' fill ' + s.fill + ' stroke ' + s.stroke;
      if (!vistos.has(h) && out.length < 3) { vistos.add(h); out.push(h); } });
    return out; } return []; }"""


RE_PLATA = re.compile(r"^-?\$?\s?[\d.]+,\d{2}$")


# Columnas de «Resumen de Pagos Realizados», en el orden de la pantalla (sin la marca ni los botones del final).
COLUMNAS = ("beneficiario", "pedido", "oe_nro", "oe_fecha", "fecha_gasto", "expediente", "concepto", "bruto", "honorarios", "gastos", "adelanto",
            "pagado_total", "fecha_pago", "issys", "ganancias", "ibrutos", "embargos", "adelanto_pagado", "neto", "porcentaje")


def _leer_fila(c):
    """Datos de una fila de pagos por lo que trae cada celda: el Bruto es el primer importe, el concepto (mes/año) la celda anterior,
    y antes de eso vienen el pedido, la orden de egreso y su fecha. Devuelve None si la fila no tiene esa forma."""
    i = next((k for k, x in enumerate(c) if RE_PLATA.match(x)), None)
    if not i:
        return None
    per = re.fullmatch(r"(\d{1,2})/(\d{4})", c[i - 1])
    if not per or not 1 <= int(per.group(1)) <= 12:
        return None
    antes = c[:i - 1]
    numeros = [x for x in antes if re.fullmatch(r"\d+/\d{4}", x)]
    fm = next((m for m in (re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", x) for x in antes) if m), None)
    # La fila completa, con las columnas de la pantalla de la extranet: seis datos antes del concepto y trece importes después.
    b = next((k for k, x in enumerate(antes) if len(x) > 20 or "CUIT" in x.upper()), None)
    medio = antes[b + 1:] if b is not None else []
    if len(medio) != 5:          # si no vienen las cinco celdas esperadas, se ubican por su forma
        fechas = [x for x in antes if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", x)]
        medio = [numeros[0] if numeros else "", numeros[1] if len(numeros) > 1 else "", fechas[0] if fechas else "", fechas[1] if len(fechas) > 1 else "",
                 numeros[2] if len(numeros) > 2 else ""]
    despues = (c[i:i + 13] + [""] * 13)[:13]
    celdas = dict(zip(COLUMNAS, [antes[b] if b is not None else ""] + medio + [c[i - 1]] + despues))
    return {"celdas": celdas, "bruto": c[i], "concepto": f"{int(per.group(1)):02d}/{per.group(2)}", "fecha": fm.group(0) if fm else "",
            "pedido": numeros[0] if numeros else "", "orden": numeros[1] if len(numeros) > 1 else "",
            "mes_orden": f"{fm.group(3)}-{int(fm.group(2)):02d}" if fm else f"{per.group(2)}-{int(per.group(1)):02d}"}


def _sin_acentos(t):
    return str(t or "").lower().translate(str.maketrans("áéíóúü", "aeiouu"))


def _col(cols, si, no=()):
    for i, c in enumerate(cols):
        c = _sin_acentos(c)
        if all(re.search(p, c) for p in si) and not any(re.search(p, c) for p in no):
            return i
    return None


def _ver(page, patron, espera=0):
    """¿Hay en pantalla un texto visible que cumple el patrón?"""
    fin = time.time() + espera
    while True:
        try:
            if page.get_by_text(re.compile(patron, re.I)).locator("visible=true").count():
                return True
        except Exception:
            pass
        if time.time() >= fin:
            return False
        time.sleep(0.5)


def _clic(page, patron, exacto=True):
    try:
        loc = page.get_by_text(re.compile((r"^\s*" + patron + r"\s*$") if exacto else patron, re.I)).locator("visible=true")
        if loc.count():
            loc.first.click(timeout=5000)
            return True
    except Exception:
        pass
    return False


def _entrar(page, usuario, clave):
    page.goto(SEROS_URL, timeout=60000)
    try:
        page.wait_for_selector("input[type=password]", timeout=40000, state="visible")
    except Exception:
        raise RuntimeError("No apareció la pantalla de ingreso de la extranet del ISSyS.")
    campos = page.locator("input:not([type=password]):not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button])").locator("visible=true")
    if not campos.count():
        raise RuntimeError("No encontré el campo de usuario en la extranet del ISSyS.")
    campos.first.fill(usuario)
    page.locator("input[type=password]").locator("visible=true").first.fill(clave)
    page.locator("input[type=password]").locator("visible=true").first.press("Enter")
    for _ in range(20):
        time.sleep(1)
        try:
            if not page.locator("input[type=password]").locator("visible=true").count():
                return
        except Exception:
            pass
    if not _clic(page, r"(ingresar|iniciar sesi[oó]n|entrar|acceder)"):
        raise RuntimeError("Login fallido: verificá usuario y contraseña de la extranet de SEROS.")
    time.sleep(6)
    if page.locator("input[type=password]").locator("visible=true").count():
        raise RuntimeError("Login fallido: verificá usuario y contraseña de la extranet de SEROS.")


def _abrir_miembros(page):
    """Deja a la vista la lista «Miembros Asociación»."""
    if _ver(page, r"quitar"):
        _clic(page, r"(x\s*)?quitar", exacto=False)
        time.sleep(0.3)
    _clic(page, r"miembros\s+asociaci[oó]n")
    for _ in range(100):
        try:
            if page.evaluate(JS_MIEMBROS):
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def _miembros(page):
    """Todos los prestadores de la lista, aunque venga por tandas o páginas."""
    junta, quietas = {}, 0
    for _ in range(200):
        antes = len(junta)
        try:
            for d, baja in page.evaluate(JS_MIEMBROS):
                junta.setdefault(d, baja)
        except Exception:
            pass
        if len(junta) > antes:
            quietas = 0
        else:
            quietas += 1
            try:
                if page.evaluate(JS_SIGUIENTE):
                    time.sleep(1.5)
                    continue
            except Exception:
                pass
            if quietas >= 3:
                break
        try:
            page.evaluate(JS_BAJAR)
        except Exception:
            pass
        time.sleep(0.6)
    try:
        page.evaluate("() => { window.scrollTo(0, 0); document.querySelectorAll('div, section, main, tbody').forEach(e => { if (e.scrollTop) e.scrollTop = 0; }); }")
    except Exception:
        pass
    return junta


# Clic sobre el prestador desde la página: sube desde el texto con su CUIT hasta el primer elemento que responde al clic.
JS_CLIC_MIEMBRO = r"""(a) => { const [cuit, modo] = a; const hojas = [...document.querySelectorAll('body *')].filter(e => e.offsetParent !== null && !e.children.length && (e.textContent || '').includes(cuit));
  let e = hojas[0]; if (!e) { const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n; while ((n = tw.nextNode())) if (n.nodeValue.includes(cuit) && n.parentElement.offsetParent !== null) { e = n.parentElement; break; } }
  if (!e) return '';
  const cad = []; let x = e, blanco = null;
  for (let i = 0; i < 7 && x && x !== document.body; i++, x = x.parentElement) { const s = getComputedStyle(x); cad.push(x.tagName.toLowerCase() + (x.className && typeof x.className === 'string' ? '.' + x.className.trim().split(/\s+/).slice(0, 3).join('.') : '') + (s.cursor === 'pointer' ? '*' : ''));
    if (!blanco && (s.cursor === 'pointer' || /^(button|a|li|tr)$/i.test(x.tagName) || x.getAttribute('role') === 'button' || x.hasAttribute('tabindex'))) blanco = x; }
  const fila = blanco || e.parentElement || e;
  if (modo === 'fila') { fila.scrollIntoView({ block: 'center' }); ['mousedown', 'mouseup', 'click'].forEach(t => fila.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true, view: window }))); }
  if (modo === 'boton') { const b = (fila.closest('tr, li, .row, .card, [class*=item]') || fila).querySelector('button, a, fa-icon, i, svg, input[type=radio], input[type=checkbox]'); if (!b) return ''; b.scrollIntoView({ block: 'center' }); b.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window })); }
  return cad.join(' < '); }"""

# ¿Quedó un prestador elegido? Se ve su tabla de pagos o el botón «Quitar».
JS_ELEGIDO = r"""() => !/buscar-pagos/i.test(location.href) && ([...document.querySelectorAll('table')].some(t => /comprobante/i.test(t.innerText || ''))
  || [...document.querySelectorAll('button, a, span')].some(e => e.offsetParent !== null && /^\s*(x\s*)?quitar\s*$/i.test(e.innerText || '')))"""


def _elegido(page, espera=2.5):
    fin = time.time() + espera
    while time.time() < fin:
        try:
            if page.evaluate(JS_ELEGIDO) or _ver(page, SIN_PAGOS):
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def _elegir(page, desc, nombre, cuit, notas=None):
    """Elige el prestador en «Miembros Asociación» y comprueba que quedó elegido. Prueba varias formas de hacer clic.
    Devuelve la forma que funcionó, o '' si ninguna."""
    try:
        filtro = page.locator("input[placeholder*='iltrar' i]").locator("visible=true")
        if filtro.count():
            filtro.first.fill(nombre)
            time.sleep(0.45)
    except Exception:
        pass
    for loc in (page.get_by_text(desc, exact=True), page.get_by_text(re.compile(r"CUIT\s*" + cuit))):
        try:
            v = loc.locator("visible=true")
            if v.count():
                v.first.scroll_into_view_if_needed(timeout=3000)
                v.first.click(timeout=5000)
                if _elegido(page):
                    return "texto"
                break
        except Exception:
            continue
    for modo in ("fila", "boton"):
        try:
            cad = page.evaluate(JS_CLIC_MIEMBRO, [cuit, modo])
        except Exception:
            cad = ""
        if cad and notas is not None and not notas:
            notas.append(cad)
        if cad and _elegido(page):
            return modo
    try:                                     # último intento: doble clic sobre el texto
        v = page.get_by_text(re.compile(r"CUIT\s*" + cuit)).locator("visible=true")
        if v.count():
            v.first.dblclick(timeout=5000)
            if _elegido(page):
                return "doble"
    except Exception:
        pass
    return ""


def _pagos(page):
    """Tabla de pagos del prestador elegido, completa. Devuelve (columnas, filas) o (None, []). Los pagos tardan en cargar: espera
    hasta unos 20 segundos a que aparezcan filas, y corta antes si la página dice que no hay pagos."""
    datos, visto = None, None
    for intento in range(40):
        try:
            datos = page.evaluate(JS_PAGOS)
        except Exception:
            datos = None
        if datos:
            visto = datos
            if datos.get("filas"):
                break
        if intento >= 6 and intento % 3 == 0 and _ver(page, SIN_PAGOS):
            break
        if intento >= 24 and visto and not _ver(page, r"(cargando|espere|buscando)"):
            break                    # hay tabla, pasó un buen rato y sigue vacía: no tiene pagos
        time.sleep(0.5)
    datos = datos or visto
    if not datos:
        return None, []
    if len(datos.get("filas", [])) < 10:     # tabla corta: está entera
        return datos["cols"], datos["filas"]
    junta, quietas = {}, 0
    for _ in range(30):          # por si la tabla también viene por tandas
        antes = len(junta)
        for r in (datos or {}).get("filas", []):
            junta.setdefault(tuple(r["c"]), r)
        if len(junta) == antes:
            quietas += 1
            if quietas >= 2:
                break
        else:
            quietas = 0
        try:
            page.evaluate(JS_BAJAR)
            time.sleep(0.5)
            datos = page.evaluate(JS_PAGOS)
        except Exception:
            break
    return datos["cols"] if datos else None, list(junta.values())


def relevar(usuario, clave, desde, progreso, carpeta_diag, headless=True, al_encontrar=None, cancelado=None):
    """desde: «AAAA-MM»; se toman los pagos cuya orden de egreso es de ese mes en adelante.
    Devuelve {"filas": [{nombre, codigo, cuit, pedido, orden, fecha, concepto, bruto}], "avisos": [...], "error": str|None, "diagnostico": archivo|""}.
    Si se corta a mitad de camino, devuelve igual lo que llegó a leer."""
    from playwright.sync_api import sync_playwright

    res = {"filas": [], "avisos": [], "error": None, "diagnostico": ""}
    sello = time.strftime("%Y%m%d-%H%M%S")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless, args=["--no-sandbox"])
        page = browser.new_context(viewport={"width": 1920, "height": 1080}).new_page()
        try:
            progreso("Iniciando sesión en la extranet de SEROS…", 0.03)
            _entrar(page, usuario, clave)
            progreso("Abriendo Autogestión de Prestadores…", 0.07)
            page.goto(SEROS_APP, timeout=60000)
            if not _ver(page, r"miembros\s+asociaci[oó]n", 30):
                _clic(page, r"autogesti[oó]n\s+(de\s+)?prestadores", exacto=False)
                if not _ver(page, r"miembros\s+asociaci[oó]n", 20):
                    raise RuntimeError("Entré a la extranet pero no encontré «Miembros Asociación» en Autogestión de Prestadores.")
            if not _abrir_miembros(page):
                raise RuntimeError("No encontré la lista de prestadores de la asociación.")
            todos = _miembros(page)
            activos = [d for d, baja in todos.items() if not baja]
            res["avisos"].append(f"Prestadores en la lista: {len(todos)} · de baja: {len(todos) - len(activos)} · recorridos: {len(activos)}")
            if not activos:
                raise RuntimeError("La lista de prestadores no tiene ninguno activo.")
            muestra, ilegibles = [], 0
            notas, formas, no_elegidos = [], {}, 0
            dudosas, sin_tabla, cuenta = 0, [], {"filas": 0, "no": 0, "si": 0, "viejas": 0, "con_tabla": 0}
            for n, desc in enumerate(activos):
                if cancelado and cancelado():
                    res["detenido"] = True
                    res["avisos"].append(f"Detenido a pedido: se recorrieron {n} de {len(activos)} prestadores. Lo encontrado hasta ahí quedó guardado.")
                    break
                m = re.match(RE_MIEMBRO, desc, re.I)
                nombre, codigo, cuit = m.group(1).strip(), re.sub(r"\s", "", m.group(2)), m.group(3)
                progreso(f"{nombre} ({n + 1}/{len(activos)})…", 0.1 + 0.88 * n / len(activos))
                if n and not _abrir_miembros(page):
                    raise RuntimeError("Se perdió la lista de prestadores a mitad del recorrido.")
                forma = _elegir(page, desc, nombre, cuit, notas)
                formas[forma or "ninguna"] = formas.get(forma or "ninguna", 0) + 1
                if not forma:
                    no_elegidos += 1
                    if not res["diagnostico"]:       # la lista tal como quedó, para ver cómo se elige un prestador
                        res["diagnostico"] = _diagnostico(page, carpeta_diag, f"seros-lista-{sello}.html")
                    if no_elegidos >= 6 and no_elegidos == n + 1:
                        raise RuntimeError("No pude elegir a ningún prestador de «Miembros Asociación»: la extranet no responde al clic como se esperaba. "
                                           "Quedó guardada la pantalla para ajustarlo.")
                    continue
                cols, filas = _pagos(page)
                if cols is None:
                    if _ver(page, SIN_PAGOS):
                        continue             # el prestador no tiene pagos
                    sin_tabla.append(nombre)
                    if not res["diagnostico"]:
                        res["diagnostico"] = _diagnostico(page, carpeta_diag, f"seros-{sello}.html")
                    continue
                cuenta["con_tabla"] += 1
                if filas and not muestra:
                    try:
                        muestra = page.evaluate(JS_MUESTRA)
                        res["avisos"].append("Columnas de la tabla de pagos: " + " ; ".join(c_.split(" | ")[-1] for c_ in cols)[:700])
                        res["avisos"] += [f"Marca {k + 1}: {m_}" for k, m_ in enumerate(muestra)]
                    except Exception:
                        pass
                antes_n = len(res["filas"])
                if filas and not res["diagnostico"]:      # una muestra de la pantalla de pagos, para poder revisar la lectura
                    res["diagnostico"] = _diagnostico(page, carpeta_diag, f"seros-muestra-{sello}.html")
                for f in filas:
                    c = f["c"]
                    cuenta["filas"] += 1
                    cuenta[f["m"]] = cuenta.get(f["m"], 0) + 1
                    if f["m"] == "?":
                        dudosas += 1
                        if not res["diagnostico"]:
                            res["diagnostico"] = _diagnostico(page, carpeta_diag, f"seros-{sello}.html")
                        continue
                    if f["m"] != "no":
                        continue
                    d = _leer_fila(c)
                    if not d:
                        ilegibles += 1
                        continue
                    if desde and d["mes_orden"] < desde:
                        cuenta["viejas"] += 1
                        continue
                    res["filas"].append({"nombre": nombre, "codigo": codigo, "cuit": cuit, "detalle": d["celdas"], **{k: d[k] for k in ("bruto", "concepto", "fecha", "pedido", "orden")}})
                if al_encontrar and len(res["filas"]) > antes_n:      # lo encontrado se va guardando: se ve en la app sin esperar al final
                    try:
                        al_encontrar(res["filas"][antes_n:])
                    except Exception:
                        pass
            pass
            res["avisos"].append(f"Prestadores con tabla de pagos: {cuenta['con_tabla']} · filas leídas: {cuenta['filas']} · con cruz roja: {cuenta['no']} "
                                 f"(de meses anteriores al pedido: {cuenta['viejas']}) · con tilde verde: {cuenta['si']}")
            res["avisos"].append("Cómo se eligió cada prestador: " + " · ".join(f"{k}: {v}" for k, v in formas.items()) + (f" · fila de la lista: {notas[0][:300]}" if notas else ""))
            if no_elegidos:
                res["avisos"].append(f"No pude elegir a {no_elegidos} prestador(es) en la lista.")
            if ilegibles:
                res["avisos"].append(f"En {ilegibles} fila(s) con cruz roja no pude leer el concepto o el Bruto: no las tomé.")
            if dudosas:
                res["avisos"].append(f"En {dudosas} fila(s) no pude distinguir si el comprobante está presentado: no las tomé.")
            if sin_tabla:
                res["avisos"].append(f"No pude ver los pagos de {len(sin_tabla)} prestador(es): {', '.join(sin_tabla[:8])}{'…' if len(sin_tabla) > 8 else ''}")
            return res
        except Exception as e:
            if not res["diagnostico"]:
                res["diagnostico"] = _diagnostico(page, carpeta_diag, f"seros-error-{sello}.html")
            res["error"] = str(e)
            return res
        finally:
            browser.close()
