from decimal import Decimal as D

from app.seros.services.numeros import a_decimal, afiliado_numero, cod_practica, unir_fragmentos


def test_decimales_con_punto():
    assert a_decimal("83143.59") == D("83143.59")
    assert a_decimal("65107.") == D("65107.00")
    assert a_decimal("1,234.56") == D("1234.56")
    assert a_decimal("1.234.567") == D("1234567.00")
    assert a_decimal("1.234,56") == D("1234.56")
    assert a_decimal("1234,5") == D("1234.50")
    assert a_decimal("---") == D("0")
    assert a_decimal("(150.00)") == D("-150.00")
    assert a_decimal("abc", default=None) is None


def test_fragmentos_en_renglon_de_abajo():
    assert unir_fragmentos("83143.", "59") == "83143.59"
    assert a_decimal(unir_fragmentos("1.234", ",56")) == D("1234.56")
    assert unir_fragmentos("MARINA", "CRISTINA") == "MARINA CRISTINA"


def test_reglas_template():
    assert cod_practica("A0422801") == "042280"           # sin la letra, los 6 PRIMEROS dígitos
    assert cod_practica("A4201010", "AMBULATORIO") == "420101"
    assert cod_practica("490218") == "490218"
    assert afiliado_numero("96-05924201") == "05924201"
    assert afiliado_numero("63008166101") == "63008166101"
