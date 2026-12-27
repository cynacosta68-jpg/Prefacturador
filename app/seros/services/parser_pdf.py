"""Parser de reportes de Conexia (PDF) por coordenadas, ajustado a los formatos reales:

AMBULATORIO ("Totales Web - Reporte de Facturación"):
  Nº Afiliado | Nombre | Código PPM | Descripción | Fecha | RRN | Manual | Nro Orden | Cant | Anticipo |
  Saldo | Mutual | Total Facturado | Imp Gastos | Imp Honor | Terminal
  • encabezados en dos renglones ("Anti" / "cipo"), importes partidos en el renglón de abajo
    ("10076.0" + "0"), nombres partidos, y filas que continúan en la página siguiente.

PRÁCTICAS ESP ("Totales Web - Transacciones"):
  RRN | Tipo y Nro. Doc | Nombre | Código PPM | Compl. | Fecha y hora | Cant. | Recargo | Saldo |
  Anticipo | Total Fact. | Tipo Imp. | Forma Pago | Prog. Espec. | Excep. | Coseguro
  • cada práctica viene en dos filas: Tipo Imp. H (honorario) y G/GE (gasto).
  • el PDF TRUNCA importes largos ("115095." en lugar de "115095.54"): se reconstruyen con
    Total = Recargo + Saldo + Anticipo y luego se verifican contra el resumen por código.

Ambos traen al final un resumen por código y un "Total General" con importes completos: se extraen
para el control de totales (services/control.py).
"""
from __future__ import annotations

import io
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from statistics import median

from .numeros import a_decimal, es_numerico, unir_fragmentos

DATE_RE = re.compile(r"\d{2}/\d{2}/\d{4}")
TIME_RE = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")
ANCLA_RE = re.compile(r"^\d{6,13}$")
CODIGO_RE = re.compile(r"^[A-Z]?\d{6,8}$")
PIE_RE = re.compile(r"^p[aá]gina\s+\d+\s+de\s*\d+", re.I)
SECCION_RE = re.compile(r"^(?:domicilio|prestador)\s*:\s*(.+?)\s*-?\s*(\d{13})\s*$", re.I)

HEADER_KW = ("rrn", "afiliado", "nombre", "codigo", "ppm", "fecha", "cant", "total", "honor", "gasto",
             "saldo", "anticipo", "recargo", "coseguro", "descrip", "doc", "forma", "compl", "mutual",
             "manual", "terminal", "horario", "ambito", "imp", "excep", "orden")
# Renglones que nunca son continuación de una fila (encabezados de página, totales, pies)
SKIP_KW = ("total", "pagina", "hoja", "periodo", "prestador:", "operador", "rango de fechas", "resultado de la",
           "codigo interno", "tipo prestador", "categoria prestador", "consumos", "reporte", "impreso",
           "domicilio", "direccion", "ambito:", "transacciones")
CAMPOS_MONTO = ("total", "honorario", "gasto", "anticipo", "saldo", "recargo", "mutual", "coseguro", "unitario")


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip().lower()


def truncado(txt: str | None) -> bool:
    """True si el importe viene cortado en el PDF: '115095.', '36495.0', '1010255' (7+ cifras sin decimales)."""
    s = str(txt or "").strip()
    if not s or not es_numerico(s):
        return False
    if "." in s:
        return len(s.rsplit(".", 1)[1]) < 2
    return len(s.replace(",", "")) >= 7


def prefijo(txt: str) -> str:
    return str(txt).strip().replace(",", "").rstrip(".")


def coincide_truncado(valor: Decimal, txt: str) -> bool:
    """¿El valor completo es compatible con el texto truncado? 115095.54 vs '115095.' → True."""
    return f"{valor:.2f}".startswith(prefijo(txt))


@dataclass
class W:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Linea:
    words: list[W]
    page: int

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def tiene_fecha(self) -> bool:
        return any(DATE_RE.search(w.text) for w in self.words)

    @property
    def numeros(self) -> int:
        return sum(1 for w in self.words if es_numerico(w.text))


@dataclass
class Columna:
    label: str
    x0: float
    x1: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class ResultadoParseo:
    filas: list[dict] = field(default_factory=list)
    tipo_detectado: str | None = None
    domicilio: str | None = None
    lugar_atencion: str | None = None
    cuit_reporte: str | None = None
    # Totales impresos en el reporte: {"codigos": {cod: {campo: {"v": "123.45", "t": bool}}}, "general": {...}}
    resumen: dict = field(default_factory=lambda: {"codigos": {}, "general": {}})
    advertencias: list[str] = field(default_factory=list)
    texto: str = ""
    ocr: bool = False

    @property
    def totales_reporte(self) -> list[Decimal]:  # compatibilidad
        t = self.resumen.get("general", {}).get("total")
        return [Decimal(t["v"])] if t else []


# ── Lectura ──────────────────────────────────────────────────────────────────
OCR_DPI = 300
OCR_FONDO = 200      # gris a partir del cual se considera fondo (sombreado de filas)


_CASI_NUMERO = re.compile(r"^[\dOoIl|.,-]+$")


