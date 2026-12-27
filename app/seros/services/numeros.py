"""Conversión numérica robusta (problema 3).

Regla del negocio: el PUNTO es el separador decimal de los reportes de Conexia.
Además se toleran otros formatos que aparecen en la práctica:
    83143.59      → 83143.59
    65107.        → 65107.00      (punto final sin decimales)
    1,234.56      → 1234.56       (coma de miles)
    1.234.567     → 1234567       (varios puntos con grupos de 3 = miles)
    1.234,56      → 1234.56       (formato es-AR: si hay ambos, el último es decimal)
    1234,5        → 1234.50       (una sola coma con 1-2 decimales)
    ---, -, ''    → 0
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_VACIOS = {"", "-", "--", "---", "s/d", "n/a"}
_NUMERICO = re.compile(r"^[\d.,]+$")
FRAGMENTO_NUM = re.compile(r"^-?\$?[\d.,]+$")


def a_decimal(texto, default: Decimal | None = Decimal("0")) -> Decimal | None:
    if texto is None:
        return default
    if isinstance(texto, (int, float, Decimal)):
        return Decimal(str(texto)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    s = str(texto).strip().replace("\xa0", "").replace(" ", "").replace("$", "")
    if s.lower() in _VACIOS:
        return Decimal("0")
    negativo = False
    if s.startswith("(") and s.endswith(")"):
        negativo, s = True, s[1:-1]
    if s.startswith("-"):
        negativo, s = True, s[1:]
    if s.endswith("-"):
        negativo, s = True, s[:-1]
    s = s.rstrip(".,")  # "65107." → "65107"
    if not s or not _NUMERICO.match(s):
        return default

    tiene_p, tiene_c = "." in s, "," in s
    if tiene_p and tiene_c:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        mil = "," if dec == "." else "."
        s = s.replace(mil, "").replace(dec, ".")
    elif tiene_c:
        partes = s.split(",")
        if len(partes) == 2 and 1 <= len(partes[1]) <= 2:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    elif tiene_p:
        partes = s.split(".")
        if len(partes) > 2:
            if all(len(x) == 3 for x in partes[1:]):
                s = s.replace(".", "")
            else:
                # "13076.0013076.00": dos importes pegados, no un número. Nunca se interpreta (daría miles de
                # millones); queda sin valor y el control de totales lo marca.
                return default
    try:
        v = Decimal(s)
    except InvalidOperation:
        return default
    v = v.quantize(Decimal("0.01"), ROUND_HALF_UP)
    return -v if negativo else v


def es_numerico(tok: str) -> bool:
    return bool(FRAGMENTO_NUM.match(tok.strip())) if tok else False


def _completo(t: str) -> bool:
    t = t.strip().rstrip("-")
    return "." in t and len(t.rsplit(".", 1)[1]) == 2


def unir_fragmentos(a: str, b: str) -> str:
    """Une un valor partido en dos renglones del PDF.
    Números: '83143.' + '59' → '83143.59' ; '1.234' + ',56' → '1.234,56' (sin espacio).
    Texto: 'MARINA' + 'CRISTINA' → 'MARINA CRISTINA'."""
    a, b = a.strip(), b.strip()
    if not a:
        return b
    if not b:
        return a
    if es_numerico(a) and es_numerico(b):
        # un importe que ya está completo (con 2 decimales) no tiene continuación: el fragmento es de otra línea
        if _completo(a) or _completo(b) and "." in a:
            return a
        return a + b
    return f"{a} {b}"


def solo_digitos(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def cod_practica(codigo, tipo: str | None = None) -> str:
    """Código de práctica para EVWEB (6 dígitos).
    • Ambulatorio: se quita la letra y se toman los 6 PRIMEROS dígitos: 'A4201010' → '420101'.
    • Prácticas: sus códigos ya son de 6 dígitos ('493069'); si vinieran más largos, los 6 últimos."""
    d = solo_digitos(codigo)
    if not d:
        return ""
    if tipo == "AMBULATORIO" or re.match(r"^\s*[A-Za-z]\d{7}\s*$", str(codigo or "")):
        return d[:6]
    return d[-6:]


def afiliado_numero(doc) -> str:
    """'96-25338064' → '25338064' (número de documento). '63008166101' queda igual.
    Se conserva como texto para no perder ceros a la izquierda."""
    s = str(doc or "").strip()
    if "-" in s:
        s = s.split("-")[-1]
    return solo_digitos(s)
