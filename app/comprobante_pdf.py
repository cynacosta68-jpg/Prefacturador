"""Lee los datos de un comprobante electrónico de ARCA/AFIP en PDF: tipo, punto de venta, número y concepto facturado.
No interpreta imágenes: un PNG o JPG (o un PDF escaneado) queda «sin leer» y los datos se completan a mano."""
import io
import re

TIPOS = {"1": "Factura A", "6": "Factura B", "11": "Factura C", "51": "Factura M", "2": "Nota de débito A", "7": "Nota de débito B", "12": "Nota de débito C",
         "3": "Nota de crédito A", "8": "Nota de crédito B", "13": "Nota de crédito C", "201": "Factura de crédito electrónica A",
         "206": "Factura de crédito electrónica B", "211": "Factura de crédito electrónica C", "203": "Nota de crédito electrónica A",
         "208": "Nota de crédito electrónica B", "213": "Nota de crédito electrónica C", "4": "Recibo A", "9": "Recibo B", "15": "Recibo C"}
RE_CORTE = re.compile(r"(subtotal\s*:|importe\s+neto|importe\s+otros|importe\s+total|cae\s*n|otros\s+tributos|comprobante\s+autorizado)", re.I)
# Palabras de la fila de encabezados del detalle (pueden salir partidas en varios renglones).
RE_ENCAB = re.compile(r"^(\s*(c[oó]digo|producto\s*/\s*servicio|cantidad|u\.?\s*medida|medida|u\.|precio\s*unit\.?|precio|unit\.?|%\s*bonif\.?|imp\.?\s*bonif\.?|bonif\.?|%|"
                      r"subtotal(\s*c/\s*iva)?|c/\s*iva|al[ií]cuota(\s*iva)?|iva)\s*)+$", re.I)
UNIDAD = r"(otras\s+unidades|otras|unidad(es)?|kilogramos|litros|metros|horas?|u\.)"
RE_NUMEROS = re.compile(r"(\s+(\d[\d.]*,\d{1,2}%?|\d+%|" + UNIDAD + r"))+\s*$", re.I)      # cantidades, unidad e importes al final del renglón
RE_SOLO_NUM = re.compile(r"^(\s*(\d{1,6}|\d[\d.]*,\d{1,2}%?|\d+%|" + UNIDAD + r"))+\s*$", re.I)  # renglón que solo trae código, cantidades o unidad


def _texto(contenido):
    from pypdf import PdfReader
    lector = PdfReader(io.BytesIO(contenido))
    if lector.is_encrypted:
        return ""
    return lector.pages[0].extract_text() or "" if lector.pages else ""      # la primera hoja es el original


def _concepto(texto):
    """Descripción del producto o servicio facturado: lo que sigue a la fila de encabezados del detalle, sin los importes."""
    m = re.search(r"producto\s*/\s*servicio", texto, re.I)
    if not m:
        return ""
    resto = texto[m.end():]
    corte = RE_CORTE.search(resto)
    cuerpo = resto[:corte.start()] if corte else resto[:700]
    lineas, empezo = [], False
    for l in cuerpo.replace("\xa0", " ").split("\n"):
        l = re.sub(r"\s+", " ", l).strip()
        if not l or (not empezo and RE_ENCAB.match(l)):
            continue
        empezo = True
        if RE_SOLO_NUM.match(l):
            continue
        l = RE_NUMEROS.sub("", " " + l).strip()
        l = re.sub(r"^\d{1,6}\s+(?=\D)", "", l)           # código al principio
        if l and not re.fullmatch(r"[\d.,%\s$-]+", l) and not RE_ENCAB.match(l):
            lineas.append(l)
    return " ".join(lineas)[:300]


def leer(contenido, ext):
    """→ {'estado': 'leido' | 'sin_leer', 'tipo', 'pto_venta', 'nro_comp', 'concepto'}."""
    r = {"estado": "sin_leer", "tipo": "", "letra": "", "pto_venta": "", "nro_comp": "", "concepto": "", "motivo": ""}
    if ext != "pdf":
        r["motivo"] = "Es una imagen: los datos no se pueden leer."
        return r
    try:
        texto = _texto(contenido)
    except Exception:
        r["motivo"] = "No se pudo abrir el PDF para leerlo."
        return r
    if not texto.strip():
        r["motivo"] = "El PDF no tiene texto (es un escaneo o una foto): los datos no se pueden leer."
        return r
    m = re.search(r"punto\s+de\s+venta:?\s*(\d{1,5})\s*comp\.?\s*nro\.?:?\s*(\d{1,8})\b", texto, re.I)
    if not m:                                # las etiquetas y los valores suelen salir en renglones distintos
        p = re.search(r"punto\s+de\s+venta", texto, re.I)
        m = re.search(r"\b(\d{4,5})\D{1,40}?(\d{8})\b", texto[p.end():p.end() + 260]) if p else None
    if not m:
        m = re.search(r"\b(\d{4,5})\s*-\s*(\d{8})\b", texto)
    if m:
        r["pto_venta"], r["nro_comp"] = str(int(m.group(1))).zfill(4), m.group(2).zfill(8)
    c = re.search(r"c[oó]d\.?\s*:?\s*0*(\d{1,3})\b", texto, re.I)
    if c and c.group(1) in TIPOS:
        r["tipo"] = TIPOS[c.group(1)]
    else:
        t = re.search(r"\b(nota\s+de\s+cr[eé]dito|nota\s+de\s+d[eé]bito|factura(\s+de\s+cr[eé]dito)?|recibo)\b[^\n]{0,60}?\b([ABCM])\b", texto, re.I)
        if t:
            r["tipo"] = f"{t.group(1).capitalize()} {t.group(3)}"
    lt = re.search(r"\b([ABCM])\s*\n?\s*c[oó]d\.?\s*:?\s*\d{1,3}\b", texto) or re.search(r"\b([ABCM])$", r["tipo"])
    if lt:
        r["letra"] = lt.group(1)
    r["concepto"] = _concepto(texto)
    if not (r["nro_comp"] or r["concepto"]):
        r["motivo"] = "No encontré el punto de venta ni el número en el texto del PDF."
    if r["nro_comp"] or r["concepto"]:
        r["estado"] = "leido"
    return r