def _limpiar_ocr(t: str) -> str:
    """Errores típicos del OCR en números: O→0, l/I/|→1 (solo en tokens claramente numéricos)."""
    t = t.strip("|‘’\"'`")
    if _CASI_NUMERO.match(t) and sum(c.isdigit() for c in t) >= 3:
        t = t.translate(str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"}))
    if re.fullmatch(r"\d{7,13}[.,]", t):        # afiliado / RRN con un punto de más
        t = t[:-1]
    return t


# Aviso de avance del OCR (lo fija el proceso de análisis): fn(paginas_hechas, paginas_total)
AVANCE_OCR = None
# Guardado parcial del OCR (cada 5 páginas): si el proceso se corta, el reintento sigue desde ahí. fn(cache)
GUARDAR_OCR = None
# Páginas que el OCR no pudo leer en la última lectura (tiempo máximo o sin texto reconocido)
OCR_FALLIDAS: list[int] = []


def _ocr_pagina(args) -> list[tuple]:
    """OCR de una página: devuelve (texto, x0, x1, top, bottom) en puntos PDF."""
    data, pi = args
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")    # un hilo por Tesseract: no satura CPU ni memoria
    import pypdfium2 as pdfium
    import pytesseract
    doc = pdfium.PdfDocument(data)
    try:
        escala = OCR_DPI / 72
        img = doc[pi].render(scale=escala).to_pil().convert("L")
        # Conexia sombrea renglón por medio (gris muy claro): con ese fondo Tesseract lee mal o saltea la fila
        # entera del resumen. Se lleva a blanco todo lo que es más claro que el texto.
        img = img.point(lambda v: 255 if v > OCR_FONDO else v)
    finally:
        doc.close()
    try:
        idiomas = "spa+eng" if "spa" in (pytesseract.get_languages(config="") or []) else "eng"
    except Exception:
        idiomas = "eng"
    import logging
    import time as _t
    t0 = _t.time()
    try:
        d = pytesseract.image_to_data(img, lang=idiomas, config="--psm 6", output_type=pytesseract.Output.DICT,
                                      timeout=int(os.getenv("OCR_TIMEOUT_S", "180")))
    except RuntimeError as e:              # pytesseract corta por tiempo: la página se saltea (el control lo marca)
        logging.getLogger("seros.ocr").error("OCR página %d: superó el tiempo máximo (%s)", pi + 1, e)
        return []
    logging.getLogger("seros.ocr").info("OCR página %d leída en %.1f s (%s)", pi + 1, _t.time() - t0, idiomas)
    out = []
    for i, txt in enumerate(d["text"]):
        txt = _limpiar_ocr((txt or "").strip())
        if not txt or float(d["conf"][i]) < 0:
            continue
        x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        out.append((txt, x / escala, (x + w) / escala, y / escala, (y + h) / escala))
    return out


def paginas_sin_texto(data: bytes) -> list[int]:
    """Páginas sin capa de texto (PDF "impreso": letras dibujadas como trazos o imagen). Rápido (pdfium)."""
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(data)
    try:
        return [i for i in range(len(doc)) if not doc[i].get_textpage().get_text_range().strip()]
    finally:
        doc.close()


def es_pdf_sin_texto(data: bytes) -> bool:
    try:
        return bool(paginas_sin_texto(data))
    except Exception:
        return False


def _lineas_pdf(data: bytes, ocr_cache: dict | None = None) -> list[Linea]:
    """ocr_cache: {"<página>": [[texto, x0, x1, top, bottom], ...]} — se completa con lo que se lea por OCR, para no
    repetir el OCR (lento) en cada revisión."""
    import pdfplumber
    sin_texto = set()
    try:
        sin_texto = set(paginas_sin_texto(data))
    except Exception:
        pass
    ocr: dict[int, list] = {}
    OCR_FALLIDAS.clear()
    if ocr_cache:      # páginas guardadas vacías por una versión anterior: se vuelven a leer
        for k in [k for k, v in ocr_cache.items() if not v]:
            del ocr_cache[k]
    if sin_texto:
        faltan = [pi for pi in sorted(sin_texto) if not (ocr_cache and str(pi) in ocr_cache)]
        if faltan:
            from concurrent.futures import ThreadPoolExecutor
            # pocas páginas a la vez: cada una ocupa memoria (imagen a 300 DPI + Tesseract)
            hilos = max(1, min(len(faltan), int(os.getenv("OCR_HILOS", "1"))))
            if AVANCE_OCR:
                try:
                    AVANCE_OCR(0, len(faltan))
                except Exception:
                    pass
            with ThreadPoolExecutor(max_workers=hilos) as ex:
                for n, (pi, palabras) in enumerate(zip(faltan, ex.map(_ocr_pagina, [(data, pi) for pi in faltan])), 1):
                    ocr[pi] = palabras
                    if not palabras:
                        OCR_FALLIDAS.append(pi + 1)         # no se guarda: un reintento la vuelve a leer
                    elif ocr_cache is not None:
                        ocr_cache[str(pi)] = [list(x) for x in palabras]
                    if AVANCE_OCR:
                        try:
                            AVANCE_OCR(n, len(faltan))
                        except Exception:
                            pass
                    if GUARDAR_OCR and ocr_cache is not None and (n % 5 == 0) and n < len(faltan):
                        try:
                            GUARDAR_OCR(dict(ocr_cache))
                        except Exception:
                            pass
        for pi in sin_texto:
            if pi not in ocr and ocr_cache and str(pi) in ocr_cache:
                ocr[pi] = [tuple(x) for x in ocr_cache[str(pi)]]
    out: list[Linea] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for pi in range(len(pdf.pages)):
            if pi in sin_texto:
                ws = [W(*x) for x in ocr.get(pi, [])]
            else:
                page = pdf.pages[pi]
                ws = [W(w["text"], w["x0"], w["x1"], w["top"], w["bottom"])
                      for w in page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)
                      if w["x0"] < page.width]  # hay palabras "fantasma" fuera de la hoja
            if not ws:
                continue
            alto = median([w.bottom - w.top for w in ws]) or 8
            # con OCR las palabras de una misma fila "bailan" algunos puntos: más tolerancia vertical
            tol = max(2.0, alto * (0.8 if pi in sin_texto else 0.45))
            ws.sort(key=lambda w: (round(w.top, 1), w.x0))
            actual: list[W] = []
            ref = None
            for w in ws:
                if ref is not None and abs(w.top - ref) > tol:
                    out.append(Linea(sorted(actual, key=lambda x: x.x0), pi))
                    actual, ref = [], None
                if ref is None:
                    ref = w.top
                actual.append(w)
            if actual:
                out.append(Linea(sorted(actual, key=lambda x: x.x0), pi))
    return out


