"""Respaldo: si Conexia no entrega el PDF de Ambulatorio, se baja el HTML y se parsea acá.
Heredado del bot anterior, con la conversión numérica corregida (antes: replace(',', '.'))."""
from __future__ import annotations

import re

from .parser_pdf import ResultadoParseo, detectar_tipo

AFIL_RE = re.compile(r"^\d{8,11}$")
FECHA_RE = re.compile(r"^\d{2}/\d{2}/\d{4}")
CODIGO_RE = re.compile(r"^[A-Z]?\d{6,8}$")
WEBP_RE = re.compile(r"^WEBP\d+$")


def _texto(data: bytes) -> str:
    for enc in ("utf-8", "latin-1", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return ""


def parsear_html(data: bytes) -> ResultadoParseo:
    from bs4 import BeautifulSoup

    res = ResultadoParseo()
    soup = BeautifulSoup(_texto(data), "lxml")
    res.texto = soup.get_text(" ", strip=True)
    res.tipo_detectado = detectar_tipo(res.texto[:600])
    m = re.search(r"(domicilio|direcci[oó]n)\s*:?\s*([^|]{5,120})", res.texto, re.I)
    if m:
        res.domicilio = m.group(2).strip()

    tokens = []
    for td in soup.find_all("td"):
        v = td.get_text(" ", strip=True).replace("\xa0", " ").strip()
        if v and len(v) < 200:
            tokens.append(v)
    i, n = 0, len(tokens)
    while i < n:
        t = tokens[i]
        if AFIL_RE.match(t) and i + 14 < n and FECHA_RE.match(tokens[i + 4]) and CODIGO_RE.match(tokens[i + 2]):
            g = lambda o: tokens[i + o]
            # [0]afil [1]nombre [2]cod [3]desc [4]fecha [5]rrn [6]manual [7]cant [8]anticipo
            # [9]saldo [10]mutual [11]total [12]imp_gastos [13]imp_honor [14]terminal
            res.filas.append({
                "afiliado_numero": g(0), "afiliado_denominacion": g(1), "codigo": g(2),
                "descripcion": g(3), "fecha": g(4), "rrn": g(5), "manual": g(6), "cantidad": g(7),
                "anticipo": g(8), "saldo": g(9), "mutual": g(10), "total": g(11), "gasto": g(12),
                "honorario": g(13), "_estrategia": "html",
                "_texto": " | ".join(tokens[i:i + 15]),
            })
            i += 15 if WEBP_RE.match(g(14)) else 14
            continue
        i += 1
    return res
