"""PDFs de prueba que replican la GEOMETRÍA de los reportes reales de Conexia (posiciones medidas sobre
reportes verdaderos), con datos ficticios. Los reportes reales tienen datos de pacientes: NO se suben al
repositorio (.gitignore excluye *.pdf).

Ambulatorio: encabezado en 2 renglones, importes partidos ("10076.0" + "0"), nombres partidos, una fila
             que continúa en la página siguiente, resumen por código y Total General.
Prácticas Esp.: filas H y G por práctica, importes TRUNCADOS ("115095." en vez de "115095.54"),
             Total General parciales por página, resumen por código con importes completos.
"""
from __future__ import annotations

import io

from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

F = 8.5


class _Hoja:
    def __init__(self, ancho, alto=700):
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=(ancho, alto), invariant=1)
        self.alto = alto

    def t(self, x, top, texto, size=F):
        self.c.setFont("Helvetica", size)
        self.c.drawString(x, self.alto - top - size * 0.78, str(texto))

    def palabras(self, x, texto, size=F):
        """Palabras sueltas con el espacio normal de la fuente (como las imprime Conexia)."""
        out = []
        for p in texto.split():
            out.append((x, p))
            x += stringWidth(p, "Helvetica", size) + stringWidth(" ", "Helvetica", size)
        return out

    def fila(self, top, items):
        for x, texto in items:
            self.t(x, top, texto)

    def nueva(self):
        self.c.showPage()

    def pdf(self) -> bytes:
        self.c.save()
        return self.buf.getvalue()


# ── AMBULATORIO ─────────────────────────────────────────────────────────────
def _amb_encabezado(h: _Hoja, top0: float):
    h.t(15, 25, "Prestador: [20239853162] PEREZ JUAN CARLOS")
    h.t(426, 25, "Código Interno: 0000003974")
    h.t(613, 25, "Consumos: Practicas / Medicamentos")
    h.t(16, 43, "Tipo Prestador: 1")
    h.t(224, 43, "Número Prestador: 2363")
    h.t(18, 62, "Operador: PEREZJ")
    h.t(535, 62, "Rango de Fechas: 01/08/2026 hasta:31/08/2026")
    h.t(18, 83, "Resultado de la búsqueda")
    h.fila(top0, [(35.6, "Nº"), (103, "Nombre"), (182, "Código"), (260.2, "Descripción"), (363.4, "Fecha"),
                  (417.8, "RRN"), (457.4, "Ma"), (484.2, "Nro"), (513, "Cant"), (546.2, "Anti"), (581.2, "Saldo"),
                  (617, "Mutual"), (665.8, "Total"), (713.5, "Imp"), (751.5, "Imp"), (785.2, "Terminal")])
    h.fila(top0 + 10.8, [(24, "Afiliado"), (103.5, "Afiliado"), (187.8, "PPM"), (276.2, "PPM"), (454.8, "nual"),
                         (478.8, "Orden"), (545.8, "cipo"), (654.8, "Facturado"), (706.2, "Gastos"),
                         (746.2, "Honor")])


def _amb_fila(h, top, afil, nombre_items, fecha, rrn):
    h.fila(top, [(15, afil)] + nombre_items +
           [(177, "A4201010"), (222, "CONSULTA"), (273.5, "MEDICA."), (354, fecha), (405, rrn), (459, "Si"),
            (520.5, "1"), (538.7, "3000.00"), (577.2, "10076.0"), (622.7, "0.00"), (657.7, "13076.00"),
            (712.7, "0.00"), (743.2, "13076.0"), (779, "WEBP000")])