def _hits(ln: Linea) -> int:
    return sum(1 for w in ln.words if any(k in norm(w.text) for k in HEADER_KW))


def _es_header(ln: Linea) -> bool:
    return not ln.tiene_fecha and _hits(ln) >= 4 and ln.numeros <= 1


def _es_ancla(ln: Linea) -> bool:
    # (OCR: a veces agrega un punto o coma al número que abre la fila: "35957004.")
    return bool(ln.words) and ln.tiene_fecha and bool(ANCLA_RE.match(ln.words[0].text.rstrip(".,;:"))) \
        and ln.numeros >= 3


def _tiene_skip(ln: Linea) -> bool:
    t = norm(ln.text)
    return any(k in t for k in SKIP_KW)


def _overlap(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


# ── Encabezados → columnas ───────────────────────────────────────────────────
def _columnas(lineas: list[Linea], idx: int) -> tuple[list[Columna], str, set[int]]:
    """Columnas del encabezado en idx + los renglones de encabezado vecinos (títulos en 2-3 renglones)."""
    base = lineas[idx]
    cols: list[Columna] = []
    for w in base.words:
        if cols and w.x0 - cols[-1].x1 <= 6:  # mismo título ("Total Fact."); entre columnas hay ≥13 pt
            cols[-1].label += " " + w.text
            cols[-1].x1 = max(cols[-1].x1, w.x1)
        else:
            cols.append(Columna(w.text, w.x0, w.x1))
    banda = [base.text]
    usados = {idx}
    for j in range(idx - 3, idx + 4):
        if j == idx or not (0 <= j < len(lineas)):
            continue
        ln = lineas[j]
        if ln.page != base.page or abs(ln.top - base.top) > 18 or ln.tiene_fecha or ln.numeros or _es_ancla(ln):
            continue
        banda.append(ln.text)
        usados.add(j)
        # renglón de títulos vecino (a pocos pt): sus títulos sin columna debajo/encima son columnas nuevas
        # (con OCR un título suelto, p. ej. "Terminal", puede quedar unos puntos más abajo que el resto)
        agrega = (_hits(ln) >= 2 or (ln.words and _hits(ln) == len(ln.words))) and abs(ln.top - base.top) <= 8
        nuevas: list[Columna] = []
        for w in ln.words:
            c = max(cols, key=lambda c: _overlap(c.x0, c.x1, w.x0, w.x1))
            if _overlap(c.x0, c.x1, w.x0, w.x1) > 0:
                c.label = (w.text + " " + c.label) if j < idx else (c.label + " " + w.text)
                c.x0, c.x1 = min(c.x0, w.x0), max(c.x1, w.x1)
            elif agrega:
                if nuevas and w.x0 - nuevas[-1].x1 <= 6:
                    nuevas[-1].label += " " + w.text
                    nuevas[-1].x1 = w.x1
                else:
                    nuevas.append(Columna(w.text, w.x0, w.x1))
        cols.extend(nuevas)
        cols.sort(key=lambda c: c.x0)
    return cols, " ".join(banda), usados


def _col_para(cols: list[Columna], w: W) -> Columna | None:
    if not cols:
        return None
    best = max(cols, key=lambda c: _overlap(c.x0, c.x1, w.x0, w.x1))
    if _overlap(best.x0, best.x1, w.x0, w.x1) > 0:
        return best
    return min(cols, key=lambda c: abs(c.xc - w.xc))


def canon(label: str) -> str:
    l = norm(label)
    ls = l.replace(" ", "")  # "anti cipo" → "anticipo", "ma nual" → "manual"
    reglas = [
        ("individual", "unitario"), ("unitario", "unitario"), ("rrn", "rrn"), ("honor", "honorario"), ("gasto", "gasto"), ("total", "total"),
        ("anticipo", "anticipo"), ("saldo", "saldo"), ("coseguro", "coseguro"), ("recargo", "recargo"),
        ("mutual", "mutual"), ("cant", "cantidad"), ("fecha", "fecha"), ("horario", "fecha"),
        ("descrip", "descripcion"), ("nombre", "afiliado_denominacion"), ("apellido", "afiliado_denominacion"),
        ("orden", "nro_orden"), ("doc", "afiliado_numero"), ("afil", "afiliado_numero"),
        ("cod", "codigo"), ("ppm", "codigo"), ("forma", "forma_pago"), ("compl", "complemento"),
        ("ambito", "complemento"), ("excep", "excepcion"), ("terminal", "terminal"), ("manual", "manual"),
        ("tipo", "tipo_imp"),
    ]
    for k, v in reglas:
        if k in ls:
            return v
    return l or "col"


def _es_texto(t: str) -> bool:
    return not (es_numerico(t) or CODIGO_RE.match(t) or DATE_RE.search(t) or TIME_RE.match(t))


def _tiras(palabras: list[W]) -> list[W]:
    """Une palabras de texto contiguas ("BAEZ CARLA LORENA") para ubicarlas como un bloque: el nombre
    empieza a la izquierda del título "Nombre Afiliado" (centrado) y por sí sola "BAEZ" caería en otra columna."""
    out: list[W] = []
    for w in sorted(palabras, key=lambda p: p.x0):
        if out and _es_texto(w.text) and _es_texto(out[-1].text) and w.x0 - out[-1].x1 <= 8:
            out[-1] = W(out[-1].text + " " + w.text, out[-1].x0, w.x1, out[-1].top, max(out[-1].bottom, w.bottom))
        else:
            out.append(W(w.text, w.x0, w.x1, w.top, w.bottom))
    return out


def _mapear(palabras: list[W], cols: list[Columna]) -> tuple[dict, dict]:
    celdas: dict[str, str] = {}
    etiquetas: dict[str, str] = {}
    for w in _tiras(palabras):
        c = _col_para(cols, w)
        if c is None:
            continue
        k = canon(c.label)
        etiquetas[k] = c.label
        celdas[k] = unir_fragmentos(celdas[k], w.text) if k in celdas else w.text
    return celdas, etiquetas


# ── Filas de detalle (ancla + continuaciones, incluso en la página siguiente) ──
def _destino(palabras: list[W], w: W) -> W | None:
    dest = max(palabras, key=lambda p: _overlap(p.x0, p.x1, w.x0, w.x1))
    if _overlap(dest.x0, dest.x1, w.x0, w.x1) > 0:
        return dest
    dest = min(palabras, key=lambda p: abs(p.xc - w.xc))
    return dest if abs(dest.xc - w.xc) <= 40 else None


def _incompleto(t: str) -> bool:
    """Importe cortado al final del renglón: '17132.0', '83143.' (le falta lo que viene abajo)."""
    t = t.strip()
    return es_numerico(t) and "." in t and len(t.rsplit(".", 1)[1]) < 2


def _es_continuacion(palabras: list[W], ln: "Linea") -> bool:
    """Un renglón continúa la fila de arriba solo si cada fragmento encaja donde cae: un número completa un importe
    cortado (o la terminal WEBP), un texto completa un texto. Evita absorber pies como
    'RIVADAVIA 818 - 2013627926301 104' (domicilio + cantidad del total)."""
    for w in ln.words:
        t = w.text.strip()
        if re.fullmatch(r"\d{11,13}", t) or t == "-":
            return False
        dest = _destino(palabras, w)
        if dest is None:
            return False
        if es_numerico(t):
            if not (dest.text.upper().startswith("WEBP") or _incompleto(dest.text)):
                return False
        elif es_numerico(dest.text) or DATE_RE.search(dest.text) or CODIGO_RE.match(dest.text):
            return False
    return True


def _pegar(palabras: list[W], w: W) -> None:
    dest = max(palabras, key=lambda p: _overlap(p.x0, p.x1, w.x0, w.x1))
    if _overlap(dest.x0, dest.x1, w.x0, w.x1) <= 0:
        dest = min(palabras, key=lambda p: abs(p.xc - w.xc))
        if abs(dest.xc - w.xc) > 40:
            palabras.append(W(w.text, w.x0, w.x1, palabras[0].top, w.bottom))
            palabras.sort(key=lambda p: p.x0)
            return
    if not es_numerico(w.text) and not es_numerico(dest.text):
        # texto partido (nombre): va al final de la tira de palabras contiguas ("MIRIAM" + "DENISE")
        i = palabras.index(dest)
        while i + 1 < len(palabras) and palabras[i + 1].x0 - palabras[i].x1 <= 12 \
                and _es_texto(palabras[i + 1].text):
            i += 1
        dest = palabras[i]
    if es_numerico(w.text) and dest.text.upper().startswith("WEBP"):
        dest.text += w.text  # terminal "WEBP000" + "1"
    else:
        dest.text = unir_fragmentos(dest.text, w.text)


def _filas_logicas(lineas: list[Linea]) -> list[dict]:
    filas: list[dict] = []
    actual: dict | None = None
    cols_detalle: list[Columna] = []
    domicilio: str | None = None
    header_en_pagina: dict[int, bool] = {}
    for i, ln in enumerate(lineas):
        m = SECCION_RE.match(ln.text.strip())
        if m and not norm(ln.text).startswith("total"):
            domicilio = m.group(1).strip()
            actual = None
            continue
        if _es_header(ln):
            header_en_pagina[ln.page] = True
            if any(k in norm(ln.text) for k in ("rrn", "fecha")):
                cols_detalle, _, _ = _columnas(lineas, i)
            if actual and ln.page == actual["page"]:
                actual = None
            continue
        if _es_ancla(ln):
            actual = {"page": ln.page, "ultima_pagina": ln.page, "palabras": [W(w.text, w.x0, w.x1, w.top, w.bottom)
                                                                              for w in ln.words],
                      "alto": (ln.bottom - ln.top) or 8, "x_inicio": ln.words[0].x0, "n": len(ln.words),
                      "bottom": ln.bottom, "cols": cols_detalle, "domicilio": domicilio}
            filas.append(actual)
            continue
        if actual is None:
            continue
        if PIE_RE.match(ln.text.strip()):
            continue  # "Página 1 de 2": la fila puede seguir en la página siguiente
        nueva_pagina = ln.page != actual["ultima_pagina"]
        if ln.tiene_fecha or _tiene_skip(ln) or _hits(ln) >= 2:
            if nueva_pagina and not header_en_pagina.get(ln.page):
                continue  # encabezado de la página siguiente: la fila sigue abierta
            actual = None
            continue
        pocas = len(ln.words) <= max(3, int(actual["n"] * 0.6))
        empieza_como_fila = abs(ln.words[0].x0 - actual["x_inicio"]) < 2 and ANCLA_RE.match(ln.words[0].text)
        if nueva_pagina:
            alineada = all(any(_overlap(p.x0, p.x1, w.x0, w.x1) > 0 for p in actual["palabras"]) for w in ln.words)
            ok = header_en_pagina.get(ln.page) and pocas and alineada and not empieza_como_fila
        else:
            ok = pocas and not empieza_como_fila and ln.top - actual["bottom"] <= actual["alto"] * 1.5
        if not ok or not _es_continuacion(actual["palabras"], ln):
            actual = None
            continue
        for w in ln.words:
            _pegar(actual["palabras"], w)
        actual["bottom"], actual["ultima_pagina"] = ln.bottom, ln.page
    return filas


def _fecha(txt: str) -> datetime | None:
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?", txt or "")
    if not m:
        return None
    d, mo, y, h, mi = m.groups()
    try:
        return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0))
    except ValueError:
        return None


