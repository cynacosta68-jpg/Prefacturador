"""Prueba de punta a punta: login → base → job agrupado → PDFs → análisis sin duplicados →
edición con versiones → aprobación → template → deshacer → historial.
Uso: pytest -q   (usa SQLite temporal; no toca Conexia)."""
import io
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

_tmp = tempfile.mkdtemp()
os.environ.update({
    "DATA_DIR": _tmp, "SEROS_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    "ADMIN_USER": "admin", "ADMIN_PASSWORD": "clave-de-prueba-123", "SEROS_WORKER_ENABLED": "false",
    "COOKIE_SECURE": "0",
})

import openpyxl  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402  (el Prefacturador, con S.E.R.O.S. montado en /seros)


class _Cliente(TestClient):
    """Las rutas de S.E.R.O.S. cuelgan de /seros; el ingreso es el del Prefacturador."""

    def request(self, method, url, **kw):
        return super().request(method, url if url.startswith("/pf/") else "/seros" + url, **kw)

    def pf(self, method, url, **kw):
        return super().request(method, url, **kw)


TestClient = _Cliente  # noqa: F811
from tests.seros.pdf_sintetico import pdf_ambulatorio, pdf_practicas_esp  # noqa: E402

H = {"X-Requested-With": "seros"}


def _base_xlsx() -> bytes:
    real = Path(os.getenv("BASE_XLSX", "/mnt/project/Base_de_datos_usuarios_2026.xlsx"))
    if real.exists():
        return real.read_bytes()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Profesional", "Matricula", "CUIT", "Categoria", "Especialidad", "Cuenta", "Usuario Conexia",
               "Clave Conexia"])
    ws.append(["ABOUZED, Roberto Alfredo", 971, 20136279263, "B", "NEUMO", "C224", "ABOUZEDRO", "x1"])
    ws.append(["OTRO, Medico", 1, 20111111112, "B", "X", "C999", "valle", "x2"])
    ws.append(["TERCERO, Medico", 2, 20222222223, "B", "X", "C998", "valle", "x2"])
    ws.append(["SIN, Datos", 3, 20333333334, "B", "X", "C997", "Sin datos encontrados", "Sin datos encontrados"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_flujo_completo():
    with TestClient(app) as c:
        assert c.get("/api/me").status_code == 401                      # sin sesión del Prefacturador no se entra
        assert c.post("/api/login", json={"usuario": "admin", "clave": "x"}).status_code == 410   # ya no hay ingreso propio
        assert c.pf("POST", "/api/login", json={"usuario": "admin", "clave": "mala"}).status_code == 401
        assert c.pf("POST", "/api/login", json={"usuario": "admin", "clave": "clave-de-prueba-123"}).status_code == 200
        from app import db as _pf
        with _pf.tx() as _c:
            _c.execute("UPDATE usuarios SET debe_cambiar=0")
        assert c.get("/api/me").json()["rol"] == "admin"
        # CSRF: sin cabecera propia, rechaza
        assert c.put("/api/estado", json={"estado": {}}).status_code == 403

        r = c.post("/api/usuarios/importar", files={"file": ("base.xlsx", _base_xlsx())}, headers=H)
        assert r.status_code == 200, r.text
        st = r.json()
        assert st["sin_credenciales"] >= 1
        profs = c.get("/api/profesionales").json()
        abouzed = next(p for p in profs if p["cuit"] == "20136279263")
        assert abouzed["cuenta"] == "C224"
        det = c.get(f"/api/profesionales/{abouzed['id']}").json()
        assert det["detalle_accesos"] and "clave" not in det["detalle_accesos"][0] and "clave_cifrada" not in det["detalle_accesos"][0]

        # Job agrupado por credencial (todas las tareas de un mismo usuario de Conexia, seguidas)
        j = c.post("/api/facturacion/iniciar", json={"tipo": "PRACTICAS_ESP", "periodo": "2026-08"}, headers=H).json()
        tareas = c.get(f"/api/facturacion/jobs/{j['id']}").json()["detalle_tareas"]
        grupos = [t["grupo"] for t in tareas]
        vistos = []
        for g in grupos:
            if not vistos or vistos[-1] != g:
                assert g not in vistos, "las tareas de una credencial deben ir juntas"
                vistos.append(g)
        # iniciar de nuevo el mismo tipo/período reanuda, no duplica
        j2 = c.post("/api/facturacion/iniciar", json={"tipo": "PRACTICAS_ESP", "periodo": "2026-08"}, headers=H).json()
        assert j2["id"] == j["id"] and j2["reanudado"]
        c.post(f"/api/facturacion/jobs/{j['id']}/cancelar", headers=H)

        # PDFs manuales: el de Ambulatorio subido desde la solapa Prácticas Esp se carga como Ambulatorio (el tipo
        # lo define el encabezado del reporte), así no queda sin analizar ni bloqueado como duplicado
        r = c.post("/api/archivos/subir", data={"tipo": "PRACTICAS_ESP", "periodo": "2026-08"},
                   files=[("files", ("esp.pdf", pdf_practicas_esp(), "application/pdf")),
                          ("files", ("amb.pdf", pdf_ambulatorio(), "application/pdf"))], headers=H)
        assert [x["tipo"] for x in r.json()["creados"]] == ["PRACTICAS_ESP", "AMBULATORIO"]
        # un reporte que quedó cargado con el tipo equivocado y sin prácticas (versiones anteriores): al subirlo de
        # nuevo no se rechaza por duplicado, se corrige el tipo y queda listo para analizar
        from app.seros.db import SessionLocal as _SL
        from app.seros.models import Archivo as _A
        with _SL() as db:
            a = db.query(_A).filter_by(tipo="AMBULATORIO").one()
            a.tipo, a.analizado, a.advertencias = "PRACTICAS_ESP", True, ["no se analizó para no mezclar datos"]
            db.commit()
        r = c.post("/api/archivos/subir", data={"tipo": "PRACTICAS_ESP", "periodo": "2026-08"},
                   files=[("files", ("amb.pdf", pdf_ambulatorio(), "application/pdf"))], headers=H).json()
        assert not r["rechazados"] and [x["tipo"] for x in r["reactivados"]] == ["AMBULATORIO"]
        amb_id = r["reactivados"][0]["id"]
        amb = c.post("/api/practicas/analizar", json={"tipo": "AMBULATORIO", "periodo": "2026-08", "esperar": True},
                     headers=H).json()
        assert amb["nuevas"] > 0, amb
        # con prácticas ya extraídas sí es un duplicado
        r = c.post("/api/archivos/subir", data={"tipo": "PRACTICAS_ESP", "periodo": "2026-08"},
                   files=[("files", ("amb.pdf", pdf_ambulatorio(), "application/pdf"))], headers=H)
        assert r.json()["rechazados"][0]["motivo"].startswith("Ya estaba cargado (duplicado) en Ambulatorio")
        # (el resto de la prueba sigue solo con Prácticas Esp.)
        assert c.delete(f"/api/archivos/{amb_id}", params={"con_practicas": True},
                        headers=H).status_code == 200

        an = c.post("/api/practicas/analizar", json={"tipo": "PRACTICAS_ESP", "periodo": "2026-08", "esperar": True}, headers=H).json()
        assert an["nuevas"] == 8, an
        # modificación masiva: varios campos a la vez, solo para las filas elegidas (cuenta propia incluida)
        fs = c.get("/api/practicas", params={"tipo": "PRACTICAS_ESP", "por_pagina": 0}).json()["filas"]
        dos, resto = [f["id"] for f in fs[:2]], fs[2]
        antes = {f["id"]: (f["honorario"], f["gasto"], f["observaciones"], f["cuenta"]) for f in fs}
        r = c.post("/api/practicas/bulk", json={"accion": "editar", "ids": dos, "cambios": {
            "cuenta": "c777", "observaciones": "masiva", "gasto": "0"}, "importe_reporte_a": "honorario"}, headers=H).json()
        assert r["procesadas"] == 2, r
        fs2 = {f["id"]: f for f in c.get("/api/practicas", params={"tipo": "PRACTICAS_ESP", "por_pagina": 0}).json()["filas"]}
        for i in dos:
            f = fs2[i]
            assert f["cuenta"] == "C777" and f["cuenta_propia"] and f["observaciones"] == "masiva"
            assert f["honorario"] == f["total_fact"] and f["gasto"] == 0 and f["total"] == f["total_fact"]
        f = fs2[resto["id"]]
        assert (f["honorario"], f["gasto"], f["observaciones"], f["cuenta"]) == antes[resto["id"]] and not f["cuenta_propia"]
        # un valor inválido no guarda nada a medias
        assert c.post("/api/practicas/bulk", json={"accion": "editar", "ids": dos, "cambios": {
            "observaciones": "x", "honorario": "abc"}}, headers=H).status_code == 422
        assert c.get(f"/api/practicas/{dos[0]}/versiones").json()["practica"]["observaciones"] == "masiva"
        # se deja todo como estaba (vaciar la cuenta = volver a la del profesional)
        for i in dos:
            v = c.get(f"/api/practicas/{i}/versiones").json()
            assert v["versiones"][0]["accion"] == "edicion_masiva"
            c.patch(f"/api/practicas/{i}", json={"cuenta": "", "observaciones": antes[i][2] or "",
                                                 "honorario": antes[i][0], "gasto": antes[i][1]}, headers=H)
        fs3 = c.get("/api/practicas", params={"tipo": "PRACTICAS_ESP", "por_pagina": 0}).json()["filas"]
        assert {f["id"]: (f["honorario"], f["gasto"], f["observaciones"], f["cuenta"]) for f in fs3} == antes

        # re-análisis forzado: 0 nuevas, 8 duplicadas
        an2 = c.post("/api/practicas/analizar", json={"tipo": "PRACTICAS_ESP", "periodo": "2026-08", "forzar": True, "esperar": True},
                     headers=H).json()
        assert an2["nuevas"] == 0 and an2["duplicadas"] == 8

        ctrl = c.get("/api/control", params={"tipo": "PRACTICAS_ESP"}).json()
        assert [x["estado"] for x in ctrl if x["filas"]] == ["OK"]

        # ── regla Saldo: simulamos un reporte cuyo resumen de honorarios cuadra con Saldo y no con Total Fact.
        from decimal import Decimal as D

        from app.seros.db import SessionLocal
        from app.seros.models import Archivo, Practica
        aid = ctrl[0]["archivo_id"]
        with SessionLocal() as db:
            h = db.query(Practica).filter_by(archivo_id=aid, tipo_importe="H", codigo_original="493036").all()
            for p in h:                       # H con anticipo: Total Fact. 30873.90 = Saldo 25873.90 + Anticipo 5000
                p.saldo, p.anticipo = D("25873.90"), D("5000.00")
            a = db.get(Archivo, aid)
            res = dict(a.resumen_reporte)
            cod = dict(res["codigos"]["493036"])
            cod["honorario"] = {"v": str(D("25873.90") * len(h)), "t": False}   # el reporte suma honorarios por Saldo
            cod["saldo"] = {"v": str(D(cod["saldo"]["v"]) - D("5000") * len(h)), "t": False}
            cod["anticipo"] = {"v": str(D(cod["anticipo"]["v"]) + D("5000") * len(h)), "t": False}
            res["codigos"] = dict(res["codigos"], **{"493036": cod})
            res["general"] = {k: v for k, v in res["general"].items() if k in ("total",)}
            a.resumen_reporte = res
            db.commit()
        assert c.get(f"/api/archivos/{aid}/control").json()["estado"] == "DIFERENCIA"
        r = c.post("/api/control/criterio-saldo", json={"periodo": "2026-08"}, headers=H).json()
        assert r == {"reportes": 1, "cambiadas": 4, "ahora_coinciden": 1, "siguen_con_diferencia": 0}, r
        ph = next(p for p in c.get("/api/practicas", params={"tipo": "PRACTICAS_ESP", "q": "", "por_pagina": 0}).json()["filas"]
                  if p["tipo_importe"] == "H" and p["codigo_original"] == "493036")
        assert ph["honorario"] == 25873.9 and ph["total"] == 25873.9 and ph["total_fact"] == 30873.9
        pp = c.get("/api/practicas/por-profesional", params={"periodo": "2026-08"}).json()
        assert pp["filas"][0]["esp_total"] == round(1301474.28 - 5000 * 2, 2)   # Total Fact. no se suma
        # volver al criterio Total Fact.
        r = c.post(f"/api/archivos/{aid}/criterio", json={"criterio": "TOTAL_FACT"}, headers=H).json()
        assert r["cambiadas"] == 4
        with SessionLocal() as db:            # restauramos el escenario original para el resto del test
            for p in db.query(Practica).filter_by(archivo_id=aid, tipo_importe="H", codigo_original="493036"):
                p.saldo, p.anticipo = D("30873.90"), D("0")
            a = db.get(Archivo, aid)
            from app.seros.services.parser_pdf import parsear_pdf
            a.resumen_reporte = parsear_pdf(a.contenido).resumen
            db.commit()
        assert c.get(f"/api/archivos/{aid}/control").json()["estado"] == "OK"

        # reporte ya cargado con importes mal leídos → "Ajustar al importe unitario" lo corrige sin duplicar
        with SessionLocal() as db:
            for p in db.query(Practica).filter_by(archivo_id=aid, codigo_original="493068"):
                p.total_fact = (p.total_fact / 10).quantize(D("1"))     # como lo dejaba el corte de impresión
                p.gasto, p.honorario = ((p.total_fact, D(0)) if p.tipo_importe == "G" else (D(0), p.total_fact))
                p.total = p.gasto + p.honorario
            db.commit()
        assert c.get(f"/api/archivos/{aid}/control").json()["estado"] == "DIFERENCIA"
        r = c.post("/api/control/ajustar-unitario", json={"periodo": "2026-08"}, headers=H).json()
        assert r["reportes"] == 1 and r["ahora_coinciden"] == 1 and r["cambiadas"] == 4, r
        det = c.get(f"/api/archivos/{aid}/control").json()
        assert det["estado"] == "OK" and any(x["campo"] == "unitario" and x["ok"] for x in det["checks"])
        assert len(c.get("/api/practicas", params={"tipo": "PRACTICAS_ESP", "por_pagina": 0}).json()["filas"]) == 8

        # "Revisar información cargada": datos guardados con una versión anterior del lector
        with SessionLocal() as db:
            ps = db.query(Practica).filter_by(archivo_id=aid).order_by(Practica.id).all()
            db.delete(ps[0])                                  # una línea que el lector anterior se salteó
            ps[1].dedup_key = "clave-vieja"                    # guardada con otra clave...
            ps[1].total_fact, ps[1].gasto, ps[1].honorario, ps[1].total = D("1"), D("1"), D("0"), D("1")  # ...y mal leída
            extra = Practica(tipo="PRACTICAS_ESP", periodo="2026-08", estado="PENDIENTE", archivo_id=aid,
                             cuit=ps[1].cuit, rrn="999", codigo_original="493036", tipo_importe="H",
                             total=D("10"), total_fact=D("10"), honorario=D("10"), dedup_key="sobrante")
            db.add(extra)                                     # una que el PDF no tiene
            db.commit()
        rv = c.post("/api/control/revisar", json={"periodo": "2026-08", "esperar": True}, headers=H).json()
        assert rv["agregadas"] == 1 and rv["actualizadas"] == 1 and rv["sobrantes"] == 1, rv
        assert c.get("/api/control/revision").json()["estado"] == "finalizado"
        filas = c.get("/api/practicas", params={"tipo": "PRACTICAS_ESP", "por_pagina": 0}).json()["filas"]
        assert len(filas) == 9                                # 8 del PDF + la sobrante (marcada, no borrada)
        sob = next(f for f in filas if f["rrn"] == "999")
        assert "No figura al releer" in sob["observaciones"]
        assert c.get(f"/api/archivos/{aid}/control").json()["estado"] == "DIFERENCIA"   # la sobrante descuadra
        c.post("/api/practicas/bulk", json={"ids": [sob["id"]], "accion": "eliminar"}, headers=H)
        assert c.get(f"/api/archivos/{aid}/control").json()["estado"] == "OK"
        # una práctica del reporte eliminada por error: el detalle la muestra y avisa que restaurándola coincide
        otra = next(f for f in filas if f["rrn"] != "999")
        c.post("/api/practicas/bulk", json={"ids": [otra["id"]], "accion": "eliminar"}, headers=H)
        det = c.get(f"/api/archivos/{aid}/control").json()
        assert det["estado"] == "DIFERENCIA" and det["coincide_restaurando"]
        assert otra["id"] in [e["id"] for e in det["eliminadas"]]
        c.post("/api/practicas/bulk", json={"ids": [otra["id"]], "accion": "restaurar"}, headers=H)
        assert c.get(f"/api/archivos/{aid}/control").json()["estado"] == "OK"
        rv = c.post("/api/control/revisar", json={"periodo": "2026-08", "esperar": True}, headers=H).json()
        assert rv["actualizadas"] == rv["agregadas"] == 0 and rv["coinciden"] >= 1   # segunda pasada: nada que tocar

        pend = c.get("/api/practicas", params={"tipo": "PRACTICAS_ESP", "estado": "PENDIENTE"}).json()["filas"]
        g = next(p for p in pend if p["codigo_original"] == "493068" and p["tipo_importe"] == "G")
        assert g["gasto"] == 226902.6 and g["domicilio"] == "MITRE 860" and g["control"] == "OK"
        assert g["afiliado_numero"] in ("17129570", "16364182") and "reconstruido" in (g["observaciones"] or "")

        # un importe mal cargado rompe el control...
        r = c.patch(f"/api/practicas/{g['id']}", json={"gasto": "22690.26"}, headers=H)
        assert r.json()["version"] == 3      # 1 extraída, 2 ajuste unitario (reproceso), 3 esta edición
        det = c.get(f"/api/archivos/{g['archivo_id']}/control").json()
        assert det["estado"] == "DIFERENCIA"
        ids = [p["id"] for p in pend]
        assert c.post("/api/practicas/bulk", json={"ids": ids, "accion": "aprobar"}, headers=H).json()["procesadas"] == 8
        prev = c.post("/api/templates/preparar", json={}, headers=H).json()
        assert prev["control"]["bloqueado"]
        todos = [f["_practica_id"] for f in prev["filas"]]
        assert c.post("/api/templates/aceptar", json={"ids": todos}, headers=H).status_code == 409
        assert c.post("/api/templates/aceptar", json={"ids": todos, "forzar": True, "motivo": "corto"},
                      headers=H).status_code == 409
        # ...y restaurar la versión original lo vuelve a dejar OK
        c.post(f"/api/practicas/{g['id']}/restaurar-version", json={"version": 2}, headers=H)
        vs = c.get(f"/api/practicas/{g['id']}/versiones").json()["versiones"]
        assert [v["version"] for v in vs] == [5, 4, 3, 2, 1]  # extraída, ajuste, edición, aprobación, restauración
        # "Eliminar" en Facturación a emitir → vuelve a Administración
        c.post("/api/practicas/bulk", json={"ids": [ids[-1]], "accion": "devolver"}, headers=H)
        assert len(c.get("/api/practicas", params={"estado": "APROBADA"}).json()["filas"]) == 7
        c.post("/api/practicas/bulk", json={"ids": [ids[-1]], "accion": "aprobar"}, headers=H)

        # listado paginado con sumas calculadas en la base
        pg = c.get("/api/practicas", params={"estado": "APROBADA", "por_pagina": 20}).json()
        assert pg["total"] == 8 and pg["paginas"] == 1 and round(pg["sumas"]["total"], 2) == 1301474.28
        todas = c.get("/api/practicas", params={"estado": "APROBADA", "por_pagina": 0}).json()
        assert todas["todas"] and len(todas["filas"]) == todas["total"] == 8
        assert c.get("/api/historial", params={"por_pagina": 0}).json()["paginas"] == 1

        # totales por profesional (solo lectura): cantidades de prácticas, no de filas H/G
        pp = c.get("/api/practicas/por-profesional", params={"periodo": "2026-08"}).json()
        assert len(pp["filas"]) == 1
        f0 = pp["filas"][0]
        assert f0["esp_cant"] == 4 and f0["esp_total"] == 1301474.28 and f0["amb_cant"] == 0
        pp = c.get("/api/practicas/por-profesional", params={"periodo": "2026-08", "desde": "2026-09-10"}).json()
        assert pp["filas"][0]["esp_cant"] == 2 and pp["filas"][0]["esp_total"] == 650737.14
        det = c.get(f"/api/practicas/por-profesional/{f0['cuit']}", params={"periodo": "2026-08"}).json()
        assert len(det["filas"]) == 8 and det["cuenta"] == "C224"
        x = c.get("/api/practicas/por-profesional/excel", params={"periodo": "2026-08"})
        assert x.status_code == 200 and x.content[:2] == b"PK"

        # tarjeta de selección: líneas e importe (por ids y por filtro)
        un_par = [f["id"] for f in pg["filas"][:2]]
        rs = c.post("/api/practicas/resumen", json={"ids": un_par}, headers=H).json()
        assert rs["lineas"] == 2
        rs = c.post("/api/practicas/resumen", json={"filtro": {"estado": "APROBADA"}}, headers=H).json()
        assert rs["lineas"] == 8 and round(rs["importe"], 2) == 1301474.28 and rs["profesionales"] == 1

        # exportar a Excel: todo el filtro y solo una selección
        x = c.post("/api/practicas/exportar", json={"filtro": {"estado": "APROBADA"}}, headers=H)
        assert x.status_code == 200 and "Facturacion_a_emitir" in x.headers["content-disposition"]
        ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
        assert ws["A4"].value == "Profesional" and ws.max_row == 4 + 8 + 1      # título, encabezado, 8 filas, total
        x = c.post("/api/practicas/exportar", json={"ids": un_par}, headers=H)
        assert openpyxl.load_workbook(io.BytesIO(x.content)).active.max_row == 4 + 2 + 1
        x = c.get("/api/facturacion/exportar", params={"periodo": "2026-08"})
        assert x.status_code == 200
        hojas = openpyxl.load_workbook(io.BytesIO(x.content)).sheetnames
        assert "Prácticas Esp" in hojas and "Reportes descargados" in hojas

        # acciones masivas sobre "todas las que coinciden": devolver y volver a aprobar por filtro
        r = c.post("/api/practicas/bulk", json={"accion": "devolver", "filtro": {"estado": "APROBADA",
                   "tipo": "PRACTICAS_ESP", "q": "GARCES"}}, headers=H).json()
        assert r["procesadas"] == 4
        r = c.post("/api/practicas/bulk", json={"accion": "aprobar", "filtro": {"estado": "PENDIENTE"}},
                   headers=H).json()
        assert r["procesadas"] == 4

        # un PDF ilegible no queda "pendiente de analizar": queda marcado con su error
        roto = b"%PDF-1.4\n" + b"x" * 500
        c.post("/api/archivos/subir", data={"tipo": "PRACTICAS_ESP", "periodo": "2026-08"},
               files=[("files", ("roto.pdf", roto, "application/pdf"))], headers=H)
        an3 = c.post("/api/practicas/analizar", json={"tipo": "PRACTICAS_ESP", "periodo": "2026-08",
                                                      "esperar": True}, headers=H).json()
        assert an3["errores"] == 1
        cont = c.get("/api/practicas/contadores").json()
        assert cont["archivos_sin_analizar"].get("PRACTICAS_ESP", 0) == 0
        assert cont["archivos_con_error"]["PRACTICAS_ESP"] == 1
        err = next(x for x in c.get("/api/control", params={"tipo": "PRACTICAS_ESP"}).json() if x["estado"] == "ERROR")
        assert err["error"]
        assert c.delete(f"/api/archivos/{err['archivo_id']}", headers=H).status_code == 200

        prev = c.post("/api/templates/preparar", json={}, headers=H).json()
        assert not prev["control"]["bloqueado"]
        assert prev["columnas"][0] == "matricula" and len(prev["columnas"]) == 22
        assert prev["filas"][0]["matricula"] == "C224"
        acc = c.post("/api/templates/aceptar", json={"ids": [f["_practica_id"] for f in prev["filas"]]},
                     headers=H).json()
        assert acc["version"] == 1
        assert c.get("/api/practicas", params={"estado": "APROBADA"}).json()["filas"] == []

        x = c.get(f"/api/lotes/{acc['lote_id']}/descargar")
        wb = openpyxl.load_workbook(io.BytesIO(x.content))
        ws = wb["ImportacionesEvweb"]
        hdr = [cell.value for cell in ws[1]]
        fila = dict(zip(hdr, [cell.value for cell in ws[2]]))
        assert fila["fecha_presentacion"].day in (28, 29, 30, 31)
        assert isinstance(fila["cod_practica"], int) and isinstance(fila["afiliado_numero"], str)

        assert c.get("/api/repositorio/pdfs.zip", params={"periodo": "2026-08"}).status_code == 200
        assert c.get("/api/repositorio/templates.zip").status_code == 200

        d = c.post(f"/api/lotes/{acc['lote_id']}/deshacer", headers=H).json()
        assert d["practicas_devueltas"] == 8
        assert len(c.get("/api/practicas", params={"estado": "APROBADA"}).json()["filas"]) == 8

        # emisión con diferencias: solo con justificación, y queda auditada
        c.patch(f"/api/practicas/{g['id']}", json={"gasto": "1"}, headers=H)
        r = c.post("/api/templates/aceptar", json={"ids": ids, "forzar": True,
                                                   "motivo": "Diferencia validada con el prestador por nota"}, headers=H)
        assert r.status_code == 200, r.text

        # estado de sesión por usuario (reanudación)
        c.put("/api/estado", json={"estado": {"seccion": "emitir", "tipo": "PRACTICAS_ESP"}}, headers=H)
        assert c.get("/api/me").json()["ui_state"]["seccion"] == "emitir"

        h = c.get("/api/historial").json()
        acciones = {f["accion"] for f in h["filas"]}
        assert {"template.emitido", "lote.deshecho", "practica.edicion", "usuarios.importar",
                "template.emitido_con_diferencias"} <= acciones

        # eliminar un reporte: pide confirmación si tiene prácticas y se bloquea si alguna ya se emitió
        emitido = next(x for x in c.get("/api/control").json() if x["filas"])
        r = c.delete(f"/api/archivos/{emitido['archivo_id']}", params={"con_practicas": "true"}, headers=H)
        assert r.status_code == 409 and "emitieron" in r.json()["detail"]