def pdf_ambulatorio() -> bytes:
    h = _Hoja(842)
    h.t(19.4, 10, "Totales Web - Reporte de Facturación", 11)
    _amb_encabezado(h, 153.9)
    h.t(18.1, 183.6, "Ámbito:")
    h.t(81, 182.5, "Ambulatorio")
    h.t(15, 205.6, "Prestador:")
    h.t(85, 205.5, "ROCA 255 - B. PUEYRREDON - 2023985316201")
    filas = [("30008287", h.palabras(67, "BAEZ CARLA LORENA"), None),
             ("38051457", h.palabras(67, "BARRIENTOS MIRIAM"), "DENISE"),
             ("25280521", h.palabras(67, "KYSA LAURA ESTER"), None)]
    top = 223.9
    for i, (afil, nom, extra) in enumerate(filas):
        _amb_fila(h, top, afil, nom, f"1{i + 2}/08/2026", f"15718743{i}")
        abajo = [(591, "0"), (757, "0"), (779, "1")] + ([(67, extra)] if extra else [])
        h.fila(top + 10.8, abajo)
        top += 24
    # última fila de la página: su continuación ("SELENE A" y los decimales) sale en la página 2
    _amb_fila(h, 631.9, "52974310", h.palabras(67, "DOJORTI PACHECO"), "27/08/2026", "157928543")
    h.t(378.3, 662.3, "Página 1 de 2")
    h.nueva()
    _amb_encabezado(h, 117.7)
    h.fila(143.9, h.palabras(67, "SELENE A") + [(591, "0"), (757, "0")])
    h.fila(159.9, [(129, "ROCA 255 - B. PUEYRREDON - 2023985316201"), (518, "4"), (536.2, "12000.00"),
                   (577.2, "40304."), (622.7, "0.00"), (655.2, "52304.00"), (712.7, "0.00"), (743.2, "52304.")])
    h.fila(164.1, [(18.1, "Totales"), (59.6, "Prestador:")])
    h.fila(170.7, [(588.5, "00"), (754.5, "00")])
    h.fila(213.9, [(439.8, "Cantidad"), (492, "Anticipo"), (552.8, "Saldo"), (605.5, "Mutual"), (667.2, "Total"),
                   (719.5, "Importe"), (778, "Importe")])
    h.fila(220.1, [(18.1, "Total"), (47.4, "General:")])
    h.fila(224.7, [(656.2, "Facturado"), (720.7, "Gastos"), (770.5, "Honorarios")])
    h.fila(240.9, [(454, "4"), (491.2, "12000.00"), (543.7, "40304.00"), (611.2, "0.00"), (656.7, "52304.00"),
                   (727.2, "0.00"), (773.2, "52304.00")])
    h.t(15, 273.3, "Totales por Facturación")
    h.fila(372.9, [(54.5, "Código"), (235.2, "Descripción"), (407.8, "Cantidad"), (470, "Anticipo"),
                   (535.4, "Saldo"), (595.5, "Mutual"), (660.2, "Total"), (716, "Importe"), (779, "Importe")])
    h.fila(383.7, [(60.2, "PPM"), (251.2, "PPM"), (649.2, "Facturado"), (717.2, "Gastos"), (771.5, "Honorarios")])
    h.fila(405.4, [(50, "A4201010"), (100, "CONSULTA MEDICA."), (430, "4"), (474, "12000.00"), (536, "40304.00"),
                   (602, "0.00"), (650, "52304.00"), (725, "0.00"), (775, "52304.00")])
    h.t(378.3, 662.3, "Página 2 de 2")
    return h.pdf()


# ── PRÁCTICAS ESP ───────────────────────────────────────────────────────────
def _esp_encabezado(h: _Hoja, top0: float):
    h.t(18.1, 62.3, "Prestador: [20136279263] GOMEZ MARCELO")
    h.t(634, 62.3, "Codigo Interno: 0000016406")
    h.t(810.5, 62.1, "Consumos:Practicas medicas")
    h.t(18.1, 82.3, "Operador: GOMEZM")
    h.t(668.3, 82.3, "Rango de Fechas: 01/09/2026 hasta: 28/09/2026")
    h.t(18.1, 104.6, "Resultado de la búsqueda")
    h.fila(top0, [(484.8, "Cant."), (528.5, "Recargo"), (583.2, "Saldo"), (624, "Anticipo")]
           + h.palabras(675, "Total Fact.") + [(743, "Tipo"), (789.8, "Forma"), (839, "Prog."), (880, "Excep.")])
    h.fila(top0 + 4, [(37.2, "RRN")] + h.palabras(92, "Tipo y Nro.") + h.palabras(196.2, "Nombre Afiliado")
           + [(290, "Codigo"), (335, "Compl.")] + h.palabras(388.8, "Fecha y hora") + [(927.5, "Coseguro")])
    h.fila(top0 + 10.8, [(529, "Práctica"), (743.2, "Imp."), (792.5, "Pago"), (839, "Espec.")])
    h.fila(top0 + 14.8, [(107, "Doc"), (290, "PPM")])


LINEAS_ESP = [("493036", "GE", "78600.54", "36495.0", "115095.", "36495.0"),
              ("493036", "H", "30873.90", "0.00", "30873.9", "0.00"),
              ("493068", "G", "100707.6", "126195.", "226902.", "126195."),
              ("493068", "H", "277865.1", "0.00", "277865.", "0.00")]