# Respaldo: fila de Prácticas Esp. en una línea (validada en el bot anterior), sin encabezado disponible
_PDF_ESP_RE = re.compile(
    r"^(?P<rrn>\d{9})\s+(?P<doc>\d{1,3}-\d+)\s+(?P<nombre>.+?)\s*(?P<cod>\d{6})\s+"
    r"(?P<compl>\S+)\s+(?P<fecha>\d{2}/\d{2}/\d{4}(?:\s+\d{1,2}:\d{2})?)\s+(?P<cant>\d+)\s+"
    r"(?P<recargo>[\d.,]+)\s+(?P<saldo>[\d.,]+)\s+(?P<anticipo>[\d.,]+)\s+(?P<total>[\d.,]+)\s+"
    r"(?P<tipo>[A-Za-z]+)\s+(?P<fp>[A-Za-z]+)\s+(?:(?P<excep>[A-Za-z]+)\s+)?(?P<coseguro>[\d.,]+)\s*$")


def _fila_por_regex(texto: str) -> dict | None:
    m = _PDF_ESP_RE.match(texto.strip())
    if not m:
        return None
    d = m.groupdict()
    return {"rrn": d["rrn"], "afiliado_numero": d["doc"], "afiliado_denominacion": d["nombre"].strip(),
            "codigo": d["cod"], "fecha": d["fecha"], "cantidad": d["cant"], "recargo": d["recargo"],
            "saldo": d["saldo"], "anticipo": d["anticipo"], "total": d["total"], "tipo_imp": d["tipo"],
            "forma_pago": d["fp"], "excepcion": d.get("excep") or "", "coseguro": d["coseguro"],
            "_estrategia": "regex"}


def _fila_por_columnas(palabras: list[W], cols: list[Columna]) -> dict | None:
    if not cols:
        return None
    celdas, etiquetas = _mapear(palabras, cols)
    if "fecha" in celdas:
        partes = celdas["fecha"].split()
        celdas["fecha"] = " ".join(p for p in partes if DATE_RE.search(p) or TIME_RE.match(p))
    if not (celdas.get("fecha") and (celdas.get("codigo") or celdas.get("rrn"))):
        return None
    celdas["_estrategia"] = "columnas"
    celdas["_encabezados"] = etiquetas
    return celdas


# ── Totales impresos (resumen por código y Total General) ────────────────────
def _totales(lineas: list[Linea]) -> dict:
    codigos: dict[str, dict] = {}
    generales: list[dict] = []
    cols: list[Columna] = []
    es_general = False
    pagina_cols = -1
    usadas: set[int] = set()
    campos_general: list[str] = []      # orden de columnas de un "Total General" con títulos (para los que no los traen)
    pendientes: list[list[str]] = []
    for i, ln in enumerate(lineas):
        if i in usadas:
            continue
        if _es_header(ln):
            cols, banda, band_idx = _columnas(lineas, i)
            usadas |= band_idx
            es_general = "total general" in norm(banda)
            if es_general:
                campos_general = [canon(c.label) for c in sorted(cols, key=lambda c: c.x0)]
            pagina_cols = ln.page
            continue
        # OCR: "Total General:" con la línea de importes debajo pero sin los títulos de columna
        if norm(ln.text).startswith("total general") and ln.numeros == 0:
            for j in range(i + 1, min(i + 4, len(lineas))):
                lj = lineas[j]
                if lj.page != ln.page or lj.top - ln.bottom > 25:
                    break
                toks = [w.text for w in lj.words]
                if toks and all(es_numerico(t) for t in toks):
                    if not any(_es_header(lineas[k]) for k in range(max(0, i - 3), i)):
                        pendientes.append(toks)
                        usadas.add(j)
                    break
            continue
        if not cols or ln.page != pagina_cols or _es_ancla(ln) or ln.tiene_fecha or ln.numeros < 2:
            continue
        palabras = [W(w.text, w.x0, w.x1, w.top, w.bottom) for w in ln.words]
        # importes partidos en el renglón de abajo ("235368." + "00")
        j = i + 1
        while j < len(lineas) and lineas[j].page == ln.page and lineas[j].top - ln.bottom < 12 \
                and all(es_numerico(w.text) for w in lineas[j].words) and len(lineas[j].words) <= 4:
            for w in lineas[j].words:
                dest = max(palabras, key=lambda p: _overlap(p.x0, p.x1, w.x0, w.x1))
                if _overlap(dest.x0, dest.x1, w.x0, w.x1) > 0:
                    dest.text = unir_fragmentos(dest.text, w.text)
            usadas.add(j)
            j += 1
        primero = palabras[0].text
        celdas, _ = _mapear(palabras, cols)
        # si el total impreso vino cortado se guarda tal cual ("6317843.6"), para compararlo por su comienzo
        valores = {k: ({"v": v.strip().replace(",", ""), "t": True} if truncado(v) else {"v": str(a_decimal(v)), "t": False})
                   for k, v in celdas.items() if k in CAMPOS_MONTO and a_decimal(v, default=None) is not None}
        if "cantidad" in celdas and a_decimal(celdas["cantidad"], default=None) is not None:
            valores["cantidad"] = {"v": str(a_decimal(celdas["cantidad"])), "t": False}
        if not valores:
            continue
        if CODIGO_RE.match(primero):
            codigos.setdefault(primero, {}).update(valores)
            if celdas.get("descripcion"):
                codigos[primero]["_descripcion"] = celdas["descripcion"][:300]
        elif es_general:
            generales.append(valores)
    if campos_general and pendientes:
        montos = [c for c in campos_general if c in CAMPOS_MONTO or c == "cantidad"]
        for toks in pendientes:
            if len(toks) == len(montos):
                generales.append({k: ({"v": v.strip().replace(",", ""), "t": True} if truncado(v)
                                      else {"v": str(a_decimal(v)), "t": False}) for k, v in zip(montos, toks)})
    general: dict = {}
    if generales:
        def clave(g):
            t = g.get("total")
            return (Decimal(t["v"]) if t else Decimal(0), not (t or {}).get("t", True))
        general = max(generales, key=clave)
    return {"codigos": codigos, "general": general}