def _esp_filas(h, top, rrn, doc, nombre, fecha, hora):
    for cod, tipo, saldo, ant, tot, cos in LINEAS_ESP:  # tal como los imprime Conexia (truncados)
        h.fila(top, [(17, rrn), (82, doc)] + h.palabras(165, nombre) + [(290, cod), (350, "---"), (380, fecha), (432.8, hora),
                     (498.2, "1"), (531.3, "0.00"), (570, saldo), (625, ant), (677, tot), (746, tipo),
                     (797.7, "E"), (935, cos)])
        top += 21
    return top


def pdf_practicas_esp() -> bytes:
    h = _Hoja(980)
    h.t(19.4, 25, "Totales Web - Transacciones", 11)
    _esp_encabezado(h, 120.9)
    h.fila(160.6, [(18.1, "Domicilio:"), (95, "MITRE 860 - 2013627926302")])
    top = _esp_filas(h, 180, "159339721", "96-17129570", "ARIAS FERNANDO", "24/09/2026", "12:09")
    h.fila(top + 10, [(485.8, "Cantidad"), (558, "Recargo"), (633.2, "Saldo"), (694, "Anticipo"), (792.8, "Total")])
    h.fila(top + 16, [(18.1, "Total"), (47.4, "General:")])
    h.fila(top + 21, [(558.5, "Práctica"), (781.8, "Facturado")])
    h.fila(top + 34, [(499.4, "4"), (565.8, "0.00"), (625.4, "488047.1"), (694.4, "162690."), (779.9, "650737.1")])
    h.t(378.3, 662.3, "Página 1 de 3")
    h.nueva()
    _esp_encabezado(h, 120.9)
    top = _esp_filas(h, 166.4, "158159494", "96-16364182", "GARCES RAUL", "01/09/2026", "11:09")
    h.fila(top + 2, [(18.1, "Total"), (47.4, "Domicilio:"), (130, "MITRE 860 - 2013627926302"), (506.9, "8"),
                     (540.8, "0.00"), (572.9, "976094.28325380.0"), (672.1, "1301474."), (931, "325380.")])
    h.fila(top + 25, [(485.8, "Cantidad"), (558, "Recargo"), (633.2, "Saldo"), (694, "Anticipo"), (792.8, "Total")])
    h.fila(top + 31, [(18.1, "Total"), (47.4, "General:")])
    h.fila(top + 36, [(558.5, "Práctica"), (781.8, "Facturado")])
    h.fila(top + 49, [(499.4, "8"), (565.8, "0.00"), (625.4, "976094.2"), (693, "325380"), (779.9, "1301474.2")])
    h.t(378.3, 662.3, "Página 2 de 3")
    h.nueva()
    h.t(19.4, 25, "Totales Web - Transacciones", 11)
    h.fila(161.4, [(29, "PPM"), (163.7, "Descripcion"), (343.8, "Cantidad")] + h.palabras(423.5, "Importe Gasto")
           + [(517, "Importe"), (598.5, "Anticipo"), (689.5, "Recargo")] + h.palabras(775.8, "Total Facturado")
           + [(895.2, "Saldo")])
    h.fila(172.9, [(29, "Codigo"), (509.5, "Honorarios"), (690, "Práctica")])
    h.fila(219.5, [(25, "493036"), (95, "Uroflujometria"), (363.7, "2"), (416, "230191.08"), (510.4, "61747.80"),
                   (603, "72990.00"), (673, "0.00"), (787, "291938.88"), (879, "218948.88")])
    h.fila(240.5, [(25, "493068"), (95, "VIDEOCISTOSCOPIA CON CISTOSCOPIO"), (363.7, "2"), (416, "453805.20"),
                   (507.6, "555730.20"), (603, "252390.00"), (673, "0.00"), (787, "1009535.40"), (879, "757145.40")])
    h.fila(262.3, [(540.8, "Cantidad"), (608, "Recargo"), (702.8, "Total"), (791, "Anticipo"), (901.2, "Saldo")])
    h.fila(272.2, [(17.8, "Total"), (44.5, "General:")])
    h.fila(275.2, [(608.5, "Práctica"), (691.8, "Facturado")])
    h.fila(289.5, [(557.2, "4"), (619.8, "0.00"), (693.6, "1301474.28"), (791.9, "325380.00"), (894.4, "976094.28")])
    h.t(378.3, 662.3, "Página 3 de 3")
    return h.pdf()