# ── Tipo de reporte ──────────────────────────────────────────────────────────
def detectar_tipo(texto: str) -> str | None:
    t = norm(texto)
    if re.search(r"ambito:?\s*ambulatori", t) or "reporte de facturacion" in t and "imp honor" in t:
        return "AMBULATORIO"
    if "especialista" in t or "practicas esp" in t or ("tipo y nro" in t and ("transacciones" in t or
                                                                             "practicas medicas" in t)) \
            or ("practicas medicas" in t and "compl" in t and "espec" in t and "tipo" in t and "honor" not in t):
        return "PRACTICAS_ESP"
    if "ambulatori" in t:
        return "AMBULATORIO"
    if "radiolog" in t or ("practicas medicas" in t and "honor" in t and "gasto" in t and "horario" in t):
        return "PRACTICAS"      # sección "Prácticas" de Conexia: misma familia que Prácticas Esp.
    return None


_CUIT_RE = re.compile(r"\[?\b(20|23|24|27|30|33|34)-?(\d{8})-?(\d)\b\]?")


def parsear_pdf(data: bytes, ocr_cache: dict | None = None) -> ResultadoParseo:
    res = ResultadoParseo()
    lineas = _lineas_pdf(data, ocr_cache)
    res.texto = "\n".join(l.text for l in lineas)
    # tipo: encabezado + etiquetas de sección (nunca descripciones de filas)
    etiquetas = [l.text for l in lineas if not _es_ancla(l)][:60]
    res.tipo_detectado = detectar_tipo("\n".join(etiquetas))

    for ln in lineas[:40]:
        if not res.cuit_reporte and (m := re.search(r"\[\s*([\d\s-]{11,16})\s*\]", ln.text)):
            digitos = re.sub(r"\D", "", m.group(1))     # OCR: "[271 12652650]"
            if len(digitos) == 11:
                res.cuit_reporte = digitos
        if not res.cuit_reporte and (m := _CUIT_RE.search(ln.text)):
            res.cuit_reporte = "".join(m.groups()[:3])
    for ln in lineas:
        m = SECCION_RE.match(ln.text.strip())
        if m and not norm(ln.text).startswith("total"):
            res.domicilio = res.domicilio or m.group(1).strip()[:300]

    for f in _filas_logicas(lineas):
        texto = " ".join(w.text for w in f["palabras"])
        d = _fila_por_columnas(f["palabras"], f["cols"]) or _fila_por_regex(texto)
        if d is None:
            res.advertencias.append(f"Fila no interpretada: {texto[:140]}")
            continue
        d["_texto"] = texto
        d["_domicilio"] = f["domicilio"]
        res.filas.append(d)

    res.resumen = _totales(lineas)
    res.ocr = bool(ocr_cache) if ocr_cache is not None else False
    if res.ocr:
        # OCR: importes del resumen por código leídos sin el punto decimal ("4954402" = 49544.02). Se corrigen solo
        # si el resultado es coherente con Importe Individual × cantidad del mismo código.
        for cod, campos in (res.resumen.get("codigos") or {}).items():
            ind, cant = campos.get("unitario"), campos.get("cantidad")
            if not ind or ind.get("t") or not cant:
                continue
            tope = Decimal(ind["v"]) * Decimal(cant["v"])
            for k in ("total", "saldo", "honorario", "gasto"):
                v = campos.get(k)
                if v and v.get("t") and re.fullmatch(r"\d{3,}", v["v"]):
                    cand = Decimal(v["v"][:-2] + "." + v["v"][-2:])
                    if tope * Decimal("0.5") <= cand <= tope * Decimal("1.05") or (k == "saldo" and cand <= tope):
                        campos[k] = {"v": str(cand), "t": False}
    # códigos que el OCR leyó mal ("4201010" sin la A): se toman del resumen del reporte si coinciden los dígitos
    codigos = list((res.resumen.get("codigos") or {}).keys())
    if codigos:
        for d in res.filas:
            crudo = d.get("codigo") or ""
            tok = re.search(r"[A-Z]?(\d{6,8})", crudo)
            if tok and tok.group(0) in codigos:
                continue
            m = tok or re.search(r"[A-Z]?(\d{6,8})", (d.get("descripcion") or "")[:12])
            if m:
                cand = [k for k in codigos if re.sub(r"\D", "", k) == m.group(1)]
                if len(cand) == 1:
                    d["codigo"] = crudo.replace(m.group(0), cand[0]) if tok else cand[0]
    if not res.resumen["codigos"] and not res.resumen["general"]:
        res.advertencias.append("No se encontraron los totales del reporte: el control no podrá verificarse.")
    return res


# ── Normalización de una fila → campos de la práctica ────────────────────────
def normalizar_fila(d: dict, tipo: str | None = None) -> dict:
    from .numeros import afiliado_numero, cod_practica

    notas: list[str] = []
    v = {k: a_decimal(d.get(k)) for k in CAMPOS_MONTO if k in d}
    tr = {k: truncado(d.get(k)) for k in CAMPOS_MONTO if k in d}

    # Reconstrucción de importes truncados: Total = Recargo + Saldo + Anticipo (+ Mutual)
    comps = [k for k in ("saldo", "anticipo", "recargo", "mutual") if k in d]
    if "total" in d and comps:
        suma = sum((v[k] for k in comps), Decimal("0"))
        trunc_comps = [k for k in comps if tr[k]]
        if tr["total"]:
            if coincide_truncado(suma, d["total"]):
                v["total"] = suma
                notas.append(f"Total reconstruido ({d['total']} → {suma}) como " + " + ".join(comps))
            else:
                notas.append(f"Total truncado en el PDF ({d['total']}) y no se pudo reconstruir")
        elif len(trunc_comps) == 1:
            k = trunc_comps[0]
            calc = v["total"] - sum((v[x] for x in comps if x != k), Decimal("0"))
            if coincide_truncado(calc, d[k]):
                v[k] = calc
                notas.append(f"{k.capitalize()} reconstruido ({d[k]} → {calc})")
        if any(tr[k] for k in comps) and v.get("total") is not None:
            for k in comps:
                if tr[k]:
                    notas.append(f"{k.capitalize()} truncado en el PDF ({d[k]}): se asumieron decimales en 0")

    total = v.get("total", Decimal("0"))
    tipo_imp = (d.get("tipo_imp") or "").strip().upper()
    if not tipo_imp:   # reporte de "Prácticas": el G/H viene en la columna "Tipo. Excep." (p. ej. "H X")
        m = re.search(r"\b(GE|G|H)\b", str(d.get("excepcion") or "").upper())
        tipo_imp = m.group(1) if m else ""
    if "honorario" in d or "gasto" in d:           # Ambulatorio: columnas propias
        honor = v.get("honorario", Decimal("0"))
        gasto = v.get("gasto", Decimal("0"))
        if tr.get("honorario") and not tr.get("gasto") and coincide_truncado(total - gasto, d["honorario"]):
            honor = total - gasto
        if tr.get("gasto") and not tr.get("honorario") and coincide_truncado(total - honor, d["gasto"]):
            gasto = total - honor
    elif tipo_imp.startswith("G"):                  # Prácticas Esp: fila de gasto (G / GE)
        honor, gasto = Decimal("0"), total
    else:                                           # H (honorario) o sin tipo: Total Fact. → honorario
        honor, gasto = total, Decimal("0")

    cant = a_decimal(d.get("cantidad"), default=Decimal("1")) or Decimal("1")

    # Código de práctica robusto (OCR: "<A4201010", "= MAXIMIL A4201010", o el código caído en la descripción)
    codigo = (d.get("codigo") or "").strip()
    descripcion = (d.get("descripcion") or "").strip()
    nombre = (d.get("afiliado_denominacion") or "").strip()
    patron = re.compile(r"(?<![\dA-Z])([A-Z]\d{7}|\d{6,8})(?!\d)")
    m = patron.search(codigo)
    if m:
        resto = (codigo[:m.start()] + " " + codigo[m.end():]).strip()
        codigo = m.group(1)
        sobra = " ".join(w for w in re.findall(r"[A-ZÁÉÍÓÚÑ]{3,}", resto))
        if sobra and sobra not in nombre:
            nombre = f"{nombre} {sobra}".strip()      # parte del nombre que cayó en la columna del código
    else:
        m = patron.search(descripcion)
        if m and m.start() <= 2:
            codigo, descripcion = m.group(1), descripcion[m.end():].strip()
    descripcion = re.sub(r"^[^\wÁÉÍÓÚÑ]+", "", descripcion)
    return {
        "rrn": (d.get("rrn") or "").strip() or None,
        "afiliado_numero": afiliado_numero(d.get("afiliado_numero")) or None,
        "afiliado_denominacion": nombre or None,
        "fecha_prestacion": _fecha(d.get("fecha") or ""),
        "codigo_original": codigo or None,
        "cod_practica": cod_practica(codigo, tipo) or None,
        "descripcion": descripcion[:300] or None,
        "tipo_importe": tipo_imp[:4] or None,
        "cantidad": cant,
        "honorario": honor,
        "gasto": gasto,
        "total": total,
        "anticipo": v.get("anticipo", Decimal("0")),
        "saldo": v.get("saldo", Decimal("0")),
        "coseguro": v.get("coseguro", Decimal("0")),
        "_notas": notas,
    }



# ── Identificación rápida (subida manual): solo el encabezado de la primera página ──
def identificar_reporte(data: bytes) -> dict:
    """CUIT, nombre del prestador y tipo de reporte leyendo solo el encabezado. En un PDF impreso (sin texto) se pasa
    por OCR únicamente la franja superior de la primera página (1-2 s), no el documento entero."""
    texto = ""
    ocr = False
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(data)
        try:
            pag = doc[0]
            texto = pag.get_textpage().get_text_range() or ""
            if not texto.strip():
                import pytesseract
                ocr = True
                img = pag.render(scale=200 / 72).to_pil().convert("L")   # el encabezado no necesita más
                img = img.crop((0, 0, img.width, int(img.height * 0.32)))
                texto = pytesseract.image_to_string(img, config="--psm 6")
        finally:
            doc.close()
    except Exception:
        pass
    cuit = None
    m = re.search(r"\[\s*([\d\s-]{11,16})\s*\]", texto)
    if m and len(re.sub(r"\D", "", m.group(1))) == 11:
        cuit = re.sub(r"\D", "", m.group(1))
    nombre = None
    m = re.search(r"\]\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ .,'-]{3,80}?)\s+(?:C[oóeé]digo|Consumos|Codigo)", texto)
    if m:
        nombre = m.group(1).strip()
    if not cuit:
        # Ambulatorio: "Prestador: 23164227669 LICCIARDI OSCAR ALFREDO Consumos: ..." (CUIT sin corchetes)
        m = re.search(r"Prestador:?\s*(\d{2}-?\d{8}-?\d)\b\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ .,'-]{3,80}?)?\s+"
                      r"(?:C[oóeé]digo|Consumos|Codigo)", texto)
        if m:
            cuit = re.sub(r"\D", "", m.group(1))
            nombre = nombre or (m.group(2) or "").strip() or None
    return {"cuit": cuit, "nombre": nombre, "tipo": detectar_tipo(texto), "ocr": ocr}


def _tokens_nombre(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", norm(t or ""))}


def buscar_profesional(perfiles: list[tuple[str, str]], cuit: str | None, nombre: str | None) -> str | None:
    """CUIT del profesional: exacto; si el OCR erró un dígito, el único CUIT a un dígito de distancia; si no, por
    nombre (todas las palabras del nombre cargado aparecen en el del reporte, y es el único)."""
    cuits = {c for c, _ in perfiles}
    if cuit and cuit in cuits:
        return cuit
    if cuit and len(cuit) == 11:
        cerca = [c for c in cuits if c and len(c) == 11 and sum(a != b for a, b in zip(c, cuit)) == 1]
        if len(cerca) == 1:
            return cerca[0]
    if nombre:
        tn = _tokens_nombre(nombre)
        cand = [c for c, n in perfiles if _tokens_nombre(n) and _tokens_nombre(n) <= tn]
        if len(cand) == 1:
            return cand[0]
    return None
