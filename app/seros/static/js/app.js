"use strict";
/* SEROS · Facturación EVWEB — interfaz (vanilla JS, sin inline handlers: compatible con CSP estricta) */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (n) => (n == null || n === "" ? "" : Number(n).toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const cant = (n) => (n == null ? "" : Number(n).toLocaleString("es-AR", { maximumFractionDigits: 2 }));
function fechaLocal(iso) { // fechas "naive" de la prestación: se muestran tal cual
  if (!iso) return "";
  const m = String(iso).match(/(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/);
  return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4] || "00"}:${m[5] || "00"}` : String(iso);
}
function fechaUTC(iso) { // marcas de tiempo del servidor (UTC)
  if (!iso) return "";
  const d = new Date(String(iso).endsWith("Z") ? iso : iso + "Z");
  return d.toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" });
}

const TIPOS = { AMBULATORIO: "Ambulatorio", PRACTICAS_ESP: "Prácticas Esp" };
const SECCIONES = {
  inicio: "Inicio", usuarios: "Usuarios", facturacion: "Facturación",
  administracion: "Administración de prácticas", emitir: "Facturación a emitir",
  repositorios: "Repositorios", historial: "Historial",
};

/* ── Estado de trabajo (se guarda por usuario en el servidor) ─────────────── */
const S = {
  me: null, seccion: "inicio", periodo: "", tipoAdmin: "AMBULATORIO", tipoEmitir: "",
  q: {}, sel: { administracion: [], emitir: [] }, verEliminadas: false, jobAbierto: {},
  preview: null, cache: {}, ultimoAnalisis: null, logDesde: {},
  pag: { administracion: 1, emitir: 1 }, porPagina: { administracion: 200, emitir: 200, historial: 100 }, selTodo: { administracion: false, emitir: false }, filtroControl: "",
  meta: {}, analisis: {}, renderSeq: 0, revision: null, ultimaRevision: null,
  pp: { todos: false, desde: "", hasta: "", estado: "", q: "", orden: "profesional", asc: true, data: null, det: null },
  colsOcultas: {}, ordenCli: {}, ordenSrv: {}, filtroProf: {},
};
let _guardarT = null;
function guardarEstado() {
  clearTimeout(_guardarT);
  _guardarT = setTimeout(() => {
    const estado = { seccion: S.seccion, periodo: S.periodo, tipoAdmin: S.tipoAdmin, tipoEmitir: S.tipoEmitir,
      q: S.q, sel: S.sel, verEliminadas: S.verEliminadas, jobAbierto: S.jobAbierto, pag: S.pag, selTodo: S.selTodo,
      filtroControl: S.filtroControl, porPagina: S.porPagina, colsOcultas: S.colsOcultas, ordenCli: S.ordenCli,
      ordenSrv: S.ordenSrv, filtroProf: S.filtroProf };
    api("/api/estado", { method: "PUT", body: { estado } }).catch(() => {});
  }, 500);
}

/* ── API ──────────────────────────────────────────────────────────────────── */
const _memo = new Map();          // GET → {t, data}
const NO_MEMO = ["/api/practicas/analisis", "/api/control/revision", "/api/facturacion/activo", "/api/me",
  "/api/practicas/contadores", "/api/version", "/api/archivos/"];
let _rerender = null;
function _clonar(x) { try { return structuredClone(x); } catch (_) { return JSON.parse(JSON.stringify(x)); } }
const BASE = "/seros";            // la aplicación cuelga de /seros dentro del Prefacturador
async function _pedir(path, opt) {
  const r = await fetch(BASE + path, opt);
  if (r.status === 401 && path !== "/api/login") { mostrarLogin(); throw new Error("Tu sesión venció. Ingresá de nuevo."); }
  if (!r.ok) {
    let d; try { d = (await r.json()).detail; } catch (_) { /* sin cuerpo */ }
    if (Array.isArray(d)) d = d.map((x) => x.msg).join("; ");
    throw new Error(d || `Error ${r.status}`);
  }
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r;
}
function _refrescarEnFondo(path, opt, seccion) {
  _pedir(path, opt).then((data) => {
    const viejo = _memo.get(path);
    _memo.set(path, { t: Date.now(), data });
    if (viejo && JSON.stringify(viejo.data) === JSON.stringify(data)) return;
    // cambió algo: se vuelve a pintar la sección (si el usuario sigue ahí y no está escribiendo)
    clearTimeout(_rerender);
    _rerender = setTimeout(() => {
      const escribiendo = document.activeElement && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
      if (S.seccion === seccion && $("#modal").hidden && $("#drawer").hidden && !escribiendo) render();
    }, 150);
  }).catch(() => {});
}
async function api(path, { method = "GET", body, form, fresco = false } = {}) {
  const opt = { method, credentials: "same-origin", headers: { "X-Requested-With": "seros" } };
  if (method === "GET" && !fresco && !NO_MEMO.some((x) => path.startsWith(x))) {
    const e = _memo.get(path);
    if (e) {
      if (Date.now() - e.t > 3000) _refrescarEnFondo(path, opt, S.seccion);
      return _clonar(e.data);
    }
    const data = await _pedir(path, opt);
    if (!(data instanceof Response)) _memo.set(path, { t: Date.now(), data });
    return _clonar(data);
  }
  if (method !== "GET") _memo.clear();   // cualquier cambio invalida la memoria
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  if (form) opt.body = form;
  return _pedir(path, opt);
}
async function descargarPost(url, body, boton) {
  const txt = boton ? boton.textContent : "";
  if (boton) { boton.disabled = true; boton.textContent = "Generando Excel…"; }
  try {
    const opt = body === undefined ? { credentials: "same-origin" }
      : { method: "POST", credentials: "same-origin", headers: { "X-Requested-With": "seros", "Content-Type": "application/json" },
          body: JSON.stringify(body) };
    const r = await fetch(BASE + url, opt);
    if (!r.ok) { let d; try { d = (await r.json()).detail; } catch (_) { /* */ } throw new Error(d || `Error ${r.status}`); }
    const cd = r.headers.get("content-disposition") || "";
    const m = cd.match(/filename\*=UTF-8''([^;]+)/);
    const nombre = m ? decodeURIComponent(m[1]) : "export.xlsx";
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = nombre; document.body.appendChild(a); a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    toast(`Descargado: ${nombre}`);
  } catch (e) { toast(e.message, true); }
  finally { if (boton) { boton.disabled = false; boton.textContent = txt; } }
}
function seleccionParaServidor(seccion) {
  const usarIds = (S.sel[seccion] || []).length && !S.selTodo[seccion];
  return usarIds ? { ids: S.sel[seccion] } : { filtro: filtroActual(seccion) };
}
function etiquetaExportar(seccion) {
  const n = nSeleccion(seccion);
  return n ? `Exportar a Excel (${n.toLocaleString("es-AR")} seleccionadas)` : "Exportar a Excel";
}
function descargar(url) { const a = document.createElement("a"); a.href = url; a.rel = "noopener"; document.body.appendChild(a); a.click(); a.remove(); }
function qs(o) { const p = new URLSearchParams(); Object.entries(o).forEach(([k, v]) => { if (v !== "" && v != null) p.set(k, v); }); const s = p.toString(); return s ? "?" + s : ""; }

/* ── UI básica ────────────────────────────────────────────────────────────── */
function toast(msg, err = false) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " toast--err" : "");
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), err ? 7000 : 4000);
}
async function intentar(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(typeof okMsg === "function" ? okMsg(r) : okMsg); return r; }
  catch (e) { toast(e.message, true); return null; }
}
function abrirDrawer(titulo, html) { $("#drawer-titulo").textContent = titulo; $("#drawer-cuerpo").innerHTML = html; $("#drawer").hidden = false; }
function cerrarDrawer() { $("#drawer").hidden = true; }
function abrirModal(titulo, cuerpo, pie = "", chico = false) {
  $("#modal-titulo").textContent = titulo; $("#modal-cuerpo").innerHTML = cuerpo; $("#modal-pie").innerHTML = pie;
  $(".modal__card").classList.toggle("modal__card--sm", chico); $("#modal").hidden = false;
}
function cerrarModal() { $("#modal").hidden = true; }
function confirmar(pregunta, detalle = "") {
  return new Promise((res) => {
    abrirModal("Confirmar", `<p>${esc(detalle)}</p>`,
      `<span class="pregunta">${esc(pregunta)}</span><button class="btn" data-conf="no">No</button><button class="btn btn--primary" data-conf="si">Sí</button>`, true);
    $("#modal-pie").onclick = (e) => { const b = e.target.closest("[data-conf]"); if (!b) return; cerrarModal(); res(b.dataset.conf === "si"); };
  });
}
function badgeEstado(e) {
  const m = { ok: "ok", finalizado: "ok", EMITIDO: "ink", ejecutando: "ok", pendiente: "", pausado: "warn", sin_datos: "",
    omitida: "", error: "err", invalida: "err", cancelado: "", inactiva: "", DESHECHO: "warn", APROBADA: "ok", PENDIENTE: "", EMITIDA: "ink" };
  return `<span class="badge ${m[e] ? "badge--" + m[e] : ""}">${esc(String(e).replace("_", " "))}</span>`;
}

const CONTROL = { OK: ["ok", "Coincide"], OK_PARCIAL: ["ok", "Coincide (parcial)"], DIFERENCIA: ["err", "Diferencia"],
  SIN_TOTALES: ["warn", "Sin totales"] };
function badgeControl(e) {
  if (!e) return '<span class="badge">sin control</span>';
  const [c, l] = CONTROL[e] || ["", e];
  return `<span class="badge badge--${c}">${esc(l)}</span>`;
}
function tablaChecks(checks) {
  if (!checks.length) return '<p class="muted">El reporte no trae totales legibles para comparar.</p>';
  return `<div class="tabla-wrap h-360"><table class="t-compacta">
    <thead><tr><th>Nivel</th><th>Código</th><th>Concepto</th><th class="num">Según reporte</th>
      <th class="num">Según listado</th><th class="num">Diferencia</th><th></th></tr></thead>
    <tbody>${checks.map((c) => `<tr class="${c.ok ? "" : "fila-err"}"><td>${c.nivel === "general" ? "Total general" : "Código"}</td>
      <td>${esc(c.codigo || "")}</td><td>${esc(c.etiqueta)}${c.nota ? `<span class="sub">${esc(c.nota)}</span>` : ""}</td>
      <td class="num">${money(c.esperado)}${c.parcial ? '<span class="sub">truncado en el PDF</span>' : ""}</td>
      <td class="num">${money(c.obtenido)}</td><td class="num">${c.diferencia == null ? "" : money(c.diferencia)}</td>
      <td>${c.ok ? badgeEstado("ok") : '<span class="badge badge--err">no coincide</span>'}</td></tr>`).join("")}</tbody>
  </table></div>`;
}
async function verControl(archivoId) {
  const r = await api(`/api/archivos/${archivoId}/control`);
  abrirModal(`Control de totales: ${r.profesional || r.nombre}`, `
    <div class="toolbar">${badgeControl(r.estado)}<span>${esc(r.mensaje || "")}</span><span class="grow"></span>
      <span class="muted">${esc(r.nombre)}</span>
      ${r.estado === "DIFERENCIA" ? `<button class="btn btn-sm btn--primary" data-action="ajuste-unitario" data-id="${archivoId}">Ajustar al importe unitario</button>` : ""}
      <button class="btn btn-sm" data-action="zip" data-url="/api/archivos/${archivoId}/descargar">Abrir PDF</button>
      <button class="btn btn-sm" data-action="reanalizar" data-id="${archivoId}">Volver a leer</button>
      <button class="btn btn-sm btn--danger" data-action="eliminar-reporte" data-id="${archivoId}">Eliminar reporte</button></div>
    ${r.error ? `<div class="note note--err mt-1"><b>No se pudo leer:</b> ${esc(r.error)}</div>` : ""}
    ${(r.advertencias || []).length ? `<div class="note mt-1">${r.advertencias.map((x) => `<div>${esc(x)}</div>`).join("")}
      <div class="muted">Filas leídas: ${r.filas ?? 0}</div></div>` : ""}
    <p class="muted">Se compara la suma de las prácticas de este reporte (con los valores actuales, incluidas las ediciones)
      contra el resumen por código y el Total General que imprime Conexia. El "Total facturado" se verifica siempre con el
      Total Fact. leído del reporte.</p>
    ${r.tipo === "PRACTICAS_ESP" ? `<div class="note ${r.criterio === "SALDO" ? "note--warn" : ""} toolbar">
      <span>Honorarios tomados de: <b>${r.criterio === "SALDO" ? "Saldo" : "Total Fact."}</b>
      ${r.criterio === "SALDO" ? "(el Total Fact. queda como dato informativo y no se suma)" : ""}</span><span class="grow"></span>
      <button class="btn btn-sm" data-action="criterio" data-id="${archivoId}" data-criterio="${r.criterio === "SALDO" ? "TOTAL_FACT" : "SALDO"}">
        ${r.criterio === "SALDO" ? "Volver a Total Fact." : "Tomar honorarios de Saldo"}</button></div>` : ""}
    ${(r.eliminadas || []).length ? `<div class="note ${r.coincide_restaurando ? "note--warn" : ""} mt-1">
      <b>${r.eliminadas.length} práctica(s) de este reporte están eliminadas.</b>
      ${r.coincide_restaurando ? "Si las restaurás, el control coincide con el reporte: probablemente se eliminaron por error." : "Figuran en el reporte pero no se suman."}
      <table class="mt-1 t-compacta"><tbody>${r.eliminadas.map((p) => `<tr><td>${esc(p.afiliado || "")}</td><td>${fechaLocal(p.fecha)}</td>
        <td>${esc(p.codigo || "")}</td><td>RRN ${esc(p.rrn || "")}${p.en_pdf ? "" : '<span class="sub">no figura en el PDF</span>'}</td><td class="num">${money(p.importe)}</td>
        <td class="acciones-simple"><button class="btn btn-sm" data-action="restaurar-eliminada" data-id="${p.id}" data-archivo="${archivoId}">Restaurar</button></td></tr>`).join("")}
      </tbody></table><p class="muted">Restaurada vuelve a Administración de prácticas como pendiente; después aprobala.</p></div>` : ""}
    ${tablaChecks(r.checks)}`);
}

/* ── Sesión ───────────────────────────────────────────────────────────────── */
function mostrarLogin() { location.href = "/"; }     // se ingresa por el Prefacturador
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  $("#login-error").textContent = "";
  try {
    await api("/api/login", { method: "POST", body: { usuario: f.get("usuario"), clave: f.get("clave") } });
    e.target.reset();
    await arrancar();
  } catch (err) { $("#login-error").textContent = err.message; }
});

async function arrancar() {
  try { S.me = await api("/api/me"); } catch (_) { mostrarLogin(); return; }
  $("#login").hidden = true; $("#app").hidden = false;
  $("#whoami").textContent = `${S.me.usuario} (${S.me.rol})`;
  api("/api/version").then((v) => { const el = $("#version-ui"); if (el) el.textContent = `versión ${v.ui.slice(0, 7)}`; }).catch(() => {});
  const u = S.me.ui_state || {};
  Object.assign(S, {
    periodo: u.periodo || S.me.periodo_default, tipoAdmin: u.tipoAdmin || "AMBULATORIO", tipoEmitir: u.tipoEmitir || "",
    q: u.q || {}, sel: Object.assign({ administracion: [], emitir: [] }, u.sel || {}), verEliminadas: !!u.verEliminadas,
    jobAbierto: u.jobAbierto || {}, pag: Object.assign({ administracion: 1, emitir: 1 }, u.pag || {}),
    selTodo: Object.assign({ administracion: false, emitir: false }, u.selTodo || {}), filtroControl: u.filtroControl || "",
    porPagina: Object.assign({ administracion: 200, emitir: 200, historial: 100 }, u.porPagina || {}),
    colsOcultas: u.colsOcultas || {}, ordenCli: u.ordenCli || {}, ordenSrv: u.ordenSrv || {}, filtroProf: u.filtroProf || {},
  });
  $("#periodo").value = S.periodo;
  const destino = location.hash.replace("#/", "") || u.seccion || "inicio";
  if (u.seccion && u.seccion !== "inicio" && !location.hash) {
    toast(`Retomaste donde dejaste: ${SECCIONES[u.seccion] || u.seccion}` + (S.me.ui_state_at ? ` (${fechaUTC(S.me.ui_state_at)})` : ""));
  }
  if (location.hash.replace("#/", "") === destino) render(); else location.hash = "#/" + destino;
  actualizarContadores();
  api("/api/control/revision", { fresco: true }).then((rv) => {
    if (rv.estado === "ejecutando") { S.revision = rv; seguirRevision(); } else if (rv.estado === "interrumpido") S.revision = rv;
  }).catch(() => {});
}

$("#periodo").addEventListener("change", (e) => {
  if (!e.target.value) return;
  S.periodo = e.target.value; S.preview = null;
  ["administracion", "emitir"].forEach(reiniciarLista); guardarEstado(); render();
});

/* ── Navegación ───────────────────────────────────────────────────────────── */
window.addEventListener("hashchange", render);
async function render() {
  if ($("#app").hidden) return;
  const sec = (location.hash.replace("#/", "") || "inicio");
  S.seccion = SECCIONES[sec] ? sec : "inicio";
  $("#titulo").textContent = SECCIONES[S.seccion];
  $$("[data-nav]").forEach((a) => a.classList.toggle("is-active", a.dataset.nav === S.seccion));
  guardarEstado();
  const turno = ++S.renderSeq;
  const real = $("#vista");
  // si mientras carga se pide otra sección, esta carga vieja ya no pinta nada (evita el desfasaje)
  const v = { set innerHTML(html) { if (turno === S.renderSeq) real.innerHTML = html; } };
  if (!real.firstElementChild || real.dataset.seccion !== S.seccion) {
    real.innerHTML = '<div class="cargando">Cargando…</div>';
  }
  real.dataset.seccion = S.seccion;
  try { await VISTAS[S.seccion](v); }
  catch (e) { v.innerHTML = `<div class="note note--err">${esc(e.message)}</div>`; }
  if (turno === S.renderSeq) pintarBarras();
}
const vigente = () => S.renderSeq;

async function actualizarContadores() {
  if ($("#app").hidden) return;
  try {
    const [c, j] = await Promise.all([api(`/api/practicas/contadores${qs({ periodo: S.periodo })}`, { fresco: true }),
      api("/api/facturacion/activo", { fresco: true })]);
    const suma = (e) => Object.values(c.practicas).reduce((a, t) => a + (t[e] || 0), 0);
    $('[data-count="pendientes"]').textContent = suma("PENDIENTE") || "";
    $('[data-count="aprobadas"]').textContent = suma("APROBADA") || "";
    const activo = j.job;
    const pill = $("#job-pill");
    pill.hidden = !activo;
    if (activo) pill.textContent = `${activo.tipo_etiqueta}: ${activo.progreso}% (${activo.hechas}/${activo.total})`;
    S.jobActivo = activo;
  } catch (_) { /* silencioso */ }
}
setInterval(() => { if (!document.hidden) actualizarContadores(); }, 10000);
setInterval(() => {   // el detalle de la corrida solo se refresca mientras el bot trabaja
  if (S.seccion === "facturacion" && !$("#app").hidden && !document.hidden && S.jobActivo) refrescarJobs(false);
}, 4000);

/* ══════════════════════════════════════════════════════════════════════════
   INICIO
   ══════════════════════════════════════════════════════════════════════════ */
async function vInicio(v) {
  const [c, j, u, lotes, arch] = await Promise.all([
    api(`/api/practicas/contadores${qs({ periodo: S.periodo })}`), api("/api/facturacion/jobs"),
    api("/api/usuarios/resumen"), api(`/api/lotes${qs({ periodo: S.periodo })}`), api("/api/repositorio/resumen"),
  ]);
  const suma = (e) => Object.values(c.practicas).reduce((a, t) => a + (t[e] || 0), 0);
  const sinAnalizar = Object.values(c.archivos_sin_analizar).reduce((a, b) => a + b, 0);
  const descargados = Object.values(arch[S.periodo] || {}).reduce((a, b) => a + b, 0);
  const activo = j.jobs.find((x) => ["ejecutando", "pendiente", "pausado"].includes(x.estado) && x.periodo === S.periodo);
  const emitidos = lotes.filter((l) => l.estado === "EMITIDO").length;
  const pasos = [
    { id: "usuarios", n: u.profesionales, t: "Usuarios", s: `${u.accesos_ok} accesos habilitados` + (u.accesos_invalidos ? `, ${u.accesos_invalidos} inválidos` : "") },
    { id: "facturacion", n: descargados, t: "Descarga de reportes", s: activo ? `${activo.tipo_etiqueta} en curso: ${activo.progreso}%` : "reportes del período" },
    { id: "administracion", n: suma("PENDIENTE"), t: "Administración", s: sinAnalizar ? `${sinAnalizar} reportes sin analizar` : "prácticas por revisar" },
    { id: "emitir", n: suma("APROBADA"), t: "Facturación a emitir", s: "aprobadas, listas para template" },
    { id: "repositorios", n: emitidos, t: "Repositorios", s: "templates emitidos del período" },
  ];
  let foco = "repositorios";
  if (!u.profesionales) foco = "usuarios";
  else if (!descargados && !suma("PENDIENTE") && !suma("APROBADA")) foco = "facturacion";
  else if (suma("PENDIENTE") || sinAnalizar) foco = "administracion";
  else if (suma("APROBADA")) foco = "emitir";
  v.innerHTML = `
    <div class="hero"><h2>Facturación SEROS de ${esc(etiquetaPeriodo(S.periodo))}</h2>
      <p>Cada paso muestra lo que tiene pendiente. El resaltado es el que sigue en el circuito.</p></div>
    <div class="circuito">${pasos.map((p) => `
      <button class="paso ${p.id === foco ? "paso--foco" : ""}" data-ir="${p.id}">
        <span class="paso__n">${esc(p.n)}</span><span class="paso__t">${esc(p.t)}</span><span class="paso__s">${esc(p.s)}</span>
      </button>`).join("")}</div>
    ${activo && activo.estado === "pausado" ? `<div class="note note--warn">La descarga de ${esc(activo.tipo_etiqueta)} está pausada. ${esc(activo.mensaje || "")} <a href="#/facturacion">Ir a Facturación</a></div>` : ""}`;
}
function etiquetaPeriodo(p) {
  if (!p) return "";
  const [y, m] = p.split("-");
  const meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
  return `${meses[Number(m) - 1]} ${y}`;
}

/* ══════════════════════════════════════════════════════════════════════════
   USUARIOS
   ══════════════════════════════════════════════════════════════════════════ */
async function vUsuarios(v) {
  const q = S.q.usuarios || "";
  const [lista, res] = await Promise.all([api(`/api/profesionales${qs({ q })}`), api("/api/usuarios/resumen")]);
  v.innerHTML = `
    <div class="panel">
      <div class="stats">
        <div class="stat"><b>${res.profesionales}</b><span>profesionales</span></div>
        <div class="stat"><b>${res.accesos}</b><span>accesos a Conexia</span></div>
        <div class="stat"><b>${res.credenciales_distintas}</b><span>usuarios de Conexia distintos</span></div>
        <div class="stat"><b>${res.accesos_invalidos}</b><span>accesos inválidos</span></div>
      </div>
    </div>
    <div class="toolbar">
      <input class="search" type="search" placeholder="Buscar por nombre, CUIT, cuenta o usuario" value="${esc(q)}" data-buscar="usuarios">
      <span class="grow"></span>
      <label class="check"><input type="checkbox" id="imp-reemplazar"> Inactivar accesos que no estén en el archivo</label>
      <input type="file" id="imp-file" accept=".xlsx" hidden>
      <button class="btn btn--primary" data-action="importar-base">Importar base</button>
      <button class="btn" data-action="nuevo-prof">Nuevo profesional</button>
    </div>
    <div class="tabla-wrap">${lista.length ? `<table>
      <thead><tr><th>Profesional</th><th>CUIT</th><th>Cuenta</th><th>Especialidad</th><th>Usuarios de Conexia</th><th>Accesos</th><th></th></tr></thead>
      <tbody>${lista.map((p) => `<tr>
        <td><a href="#" data-action="ver-prof" data-id="${p.id}">${esc(p.nombre)}</a>${p.activo ? "" : ' <span class="badge">inactivo</span>'}</td>
        <td>${esc(p.cuit)}</td><td>${esc(p.cuenta || "")}</td><td class="td-wrap">${esc(p.especialidad)}</td>
        <td class="td-wrap">${esc(p.usuarios_conexia.join(", "))}</td>
        <td>${p.accesos_ok}/${p.accesos}${p.accesos_invalidos ? ` ${badgeEstado("invalida")}` : ""}</td>
        <td class="acciones"><button class="btn btn-sm" data-action="ver-prof" data-id="${p.id}">Ver accesos</button></td>
      </tr>`).join("")}</tbody></table>` : `<div class="vacio">Sin profesionales. Importá la base de usuarios para empezar.</div>`}</div>`;
}

async function verProfesional(id) {
  const p = await api(`/api/profesionales/${id}`);
  const admin = S.me.rol === "admin";
  abrirDrawer(p.nombre, `
    <form class="grid-form" data-form="prof" data-id="${p.id}">
      <label>Profesional<input name="nombre" value="${esc(p.nombre)}" required></label>
      <label>CUIT<input name="cuit" value="${esc(p.cuit)}" required></label>
      <label>Cuenta (matrícula EVWEB)<input name="cuenta" value="${esc(p.cuenta || "")}"></label>
      <label>Matrícula<input name="matricula" value="${esc(p.matricula || "")}"></label>
      <label>Categoría<input name="categoria" value="${esc(p.categoria)}"></label>
      <label>Especialidad<input name="especialidad" value="${esc(p.especialidad)}"></label>
      <label class="check"><input type="checkbox" name="activo" ${p.activo ? "checked" : ""}> Activo</label>
      <div class="toolbar"><button class="btn btn--primary" type="submit">Guardar cambios</button>
        ${admin ? `<button class="btn btn--danger" type="button" data-action="borrar-prof" data-id="${p.id}">Eliminar</button>` : ""}</div>
    </form>
    <h3>Accesos a Conexia</h3>
    ${p.detalle_accesos.length ? `<table><thead><tr><th>Usuario</th><th>Estado</th><th>Último ingreso</th><th></th></tr></thead><tbody>
      ${p.detalle_accesos.map((a) => `<tr>
        <td>${esc(a.usuario_conexia)}<span class="sub" id="clave-${a.id}">${a.tiene_clave ? "••••••" : "sin clave"}</span>
          ${a.ultimo_error ? `<span class="sub">${esc(a.ultimo_error)}</span>` : ""}</td>
        <td>${badgeEstado(a.estado)}</td><td>${fechaUTC(a.ultimo_login_ok)}</td>
        <td class="acciones">${admin && a.tiene_clave ? `<button class="btn btn-sm" data-action="ver-clave" data-id="${a.id}">Mostrar clave</button>` : ""}
          <button class="btn btn-sm" data-action="editar-acceso" data-id="${a.id}" data-usuario="${esc(a.usuario_conexia)}" data-prof="${p.id}">Editar</button>
          <button class="btn btn-sm btn--danger" data-action="borrar-acceso" data-id="${a.id}" data-prof="${p.id}">Eliminar</button></td>
      </tr>`).join("")}</tbody></table>` : `<p class="muted">Sin accesos cargados.</p>`}
    <form class="grid-form" data-form="acceso" data-prof="${p.id}">
      <label>Usuario de Conexia<input name="usuario_conexia" required></label>
      <label>Clave<input name="clave" type="password" autocomplete="new-password"></label>
      <div class="toolbar"><button class="btn" type="submit">Agregar acceso</button></div>
    </form>`);
}

function nuevoProfesional() {
  abrirDrawer("Nuevo profesional", `
    <form class="grid-form" data-form="prof-nuevo">
      <label>Profesional<input name="nombre" required></label><label>CUIT<input name="cuit" required></label>
      <label>Cuenta (matrícula EVWEB)<input name="cuenta"></label><label>Matrícula<input name="matricula"></label>
      <label>Categoría<input name="categoria"></label><label>Especialidad<input name="especialidad"></label>
      <div class="toolbar"><button class="btn btn--primary" type="submit">Crear profesional</button></div>
    </form>`);
}

/* ══════════════════════════════════════════════════════════════════════════
   FACTURACIÓN (bot)
   ══════════════════════════════════════════════════════════════════════════ */
async function vFacturacion(v) {
  const par = await api("/api/facturacion/parametros");
  const admin = S.me.rol === "admin";
  const val = par.valores;
  const campo = (k, etiqueta, rango) => rango
    ? `<label>${etiqueta}<span class="toolbar"><input type="number" min="0" name="${k}.0" value="${esc(val[k][0])}"><input type="number" min="0" name="${k}.1" value="${esc(val[k][1])}"></span></label>`
    : `<label>${etiqueta}<input type="number" min="0" name="${k}" value="${esc(val[k])}"></label>`;
  v.innerHTML = `
    <div class="lanzadores">
      <button class="btn btn--primary btn--big" data-action="iniciar" data-tipo="AMBULATORIO">Iniciar Ambulatorio</button>
      <button class="btn btn--ink btn--big" data-action="iniciar" data-tipo="PRACTICAS_ESP">Iniciar Prácticas</button>
    </div>
    <div class="toolbar muted">
      <span>Período a descargar: <b>${esc(etiquetaPeriodo(S.periodo))}</b> (se cambia arriba).</span>
      <label class="check"><input type="checkbox" id="redescargar"> Volver a descargar lo que ya se bajó en este período</label>
      <span class="grow"></span>
      <button class="btn" data-action="exportar-facturacion">Exportar a Excel</button>
    </div>
    <div id="jobs"></div>
    <details class="panel"><summary>Parámetros anti-bloqueo</summary>
      <form data-form="parametros" class="grid-form mt-2">
        ${campo("pausa_entre_cuits", "Pausa entre CUIT (seg. mín./máx.)", true)}
        ${campo("pausa_entre_credenciales", "Pausa al cambiar de usuario (seg.)", true)}
        ${campo("pausa_larga", "Pausa larga (seg.)", true)}
        ${campo("pausa_larga_cada_logins", "Pausa larga cada N logins")}
        ${campo("max_logins_hora", "Máximo de logins por hora")}
        ${campo("backoff_error_base", "Espera base tras error (seg.)")}
        ${campo("max_errores_consecutivos", "Errores seguidos para pausar solo")}
        ${campo("reintentos_por_cuit", "Reintentos por CUIT")}
        ${campo("timeout_por_cuit", "Tiempo máximo por CUIT (seg.)")}
        ${campo("reiniciar_navegador_cada", "Reiniciar navegador cada N tareas")}
        <label>Ventana horaria (h desde/hasta, vacío = siempre)<span class="toolbar">
          <input type="number" min="0" max="24" name="ventana_horaria.0" value="${esc((val.ventana_horaria || [])[0] ?? "")}">
          <input type="number" min="0" max="24" name="ventana_horaria.1" value="${esc((val.ventana_horaria || [])[1] ?? "")}"></span></label>
        <div class="toolbar">${admin ? `<button class="btn btn--primary" type="submit">Guardar parámetros</button>` : `<span class="muted">Solo un administrador puede modificarlos.</span>`}</div>
      </form>
    </details>`;
  await refrescarJobs(true);
}

async function refrescarJobs(completo) {
  const cont = $("#jobs");
  if (!cont) return;
  const lista = (await api("/api/facturacion/jobs", { fresco: true })).jobs;
  const actuales = ["AMBULATORIO", "PRACTICAS_ESP"].map((t) => lista.find((j) => j.tipo === t && j.periodo === S.periodo)).filter(Boolean);
  if (!actuales.length) {
    cont.innerHTML = `<div class="panel vacio">Todavía no se descargó nada para ${esc(etiquetaPeriodo(S.periodo))}. Elegí Ambulatorio o Prácticas para empezar.</div>`
      + historialJobs(lista);
    return;
  }
  const detalles = await Promise.all(actuales.map((j) => api(`/api/facturacion/jobs/${j.id}`, { fresco: true })));
  const abiertoEnDom = {};
  $$("details[data-job]").forEach((d) => { abiertoEnDom[d.dataset.job] = d.open; });
  cont.innerHTML = detalles.map((j) => panelJob(j, abiertoEnDom[j.id] ?? !!S.jobAbierto[j.id])).join("") + historialJobs(lista);
  $$(".log").forEach((l) => { l.scrollTop = l.scrollHeight; });
  $$(".barra > i[data-w]").forEach((i) => { i.style.width = i.dataset.w + "%"; });
}

function panelJob(j, tareasAbiertas) {
  const t = j.tareas;
  const acciones = [];
  if (["pendiente", "ejecutando"].includes(j.estado)) acciones.push(["pausar", "Pausar"]);
  if (["pausado", "error"].includes(j.estado)) acciones.push(["reanudar", "Reanudar"]);
  if (["pendiente", "ejecutando", "pausado"].includes(j.estado)) acciones.push(["cancelar", "Cancelar"]);
  if ((t.error || 0) && ["finalizado", "pausado", "error", "cancelado"].includes(j.estado)) acciones.push(["reintentar_errores", "Reintentar errores"]);
  return `<div class="panel">
    <div class="panel__head"><h2>${esc(j.tipo_etiqueta)} ${badgeEstado(j.estado)}</h2>
      <div class="toolbar">${acciones.map(([a, l]) => `<button class="btn btn-sm" data-action="job" data-id="${j.id}" data-accion="${a}">${l}</button>`).join("")}</div></div>
    ${j.mensaje ? `<div class="note note--warn">${esc(j.mensaje)}</div>` : ""}
    ${!j.worker_activo ? `<div class="note note--err">El proceso del bot no está activo en el servidor (WORKER_ENABLED).</div>` : ""}
    <div class="barra" role="progressbar" aria-valuenow="${j.progreso}"><i data-w="${j.progreso}"></i></div>
    <div class="stats my-2">
      <div class="stat"><b>${j.hechas}/${j.total}</b><span>tareas</span></div>
      <div class="stat"><b>${t.ok || 0}</b><span>con reporte</span></div>
      <div class="stat"><b>${t.sin_datos || 0}</b><span>sin datos</span></div>
      <div class="stat"><b>${t.error || 0}</b><span>con error</span></div>
      <div class="stat"><b>${t.omitida || 0}</b><span>omitidas</span></div>
    </div>
    <div class="log">${j.logs.map((l) => `<div class="${esc(l.nivel)}">${esc(fechaUTC(l.ts))}  ${esc(l.mensaje)}</div>`).join("") || "Sin actividad todavía."}</div>
    <details data-job="${j.id}" ${tareasAbiertas ? "open" : ""} class="mt-2"><summary>Tareas por CUIT (agrupadas por usuario de Conexia)</summary>
      <div class="tabla-wrap mt-1 h-360"><table>
        <thead><tr><th>Usuario Conexia</th><th>Profesional</th><th>CUIT</th><th>Estado</th><th>Intentos</th><th>Detalle</th></tr></thead>
        <tbody>${j.detalle_tareas.map((x) => `<tr><td>${esc(x.grupo)}</td><td>${esc(x.profesional)}</td><td>${esc(x.cuit)}</td>
          <td>${badgeEstado(x.estado)}</td><td>${x.intentos}</td><td class="td-wrap">${esc(x.mensaje || "")}</td></tr>`).join("")}</tbody>
      </table></div></details>
  </div>`;
}
function historialJobs(lista) {
  const otros = lista.slice(0, 12);
  if (!otros.length) return "";
  return `<details class="panel"><summary>Corridas anteriores</summary><table class="mt-1">
    <thead><tr><th>#</th><th>Tipo</th><th>Período</th><th>Estado</th><th>Avance</th><th>Inició</th><th>Por</th></tr></thead>
    <tbody>${otros.map((j) => `<tr><td>${j.id}</td><td>${esc(j.tipo_etiqueta)}</td><td>${esc(j.periodo_etiqueta)}</td>
      <td>${badgeEstado(j.estado)}</td><td>${j.hechas}/${j.total}</td><td>${fechaUTC(j.started_at || j.created_at)}</td><td>${esc(j.creado_por || "")}</td></tr>`).join("")}</tbody>
  </table></details>`;
}

/* ══════════════════════════════════════════════════════════════════════════
   PRÁCTICAS (tabla compartida por Administración y Facturación a emitir)
   ══════════════════════════════════════════════════════════════════════════ */
const CAMPOS_EDIT = [
  ["afiliado_numero", "N° afiliado"], ["afiliado_denominacion", "Afiliado"], ["fecha_prestacion", "Fecha (dd/mm/aaaa hh:mm)"],
  ["cod_practica", "Código práctica"], ["descripcion", "Descripción"], ["cantidad", "Cantidad"], ["honorario", "Honorario"],
  ["gasto", "Gasto"], ["rrn", "RRN (nroAutorizacion)"], ["domicilio", "Domicilio"], ["observaciones", "Observaciones"],
];

function tablaPracticas(filas, seccion) {
  const sel = new Set(S.sel[seccion] || []);
  if (!filas.length) return `<div class="tabla-wrap"><div class="vacio">${seccion === "administracion"
    ? "No hay prácticas en esta vista. Usá Analizar para leer los reportes descargados." : "No hay prácticas aprobadas para emitir."}</div></div>`;
  const todas = S.selTodo[seccion] || filas.every((f) => sel.has(f.id));
  const eliminadas = seccion === "administracion" && S.verEliminadas;
  return `<div class="tabla-wrap"><table class="t-acciones" data-tabla="practicas-${seccion}" data-orden-srv="${seccion}">
    <thead><tr><th><input type="checkbox" data-sel-todas="${seccion}" ${todas ? "checked" : ""} aria-label="Seleccionar todas"></th>
      <th data-col="profesional">Profesional</th><th data-col="domicilio">Domicilio</th><th data-col="afiliado">Afiliado</th>
      <th data-col="fecha">Fecha</th><th data-col="codigo">Código</th><th class="num" data-col="cantidad">Cant.</th>
      <th class="num" data-col="honorario">Honorario</th><th class="num" data-col="gasto">Gasto</th><th class="num" data-col="total">Total</th>
      <th data-col="rrn">RRN</th>
      <th data-col="cuenta" data-sin-orden="1">Cuenta</th>${seccion === "emitir" ? '<th data-col="tipo">Tipo</th>' : ""}
      <th data-col="control" data-sin-orden="1">Control</th><th data-col="version">v.</th><th></th></tr></thead>
    <tbody>${filas.map((p) => `<tr class="${S.selTodo[seccion] || sel.has(p.id) ? "is-sel" : ""}">
      <td><input type="checkbox" data-sel="${seccion}" value="${p.id}" ${S.selTodo[seccion] || sel.has(p.id) ? "checked" : ""} ${S.selTodo[seccion] && !cubreTodo(seccion) ? "disabled" : ""} aria-label="Seleccionar"></td>
      <td class="col-prof">${esc(p.profesional_nombre)}<span class="sub">${esc(p.cuit)}</span></td>
      <td class="col-dom">${esc(p.domicilio || p.lugar_atencion || "")}</td>
      <td>${esc(p.afiliado_denominacion || "")}<span class="sub">${esc(p.afiliado_numero || "")}</span></td>
      <td>${fechaLocal(p.fecha_prestacion)}</td>
      <td>${esc(p.cod_practica || "")}${p.tipo_importe ? ` <span class="badge" title="${p.tipo_importe === "H" ? "Honorario" : "Gasto"}">${esc(p.tipo_importe)}</span>` : ""}<span class="sub">${esc(p.descripcion || (p.codigo_original !== p.cod_practica ? p.codigo_original : "") || "")}</span></td>
      <td class="num">${cant(p.cantidad)}</td><td class="num">${money(p.honorario)}</td><td class="num">${money(p.gasto)}</td>
      <td class="num">${money(p.total)}</td><td>${esc(p.rrn || "")}</td>
      <td>${p.cuenta_propia ? `<span class="cuenta" title="Cuenta puesta solo a esta práctica">${esc(p.cuenta)}</span> <span class="badge">solo esta fila</span>` : celdaCuenta(p.cuit, p.cuenta)}</td>${seccion === "emitir" ? `<td>${esc(TIPOS[p.tipo])}</td>` : ""}
      <td>${p.archivo_id ? `<a href="#" data-action="ver-control" data-id="${p.archivo_id}">${badgeControl(p.control)}</a>` : badgeControl(null)}${p.observaciones ? `<span class="sub" title="${esc(p.observaciones)}">importe reconstruido</span>` : ""}</td>
      <td><a href="#" data-action="versiones" data-id="${p.id}">${p.version}</a></td>
      <td class="acciones">${eliminadas
        ? `<button class="btn btn-sm" data-action="uno" data-accion="restaurar" data-id="${p.id}">Restaurar</button>`
        : `<button class="btn btn-sm" data-action="editar-practica" data-id="${p.id}">Editar</button>
           ${seccion === "administracion"
             ? `<button class="btn btn-sm" data-action="uno" data-accion="aprobar" data-id="${p.id}">Aprobar</button>
                <button class="btn btn-sm btn--danger" data-action="uno" data-accion="eliminar" data-id="${p.id}">Eliminar</button>`
             : `<button class="btn btn-sm btn--danger" data-action="uno" data-accion="devolver" data-id="${p.id}">Eliminar</button>`}`}</td>
    </tr>`).join("")}</tbody></table></div>`;
}

function nSeleccion(seccion) {
  return S.selTodo[seccion] ? (S.meta[seccion] || {}).total || 0 : (S.sel[seccion] || []).length;
}
function reiniciarLista(seccion) {
  S.pag[seccion] = 1; S.sel[seccion] = []; S.selTodo[seccion] = false;
  if (seccion === "emitir") S.preview = null;
}
function filtroActual(seccion) {
  return seccion === "emitir"
    ? { tipo: S.tipoEmitir || null, estado: "APROBADA", periodo: S.periodo, q: S.q.emitir || "", cuit: S.filtroProf.emitir || null }
    : { tipo: S.tipoAdmin, estado: S.verEliminadas ? "ELIMINADA" : "PENDIENTE", periodo: S.periodo,
        q: S.q.administracion || "", control: S.filtroControl || null, cuit: S.filtroProf.administracion || null };
}

function barraMasiva(seccion) {
  const n = nSeleccion(seccion);
  if (!n) return "";
  const meta = S.meta[seccion] || { total: 0 };
  const pagina = (S.cache[seccion] || []).map((f) => f.id);
  const paginaCompleta = pagina.length && pagina.every((i) => S.sel[seccion].includes(i));
  const eliminadas = seccion === "administracion" && S.verEliminadas;
  const alcance = S.selTodo[seccion]
    ? `<b>Todas las ${n.toLocaleString("es-AR")} que coinciden con el filtro</b>`
    : `<b>${n.toLocaleString("es-AR")} seleccionada${n > 1 ? "s" : ""}</b>${paginaCompleta && meta.total > pagina.length
      ? ` <button class="btn btn-sm" data-action="sel-todo" data-seccion="${seccion}">Seleccionar las ${meta.total.toLocaleString("es-AR")} que coinciden</button>` : ""}`;
  return `<div class="bulk">${alcance}
    ${eliminadas ? `<button class="btn btn-sm" data-action="masivo" data-accion="restaurar">Restaurar</button>`
      : seccion === "administracion"
        ? `<button class="btn btn-sm" data-action="masivo" data-accion="aprobar">Aprobar</button>
           <button class="btn btn-sm" data-action="masivo" data-accion="eliminar">Eliminar</button>`
        : `<button class="btn btn-sm" data-action="masivo" data-accion="devolver">Eliminar (volver a Administración)</button>`}
    ${eliminadas ? "" : `<button class="btn btn-sm btn--primary" data-action="masiva-abrir">Modificar seleccionadas…</button>`}
    <span class="grow"></span><button class="btn btn-sm" data-action="limpiar-sel" data-seccion="${seccion}">Quitar selección</button></div>`;
}

/* Modificación masiva: varios campos a la vez, solo para las filas seleccionadas */
function abrirMasiva() {
  const sec = S.seccion, n = nSeleccion(sec);
  if (!n) return;
  abrirModal(`Modificar ${n.toLocaleString("es-AR")} práctica${n > 1 ? "s" : ""} seleccionada${n > 1 ? "s" : ""}`, `
    <p class="muted">Completá solo lo que quieras cambiar: los campos vacíos no se tocan. El cambio vale únicamente para
      las filas seleccionadas y queda guardado como una versión nueva de cada práctica.</p>
    <form class="grid-form" data-form="masiva" id="form-masiva">
      <label>Honorario<input name="honorario" inputmode="decimal" placeholder="sin cambios"></label>
      <label>Gasto<input name="gasto" inputmode="decimal" placeholder="sin cambios"></label>
      <label>Importe impreso en el reporte (Total Fact.)
        <select name="importe_reporte_a"><option value="">No usar</option>
          <option value="honorario">Copiarlo al honorario de cada fila</option>
          <option value="gasto">Copiarlo al gasto de cada fila</option></select></label>
      <label>Cuenta (solo estas filas)<input name="cuenta" maxlength="20" placeholder="sin cambios"></label>
      ${CAMPOS_EDIT.filter(([k]) => !["honorario", "gasto"].includes(k)).map(([k, l]) =>
        `<label>${esc(l)}<input name="${k}" placeholder="sin cambios"></label>`).join("")}
    </form>`,
    `<button class="btn" data-action="masiva-cerrar">Cancelar</button>
     <button class="btn btn--primary" type="submit" form="form-masiva">Aplicar a las ${n.toLocaleString("es-AR")} seleccionadas</button>`);
}

const OPCIONES_PAGINA = [[50, "50"], [200, "200"], [500, "500"], [0, "Todas"]];
function selectorPagina(seccion) {
  const v = S.porPagina[seccion];
  return `<label class="por-pagina">Por página
    <select data-action="por-pagina" data-seccion="${seccion}">${OPCIONES_PAGINA.map(([n, l]) =>
      `<option value="${n}" ${v === n ? "selected" : ""}>${l}</option>`).join("")}</select></label>`;
}
function navPaginas(seccion, pagina, paginas, accion = "ir-pagina") {
  if (paginas <= 1) return "";
  const bt = (p, l, off) => `<button class="btn btn-sm" data-action="${accion}" data-seccion="${seccion}" data-p="${p}" ${off ? "disabled" : ""}>${l}</button>`;
  return `${bt(1, "Primera", pagina <= 1)}${bt(pagina - 1, "Anterior", pagina <= 1)}
    <span>Página ${pagina} de ${paginas}</span>${bt(pagina + 1, "Siguiente", pagina >= paginas)}${bt(paginas, "Última", pagina >= paginas)}`;
}
function cubreTodo(seccion) {  // la página actual muestra todas las filas del filtro
  const m = S.meta[seccion];
  return !!m && m.paginas === 1 && (S.cache[seccion] || []).length === m.total;
}
function paginador(seccion) {
  const m = S.meta[seccion];
  if (!m || !m.total) return "";
  const desde = (m.pagina - 1) * m.por_pagina + 1, hasta = Math.min(m.total, m.pagina * m.por_pagina);
  const texto = m.paginas === 1 ? `Mostrando ${m.total === 1 ? "la única fila" : `las ${m.total.toLocaleString("es-AR")} filas`}`
    : `Mostrando ${desde.toLocaleString("es-AR")}–${hasta.toLocaleString("es-AR")} de ${m.total.toLocaleString("es-AR")}`;
  return `<div class="toolbar paginador"><span class="muted">${texto}</span><span class="grow"></span>
    ${selectorPagina(seccion)}${navPaginas(seccion, m.pagina, m.paginas)}</div>`;
}

async function cargarPracticas(seccion) {
  const f = filtroActual(seccion);
  const o = S.ordenSrv[seccion] || {};
  const r = await api(`/api/practicas${qs({ ...f, pagina: S.pag[seccion] || 1, por_pagina: S.porPagina[seccion], orden: o.k, dir: o.dir })}`);
  S.pag[seccion] = r.pagina;
  S.meta[seccion] = r;
  S.cache[seccion] = r.filas;
  return r.filas;
}

/* ── Administración ─────────────────────────────────────────────────────── */
async function vAdministracion(v) {
  const [filas, c, ctrl, an, profs] = await Promise.all([cargarPracticas("administracion"),
    api(`/api/practicas/contadores${qs({ periodo: S.periodo })}`),
    api(`/api/control${qs({ tipo: S.tipoAdmin, periodo: S.periodo })}`),
    api(`/api/practicas/analisis${qs({ tipo: S.tipoAdmin })}`), opcionesProfesionales()]);
  const rv = S.revision && S.revision.estado === "ejecutando" ? S.revision : { estado: "inactivo" };
  if (rv.estado === "ejecutando") { S.revision = rv; seguirRevision(); }
  const sa = c.archivos_sin_analizar;
  const m = S.meta.administracion;
  const res = S.ultimoAnalisis;
  if (an.estado === "ejecutando") { S.analisis[S.tipoAdmin] = an; seguirAnalisis(S.tipoAdmin); }
  else if (an.estado === "interrumpido") S.analisis[S.tipoAdmin] = an;
  const corriendo = (t) => (S.analisis[t] || {}).estado === "ejecutando";
  v.innerHTML = `
    <div class="lanzadores">
      <button class="btn ${S.tipoAdmin === "AMBULATORIO" ? "btn--primary" : ""} btn--big" data-action="analizar" data-tipo="AMBULATORIO" ${corriendo("AMBULATORIO") ? "disabled" : ""}>
        ${corriendo("AMBULATORIO") ? "Analizando Ambulatorio…" : `Analizar Ambulatorio${sa.AMBULATORIO ? ` (${sa.AMBULATORIO} nuevos)` : ""}`}</button>
      <button class="btn ${S.tipoAdmin === "PRACTICAS_ESP" ? "btn--ink" : ""} btn--big" data-action="analizar" data-tipo="PRACTICAS_ESP" ${corriendo("PRACTICAS_ESP") ? "disabled" : ""}>
        ${corriendo("PRACTICAS_ESP") ? "Analizando Prácticas…" : `Analizar Prácticas${sa.PRACTICAS_ESP ? ` (${sa.PRACTICAS_ESP} nuevos)` : ""}`}</button>
    </div>
    <div id="analisis-panel">${panelAnalisis(S.tipoAdmin)}</div>
    <div id="revision-panel">${panelRevision()}</div>
    ${res && res.tipo === S.tipoAdmin && !corriendo(S.tipoAdmin) ? resumenAnalisis(res) : ""}
    ${panelControl(ctrl)}
    <div class="toolbar">
      <strong>${esc(TIPOS[S.tipoAdmin])}</strong>
      <span class="muted">${m.total.toLocaleString("es-AR")} prácticas, total ${money(m.sumas.total)}</span>
      <span class="grow"></span>
      ${selectorProfesional("administracion", profs)}
      <select data-action="filtro-control" aria-label="Control de totales">
        <option value="" ${!S.filtroControl ? "selected" : ""}>Todos los reportes</option>
        <option value="OK" ${S.filtroControl === "OK" ? "selected" : ""}>Solo los que coinciden</option>
        <option value="DIFERENCIA" ${S.filtroControl === "DIFERENCIA" ? "selected" : ""}>Solo con diferencias</option>
        <option value="SIN_TOTALES" ${S.filtroControl === "SIN_TOTALES" ? "selected" : ""}>Solo sin totales</option>
      </select>
      <input class="search" type="search" placeholder="Buscar profesional, afiliado, RRN, código" value="${esc(S.q.administracion || "")}" data-buscar="administracion">
      <label class="check"><input type="checkbox" data-action="ver-eliminadas" ${S.verEliminadas ? "checked" : ""}> Ver eliminadas</label>
      <input type="file" id="subir-pdf" accept="application/pdf" multiple hidden>
      <button class="btn" data-action="subir-pdf">Subir PDF a mano</button>
      <button class="btn" data-action="exportar" data-seccion="administracion" ${m.total ? "" : "disabled"}>${etiquetaExportar("administracion")}</button>
      <button class="btn" data-action="pp-abrir">Ver totales por profesional</button>
      <button class="btn" data-action="actualizar-codigos" title="Recalcula los códigos EVWEB de lo ya cargado">Actualizar códigos</button>
    </div>
    ${tablaPracticas(filas, "administracion")}
    ${paginador("administracion")}
    ${barraMasiva("administracion")}`;
}

function panelAnalisis(tipo) {
  const a = S.analisis[tipo];
  if (a && a.estado === "interrumpido") {
    return `<div class="note note--err toolbar"><span><b>El análisis de ${esc(TIPOS[tipo])} se interrumpió</b>
      (${a.hechos} de ${a.total} reportes; el servidor se reinició o se quedó sin memoria). Lo ya analizado quedó guardado.</span>
      <span class="grow"></span><button class="btn btn-sm btn--primary" data-action="analizar" data-tipo="${tipo}">Volver a intentar</button></div>`;
  }
  if (!a || a.estado !== "ejecutando") return "";
  const pct = a.total ? Math.round(100 * a.hechos / a.total) : 100;
  return `<div class="panel"><div class="panel__head"><h2>Analizando ${esc(TIPOS[tipo])}</h2>
      <span class="muted">${a.hechos} de ${a.total} reportes. Podés seguir usando la aplicación.</span></div>
    ${a.trabajando ? `<p class="muted">${esc(a.trabajando)}</p>` : ""}
    <div class="barra"><i data-w="${pct}"></i></div>
    <div class="stats mt-1"><div class="stat"><b>${a.nuevas}</b><span>prácticas nuevas</span></div>
      <div class="stat"><b>${a.duplicadas}</b><span>duplicadas</span></div>
      <div class="stat"><b>${a.errores}</b><span>no se pudieron leer</span></div></div></div>`;
}
function pintarBarras() { $$(".barra > i[data-w]").forEach((i) => { i.style.width = i.dataset.w + "%"; }); }

const _siguiendo = {};
function seguirAnalisis(tipo) {
  if (_siguiendo[tipo]) return;
  _siguiendo[tipo] = true;
  const paso = async () => {
    try {
      const a = await api(`/api/practicas/analisis${qs({ tipo })}`);
      S.analisis[tipo] = a;
      if (a.estado === "ejecutando") {
        const panel = $("#analisis-panel");
        if (panel && S.seccion === "administracion" && S.tipoAdmin === tipo) { panel.innerHTML = panelAnalisis(tipo); pintarBarras(); }
        setTimeout(paso, 1500);
        return;
      }
      _siguiendo[tipo] = false;
      if (a.estado === "interrumpido") {
        toast(`El análisis de ${TIPOS[tipo]} se interrumpió. Podés volver a intentarlo.`, true);
        if (S.seccion === "administracion") render();
        return;
      }
      S.ultimoAnalisis = { ...a, tipo };
      toast(`${TIPOS[tipo]}: ${a.nuevas} prácticas nuevas, ${a.duplicadas} duplicadas` + (a.errores ? `, ${a.errores} PDF no se pudieron leer` : ""), !!a.errores);
      actualizarContadores();
      if (S.seccion === "administracion") render();
    } catch (_) { _siguiendo[tipo] = false; }
  };
  setTimeout(paso, 800);
}

function botonRevisar() {
  const corriendo = S.revision && S.revision.estado === "ejecutando";
  return `<button class="btn btn-sm" data-action="revisar-cargado" ${corriendo ? "disabled" : ""}>
    ${corriendo ? "Revisando…" : "Revisar información cargada"}</button>`;
}
function panelRevision() {
  const r = S.revision;
  if (r && r.estado === "ejecutando") {
    const pct = r.total ? Math.round(100 * r.hechos / r.total) : 100;
    return `<div class="panel"><div class="panel__head"><h2>Revisando la información cargada</h2>
        <span class="muted">${r.hechos} de ${r.total} reportes. Podés seguir usando la aplicación.</span></div>
      ${r.trabajando ? `<p class="muted">${esc(r.trabajando)}</p>` : ""}
      <div class="barra"><i data-w="${pct}"></i></div>
      <div class="stats mt-1"><div class="stat"><b>${r.actualizadas}</b><span>prácticas actualizadas</span></div>
        <div class="stat"><b>${r.agregadas}</b><span>líneas agregadas</span></div>
        <div class="stat"><b>${r.corregidos}</b><span>reportes corregidos</span></div></div></div>`;
  }
  if (r && r.estado === "interrumpido") {
    return `<div class="note note--err toolbar"><span><b>La revisión se interrumpió</b> (${r.hechos} de ${r.total} reportes;
      el servidor se reinició o se quedó sin memoria). Lo ya revisado quedó guardado.</span><span class="grow"></span>
      <button class="btn btn-sm btn--primary" data-action="revisar-cargado">Volver a intentar</button></div>`;
  }
  const u = S.ultimaRevision;
  if (!u) return "";
  const det = (u.detalle || []);
  return `<div class="panel"><div class="panel__head"><h2>Resultado de la revisión</h2>
      <button class="icon-btn" data-action="cerrar-revision" aria-label="Cerrar">✕</button></div>
    <div class="stats">
      <div class="stat"><b>${u.total}</b><span>reportes releídos</span></div>
      <div class="stat"><b>${u.actualizadas}</b><span>prácticas actualizadas</span></div>
      <div class="stat"><b>${u.agregadas}</b><span>líneas que faltaban, agregadas</span></div>
      <div class="stat"><b>${u.sobrantes}</b><span>sobrantes marcadas para revisar</span></div>
      <div class="stat"><b>${u.protegidas}</b><span>emitidas o eliminadas sin tocar</span></div>
      <div class="stat"><b>${u.corregidos}</b><span>reportes que pasaron a coincidir</span></div>
      <div class="stat"><b>${u.con_diferencia}</b><span>siguen con diferencia</span></div>
      <div class="stat"><b>${u.errores}</b><span>con error</span></div>
    </div>
    ${det.length ? `<details class="mt-2" ${det.length <= 8 ? "open" : ""}><summary>${det.length} reporte(s) para mirar</summary>
      <table class="mt-1"><tbody>${det.map((d) => `<tr><td>${esc(d.nombre || "#" + d.archivo_id)}</td>
        <td>${d.estado === "ERROR" ? `<span class="badge badge--err">error</span> ${esc(d.error || "")}` : badgeControl(d.estado)}
          ${d.sobrantes ? `<span class="sub">${d.sobrantes} práctica(s) que el PDF ya no muestra</span>` : ""}</td>
        <td class="acciones-simple"><button class="btn btn-sm" data-action="ver-control" data-id="${d.archivo_id}">Ver detalle</button></td></tr>`).join("")}
      </tbody></table></details>` : '<p class="muted mt-1">Todos los reportes revisados coinciden con sus totales.</p>'}
    ${u.protegidas ? `<p class="muted">Las prácticas ya emitidas no se modifican: si alguna estaba mal, deshacé su template en Repositorios y volvé a revisar.</p>` : ""}
  </div>`;
}
let _revT = null;
function seguirRevision() {
  if (_revT) return;
  const paso = async () => {
    try {
      const r = await api("/api/control/revision");
      S.revision = r;
      if (r.estado === "ejecutando") {
        const panel = $("#revision-panel");
        if (panel && ["administracion", "emitir"].includes(S.seccion)) { panel.innerHTML = panelRevision(); pintarBarras(); }
        _revT = setTimeout(paso, 1500);
        return;
      }
      _revT = null;
      if (r.estado === "interrumpido") { toast("La revisión se interrumpió. Podés volver a intentarla.", true); render(); return; }
      S.ultimaRevision = r;
      toast(`Revisión terminada: ${r.total} reportes, ${r.actualizadas} prácticas actualizadas, ${r.agregadas} agregadas`
        + (r.con_diferencia ? `, ${r.con_diferencia} siguen con diferencia` : ""), !!(r.con_diferencia || r.errores));
      actualizarContadores();
      if (["administracion", "emitir"].includes(S.seccion)) { S.preview = null; render(); }
    } catch (_) { _revT = null; }
  };
  _revT = setTimeout(paso, 800);
}
function panelControl(ctrl) {
  if (!ctrl.length) return `<div class="toolbar"><span class="muted">Sin reportes analizados de este tipo en el período.</span>
    <span class="grow"></span>${botonRevisar()}</div>`;
  const n = (e) => ctrl.filter((x) => x.estado === e).length;
  const errores = ctrl.filter((x) => x.estado === "ERROR");
  const problemas = ctrl.filter((x) => x.estado === "DIFERENCIA" || x.estado === "SIN_TOTALES");
  return `<div class="panel ${n("DIFERENCIA") || errores.length ? "panel--err" : ""}">
    <div class="panel__head"><h2>Control de totales</h2>
      <span class="muted">Listado contra el resumen por código, el importe unitario y el Total General de cada reporte</span>
      <span class="grow"></span>${botonRevisar()}</div>
    <div class="stats">
      <div class="stat"><b>${n("OK") + n("OK_PARCIAL")}</b><span>reportes que coinciden</span></div>
      <div class="stat"><b>${n("DIFERENCIA")}</b><span>con diferencias</span></div>
      <div class="stat"><b>${n("SIN_TOTALES")}</b><span>sin totales para comparar</span></div>
      <div class="stat"><b>${errores.length}</b><span>no se pudieron leer</span></div>
    </div>
    ${n("DIFERENCIA") ? `<div class="note note--warn toolbar mt-2">
        <span><b>${n("DIFERENCIA")} reporte(s) con diferencias.</b> El ajuste por importe unitario lleva cada práctica al valor
        unitario del resumen del PDF cuando lo impreso vino cortado (por ejemplo, 21922 → 219.229,xx).</span><span class="grow"></span>
        <button class="btn btn-sm btn--primary" data-action="ajuste-unitario-masivo">Ajustar al importe unitario</button>
        ${S.tipoAdmin === "PRACTICAS_ESP" && ctrl.some((x) => x.estado === "DIFERENCIA" && x.criterio !== "SALDO")
          ? `<button class="btn btn-sm" data-action="criterio-saldo-masivo">Tomar honorarios de Saldo</button>` : ""}</div>` : ""}
    ${errores.length ? `<details class="mt-2" ${errores.length <= 8 ? "open" : ""}><summary>${errores.length} reporte(s) que no se pudieron leer</summary><table class="mt-1"><tbody>${errores.map((x) => `<tr>
      <td>${esc(x.profesional || "")}<span class="sub">${esc(x.nombre)}</span></td>
      <td class="td-wrap td-ancha"><span class="badge badge--err">error</span> ${esc(x.error || "")}</td>
      <td class="acciones-simple"><button class="btn btn-sm" data-action="zip" data-url="/api/archivos/${x.archivo_id}/descargar">Ver PDF</button>
        <button class="btn btn-sm" data-action="reanalizar" data-id="${x.archivo_id}">Reintentar</button>
        <button class="btn btn-sm btn--danger" data-action="descartar" data-id="${x.archivo_id}">Descartar</button></td></tr>`).join("")}</tbody></table></details>` : ""}
    ${problemas.length ? `<details class="mt-2" ${problemas.length <= 8 ? "open" : ""}><summary>${problemas.length} reporte(s) con diferencias o sin totales</summary>
      <table class="mt-1"><tbody>${problemas.map((x) => `<tr>
      <td>${esc(x.profesional || "")}<span class="sub">${esc(x.nombre)}</span></td><td>${badgeControl(x.estado)}</td>
      <td>${x.fallas ? `${x.fallas} concepto(s) no coinciden` : ""}${x.criterio === "SALDO" ? '<span class="sub">honorarios tomados de Saldo</span>' : ""}</td>
      <td class="acciones-simple"><button class="btn btn-sm" data-action="ver-control" data-id="${x.archivo_id}">Ver detalle</button></td></tr>`).join("")}</tbody></table></details>`
      : errores.length ? "" : '<p class="muted mt-1">Todo lo listado coincide con los totales de los reportes.</p>'}
  </div>`;
}
function resumenAnalisis(r) {
  const conAdv = (r.detalle || []).filter((d) => d.advertencias && d.advertencias.length);
  return `<div class="panel">
    <div class="stats"><div class="stat"><b>${r.total ?? r.archivos ?? 0}</b><span>reportes leídos</span></div>
      <div class="stat"><b>${r.nuevas}</b><span>prácticas nuevas</span></div>
      <div class="stat"><b>${r.duplicadas}</b><span>duplicadas descartadas</span></div>
      <div class="stat"><b>${r.errores || 0}</b><span>no se pudieron leer</span></div>
      <div class="stat"><b>${r.con_diferencias || 0}</b><span>con diferencias de totales</span></div></div>
    ${conAdv.length ? `<details class="mt-1"><summary>Ver observaciones (${conAdv.length})</summary><ul>${conAdv.slice(0, 300).map((d) =>
      `<li><b>${esc(d.nombre || "#" + d.archivo_id)}</b>: ${d.advertencias.map(esc).join(" | ")}</li>`).join("")}</ul></details>` : ""}
  </div>`;
}

/* ── Facturación a emitir ───────────────────────────────────────────────── */
async function vEmitir(v) {
  const [filas, ctrl, profs] = await Promise.all([cargarPracticas("emitir"), api(`/api/control${qs({ periodo: S.periodo })}`),
    opcionesProfesionales()]);
  const rv = S.revision && S.revision.estado === "ejecutando" ? S.revision : { estado: "inactivo" };
  if (rv.estado === "ejecutando") { S.revision = rv; seguirRevision(); }
  const nC = (e) => ctrl.filter((x) => x.estado === e).length;
  const franja = ctrl.length ? `<div class="franja-control toolbar ${nC("DIFERENCIA") || nC("ERROR") ? "franja-control--err" : ""}">
      <span><b>Control de totales del período:</b> ${nC("OK") + nC("OK_PARCIAL")} reportes coinciden${nC("DIFERENCIA")
        ? `, <b>${nC("DIFERENCIA")} con diferencia</b>` : ""}${nC("ERROR") ? `, ${nC("ERROR")} no se pudieron leer` : ""}.
        ${nC("DIFERENCIA") ? `Filtrá por <i>Control</i> en la tabla o mirá el detalle en Administración.` : ""}</span>
      <span class="grow"></span>${botonRevisar()}</div>` : "";
  const m = S.meta.emitir;
  const nSel = nSeleccion("emitir");
  v.innerHTML = `
    <div class="toolbar">
      <select data-action="tipo-emitir" aria-label="Tipo">
        <option value="" ${!S.tipoEmitir ? "selected" : ""}>Ambulatorio y Prácticas Esp</option>
        ${Object.entries(TIPOS).map(([k, l]) => `<option value="${k}" ${S.tipoEmitir === k ? "selected" : ""}>${l}</option>`).join("")}
      </select>
      <span class="muted">${m.total.toLocaleString("es-AR")} aprobadas, honorario ${money(m.sumas.honorario)}, gasto ${money(m.sumas.gasto)}</span>
      <span class="grow"></span>
      ${selectorProfesional("emitir", profs)}
      <input class="search" type="search" placeholder="Buscar" value="${esc(S.q.emitir || "")}" data-buscar="emitir">
      <button class="btn" data-action="exportar" data-seccion="emitir" ${m.total ? "" : "disabled"}>${etiquetaExportar("emitir")}</button>
      <button class="btn btn--primary" data-action="preparar" ${m.total ? "" : "disabled"}>
        Preparar template${nSel ? ` (${nSel.toLocaleString("es-AR")} seleccionadas)` : ` (${m.total.toLocaleString("es-AR")})`}</button>
      ${S.preview ? `<button class="btn btn--ink" data-action="vista-previa">Vista previa template</button>` : ""}
    </div>
    ${franja}
    <div id="revision-panel">${panelRevision()}</div>
    ${S.preview && S.preview.control && S.preview.control.bloqueado ? `<div class="note note--err">El control de totales
      no coincide en algunos reportes: revisá la vista previa antes de emitir.</div>` : ""}
    ${S.preview ? `<div class="note ${S.preview.errores.length ? "note--warn" : ""}">Template preparado:
      ${S.preview.totales.filas} filas listas${S.preview.errores.length ? `, ${S.preview.errores.length} con datos faltantes (no se incluyen)` : ""}.
      Abrí la vista previa para aceptarlo.</div>` : ""}
    <div id="tarjeta-sel" class="tarjeta">${tarjetaHtml(null)}</div>
    ${tablaPracticas(filas, "emitir")}
    ${paginador("emitir")}
    ${barraMasiva("emitir")}`;
  actualizarTarjeta();
}

/* Tarjeta de Facturación a emitir: líneas e importes de la selección (o de todo lo filtrado) */
function tarjetaHtml(r) {
  const n = nSeleccion("emitir");
  const titulo = n ? (S.selTodo.emitir ? "Selección: todas las que coinciden con el filtro" : "Selección")
    : "Sin selección: se emitiría todo lo que muestra el filtro";
  const val = (k, f = money) => (r ? f(r[k]) : "…");
  const porTipo = r && Object.keys(r.por_tipo || {}).length > 1
    ? `<div class="tarjeta__tipos">${Object.entries(r.por_tipo).map(([t, x]) =>
      `<span>${esc(TIPOS[t] || t)}: ${x.lineas.toLocaleString("es-AR")} líneas, ${money(x.importe)}</span>`).join("")}</div>` : "";
  return `<div class="tarjeta__head">${esc(titulo)}</div>
    <div class="tarjeta__cuerpo">
      <div class="tarjeta__dato"><b>${val("lineas", (x) => Number(x).toLocaleString("es-AR"))}</b><span>líneas</span></div>
      <div class="tarjeta__dato"><b>${val("profesionales", (x) => Number(x).toLocaleString("es-AR"))}</b><span>profesionales</span></div>
      <div class="tarjeta__dato"><b>${val("honorario")}</b><span>honorario</span></div>
      <div class="tarjeta__dato"><b>${val("gasto")}</b><span>gasto</span></div>
      <div class="tarjeta__dato tarjeta__total"><b>$ ${val("importe")}</b><span>importe total</span></div>
    </div>${porTipo}`;
}
let _tarjetaT = null, _tarjetaSeq = 0;
function actualizarTarjeta() {
  clearTimeout(_tarjetaT);
  _tarjetaT = setTimeout(async () => {
    const el = $("#tarjeta-sel");
    if (!el) return;
    const turno = ++_tarjetaSeq;
    try {
      const r = await api("/api/practicas/resumen", { method: "POST", body: seleccionParaServidor("emitir") });
      const actual = $("#tarjeta-sel");
      if (actual && turno === _tarjetaSeq) actual.innerHTML = tarjetaHtml(r);
    } catch (_) { /* la tarjeta es informativa */ }
  }, 200);
}

function modalVistaPrevia() {
  const p = S.preview;
  const cols = p.columnas;
  const muestra = p.filas.slice(0, 300);
  const ctl = p.control || { archivos: [], bloqueado: false, sin_totales: 0 };
  const conDif = ctl.archivos.filter((a) => a.estado === "DIFERENCIA");
  const bloqueHtml = ctl.bloqueado ? `<div class="note note--err"><b>El control de totales no coincide en ${conDif.length} reporte(s).</b>
      Lo listado no suma lo mismo que el reporte de Conexia: puede haber una línea mal copiada, un valor cortado o una edición.
      <ul>${conDif.map((a) => `<li>${esc(a.profesional || a.nombre)}: ${a.fallas.slice(0, 4).map((f) =>
        `${esc(f.codigo ? "código " + f.codigo : "total general")} ${esc(f.etiqueta.toLowerCase())} reporte ${money(f.esperado)} / listado ${money(f.obtenido)}`).join("; ")}
        <a href="#" data-action="ver-control" data-id="${a.archivo_id}">ver detalle</a></li>`).join("")}</ul>
      <label class="check mt-1"><input type="checkbox" id="forzar"> Emitir igual (queda registrado en el Historial)</label>
      <label class="mt-1" id="motivo-wrap" hidden>Motivo (obligatorio, mínimo 10 caracteres)<textarea id="motivo" rows="2"></textarea></label>
    </div>` : ctl.sin_totales ? `<div class="note note--warn">${ctl.sin_totales} reporte(s) no traen totales para comparar: revisalos a mano.</div>`
    : `<div class="note">Control de totales: todo lo que se va a emitir coincide con los reportes de Conexia.</div>`;
  abrirModal("Vista previa template EVWEB", `${bloqueHtml}
    <div class="stats"><div class="stat"><b>${p.totales.filas}</b><span>filas</span></div>
      <div class="stat"><b>${money(p.totales.honorario)}</b><span>honorario</span></div>
      <div class="stat"><b>${money(p.totales.gasto)}</b><span>gasto</span></div></div>
    ${p.errores.length ? `<div class="note note--warn"><b>${p.errores.length} filas quedan afuera</b> y siguen en Facturación a emitir:
      <ul>${p.errores.slice(0, 20).map((e) => `<li>${esc(e._profesional)} (${esc(e.afiliado_denominacion)}): ${esc(e._errores.join(", "))}</li>`).join("")}</ul></div>` : ""}
    <div class="tabla-wrap h-52vh"><table>
      <thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
      <tbody>${muestra.map((f) => `<tr>${cols.map((c) => `<td class="${typeof f[c] === "number" ? "num" : ""}">${esc(f[c] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody>
    </table></div>
    ${p.filas.length > 300 ? `<p class="muted">Se muestran 300 de ${p.filas.length} filas; el Excel incluye todas.</p>` : ""}`,
    `<span class="pregunta">¿ACEPTAR?</span>
     <button class="btn" data-action="preview-no">NO</button>
     <button class="btn btn--primary" data-action="preview-si" ${p.filas.length && !ctl.bloqueado ? "" : "disabled"}>SÍ</button>`);
  const forzar = $("#forzar");
  if (forzar) {
    const si = $('[data-action="preview-si"]');
    const actualizar = () => { $("#motivo-wrap").hidden = !forzar.checked;
      si.disabled = !(forzar.checked && $("#motivo").value.trim().length >= 10); };
    forzar.addEventListener("change", actualizar);
    $("#motivo").addEventListener("input", actualizar);
  }
}

/* ══════════════════════════════════════════════════════════════════════════
   REPOSITORIOS
   ══════════════════════════════════════════════════════════════════════════ */
async function vRepositorios(v) {
  const cuitRepo = S.filtroProf.repositorios || "";
  const [lotes, resumen, archivos, profs] = await Promise.all([
    api(`/api/lotes${qs({ periodo: S.periodo })}`), api("/api/repositorio/resumen"),
    api(`/api/archivos${qs({ periodo: S.periodo, cuit: cuitRepo })}`), opcionesProfesionales(),
  ]);
  const r = resumen[S.periodo] || {};
  v.innerHTML = `
    <div class="panel">
      <div class="panel__head"><h2>Reportes descargados de ${esc(etiquetaPeriodo(S.periodo))}</h2>${selectorProfesional("repositorios", profs)}</div>
      <div class="toolbar">
        <button class="btn" data-action="zip" data-url="/api/repositorio/pdfs.zip${qs({ periodo: S.periodo, tipo: "AMBULATORIO", cuit: cuitRepo })}" ${r.AMBULATORIO ? "" : "disabled"}>ZIP Ambulatorio (${r.AMBULATORIO || 0})</button>
        <button class="btn" data-action="zip" data-url="/api/repositorio/pdfs.zip${qs({ periodo: S.periodo, tipo: "PRACTICAS_ESP", cuit: cuitRepo })}" ${r.PRACTICAS_ESP ? "" : "disabled"}>ZIP Prácticas Esp (${r.PRACTICAS_ESP || 0})</button>
        <button class="btn" data-action="zip" data-url="/api/repositorio/pdfs.zip${qs({ periodo: S.periodo, cuit: cuitRepo })}" ${archivos.length ? "" : "disabled"}>ZIP completo</button>
      </div>
      <p class="muted">Cada PDF lleva el nombre del profesional y, entre paréntesis, si es Ambulatorio o Prácticas Esp.</p>
      ${archivos.length ? `<details><summary>Ver ${archivos.length} archivos</summary><div class="tabla-wrap mt-1 h-360"><table>
        <thead><tr><th>Archivo</th><th>Tipo</th><th>Domicilio / lugar</th><th>Origen</th><th>Análisis y control</th><th></th></tr></thead>
        <tbody>${archivos.map((a) => `<tr><td>${esc(a.nombre_archivo)}</td><td>${esc(TIPOS[a.tipo])}</td>
          <td class="td-wrap">${esc(a.domicilio || a.lugar_atencion || "")}</td><td>${esc(a.origen)}</td>
          <td>${a.analizado ? `${a.filas} filas${a.duplicadas ? `, ${a.duplicadas} dup.` : ""} <a href="#" data-action="ver-control" data-id="${a.id}">${badgeControl(a.control_estado)}</a>${(a.advertencias || []).length ? ` <span class="badge badge--warn" title="${esc(a.advertencias.join(" | "))}">obs.</span>` : ""}` : '<span class="badge">sin analizar</span>'}</td>
          <td class="acciones"><button class="btn btn-sm" data-action="zip" data-url="/api/archivos/${a.id}/descargar">Descargar</button>
            <button class="btn btn-sm btn--danger" data-action="eliminar-reporte" data-id="${a.id}">Eliminar</button></td></tr>`).join("")}</tbody>
      </table></div></details>` : ""}
    </div>
    <div class="panel">
      <div class="panel__head"><h2>Templates emitidos</h2>
        <button class="btn" data-action="zip" data-url="/api/repositorio/templates.zip${qs({ periodo: S.periodo })}" ${lotes.some((l) => l.estado === "EMITIDO") ? "" : "disabled"}>ZIP de templates</button></div>
      ${lotes.length ? `<div class="tabla-wrap"><table>
        <thead><tr><th>Versión</th><th>Archivo</th><th>Tipos</th><th class="num">Filas</th><th class="num">Honorario</th><th class="num">Gasto</th><th>Emitido</th><th>Estado</th><th></th></tr></thead>
        <tbody>${lotes.map((l) => `<tr><td>v${l.version}</td><td>${esc(l.nombre_archivo)}</td><td>${esc(l.tipos)}</td>
          <td class="num">${l.filas}</td><td class="num">${money(l.total_honorario)}</td><td class="num">${money(l.total_gasto)}</td>
          <td>${fechaUTC(l.created_at)}<span class="sub">${esc(l.creado_por || "")}</span></td>
          <td>${badgeEstado(l.estado)}${l.deshecho_at ? `<span class="sub">${fechaUTC(l.deshecho_at)} ${esc(l.deshecho_por || "")}</span>` : ""}</td>
          <td class="acciones"><button class="btn btn-sm" data-action="zip" data-url="/api/lotes/${l.id}/descargar">Descargar Excel</button>
            ${l.estado === "EMITIDO" ? `<button class="btn btn-sm btn--danger" data-action="deshacer" data-id="${l.id}" data-v="${l.version}">DESHACER</button>` : ""}</td></tr>`).join("")}</tbody>
      </table></div>` : `<div class="vacio">Todavía no se emitieron templates en este período.</div>`}
    </div>`;
}

/* ══════════════════════════════════════════════════════════════════════════
   HISTORIAL
   ══════════════════════════════════════════════════════════════════════════ */
async function vHistorial(v) {
  const f = S.q.historial || {};
  const h = await api(`/api/historial${qs({ usuario: f.usuario, accion: f.accion, desde: f.desde, hasta: f.hasta, q: f.q,
    pagina: f.pagina || 1, por_pagina: S.porPagina.historial })}`);
  const resumen = (d) => {
    if (!d) return "";
    return Object.entries(d).filter(([k]) => k !== "ids").map(([k, x]) =>
      `${esc(k)}: ${esc(typeof x === "object" ? JSON.stringify(x) : x)}`).join("<br>");
  };
  v.innerHTML = `
    <form class="toolbar" data-form="historial">
      <select name="usuario"><option value="">Todos los usuarios</option>${h.usuarios.map((u) => `<option ${f.usuario === u ? "selected" : ""}>${esc(u)}</option>`).join("")}</select>
      <select name="accion"><option value="">Todos los módulos</option>${h.acciones.map((a) => `<option ${f.accion === a ? "selected" : ""}>${esc(a)}</option>`).join("")}</select>
      <label>Desde<input type="date" name="desde" value="${esc(f.desde || "")}"></label>
      <label>Hasta<input type="date" name="hasta" value="${esc(f.hasta || "")}"></label>
      <input type="search" name="q" placeholder="Texto (CUIT, RRN, id...)" value="${esc(f.q || "")}">
      <button class="btn btn--primary" type="submit">Filtrar</button>
    </form>
    <div class="tabla-wrap"><table>
      <thead><tr><th>Fecha</th><th>Usuario</th><th>Acción</th><th>Sobre</th><th>Detalle</th><th>IP</th></tr></thead>
      <tbody>${h.filas.map((a) => `<tr><td>${fechaUTC(a.ts)}</td><td>${esc(a.usuario || "")}</td><td>${esc(a.accion)}</td>
        <td>${esc(a.entidad || "")} ${esc(a.entidad_id || "")}</td><td class="td-wrap td-ancha">${resumen(a.detalle)}</td><td>${esc(a.ip || "")}</td></tr>`).join("")
        || `<tr><td colspan="6" class="vacio">Sin registros para este filtro.</td></tr>`}</tbody>
    </table></div>
    <div class="toolbar paginador"><span class="muted">${h.total.toLocaleString("es-AR")} registros</span><span class="grow"></span>
      ${selectorPagina("historial")}${navPaginas("historial", h.pagina, h.paginas, "pag")}</div>`;
}

const VISTAS = { inicio: vInicio, usuarios: vUsuarios, facturacion: vFacturacion, administracion: vAdministracion,
  emitir: vEmitir, repositorios: vRepositorios, historial: vHistorial };

/* ══════════════════════════════════════════════════════════════════════════
   Cuenta del profesional editable desde cualquier tabla
   ══════════════════════════════════════════════════════════════════════════ */
function celdaCuenta(cuit, cuenta) {
  if (!cuit) return '<span class="muted">—</span>';
  return `<span class="cuenta" data-cuenta-de="${esc(cuit)}">${cuenta ? esc(cuenta) : '<span class="badge badge--err">sin cuenta</span>'}</span>
    <button class="icon-btn icon-btn--sm" data-action="cuenta-editar" data-cuit="${esc(cuit)}" data-valor="${esc(cuenta || "")}"
      title="Modificar la cuenta" aria-label="Modificar la cuenta">✎</button>`;
}
function editarCuenta(b) {
  const cel = b.parentElement;
  cel.dataset.antes = cel.innerHTML;
  cel.innerHTML = `<span class="cuenta-edit"><input class="input-cuenta" value="${esc(b.dataset.valor)}" maxlength="30"
      data-cuit="${esc(b.dataset.cuit)}" aria-label="Cuenta">
    <button class="btn btn-sm btn--primary" data-action="cuenta-guardar" data-cuit="${esc(b.dataset.cuit)}">Guardar</button>
    <button class="btn btn-sm" data-action="cuenta-cancelar">✕</button></span>`;
  const i = cel.querySelector("input"); i.focus(); i.select();
}
async function guardarCuenta(b) {
  const input = b.parentElement.querySelector("input");
  b.disabled = true;
  const r = await intentar(() => api("/api/profesionales/cuenta", { method: "PATCH", body: { cuit: b.dataset.cuit, cuenta: input.value } }));
  if (!r) { b.disabled = false; return; }
  toast(`Cuenta de ${r.profesional}: ${r.cuenta || "(sin cuenta)"}. Vale para todas sus prácticas.`);
  if (S.pp.det && $("#pp-cuerpo")) { S.pp.det.cuenta = r.cuenta; ppPintar(); }
  render();
}

/* ══════════════════════════════════════════════════════════════════════════
   Selector de profesional (lista en lugar de escribir)
   ══════════════════════════════════════════════════════════════════════════ */
async function opcionesProfesionales() {
  try { return await api(`/api/profesionales/opciones${qs({ periodo: S.periodo })}`); } catch (_) { return []; }
}
function selectorProfesional(seccion, profs) {
  const actual = seccion === "pp" ? ((S.pp.det || {}).cuit || "") : (S.filtroProf[seccion] || "");
  const op = (p) => `<option value="${esc(p.cuit)}" ${p.cuit === actual ? "selected" : ""}>${esc(p.nombre)} — ${esc(p.cuit)}</option>`;
  const con = (profs || []).filter((p) => p.con_datos), sin = (profs || []).filter((p) => !p.con_datos);
  return `<select class="sel-prof" data-action="filtro-prof" data-seccion="${seccion}" aria-label="Profesional">
    <option value="">Todos los profesionales</option>
    ${con.length ? `<optgroup label="Con datos en ${esc(etiquetaPeriodo(S.periodo))}">${con.map(op).join("")}</optgroup>` : ""}
    ${sin.length ? `<optgroup label="${con.length ? "Sin datos en el período" : "Profesionales"}">${sin.map(op).join("")}</optgroup>` : ""}
  </select>`;
}

/* ══════════════════════════════════════════════════════════════════════════
   Tablas: columnas visibles y orden ascendente/descendente (todas las secciones)
   ══════════════════════════════════════════════════════════════════════════ */
function _idTabla(t, i) {
  if (t.dataset.tabla) return t.dataset.tabla;
  const donde = t.closest("#modal") ? "modal:" + ($("#modal-titulo").textContent || "").split(":")[0]
    : t.closest("#drawer") ? "drawer" : S.seccion;
  t.dataset.tabla = `${donde}:${i}`;
  return t.dataset.tabla;
}
function _encabezados(t) {
  const fila = t.tHead && t.tHead.rows[0];
  return fila ? [...fila.cells] : [];
}
function _claveCol(th, i) {
  return th.dataset.col || (th.textContent || "").replace(/[▲▼]/g, "").trim().toLowerCase() || `c${i}`;
}
function _fijaCol(th) { return !!th.querySelector("input") || !(th.textContent || "").trim(); }
function _aplicarOcultas(t) {
  const id = t.dataset.tabla, ths = _encabezados(t);
  const ocultas = new Set(S.colsOcultas[id] || []);
  const idx = new Set(ths.map((th, i) => (!_fijaCol(th) && ocultas.has(_claveCol(th, i)) ? i : -1)).filter((i) => i >= 0));
  for (const tr of t.rows) {
    if (tr.cells.length !== ths.length) continue;
    [...tr.cells].forEach((c, i) => c.classList.toggle("col-oculta", idx.has(i)));
  }
}
function _valorCelda(td) {
  const txt = ((td && td.childNodes[0] && td.childNodes[0].textContent) || (td && td.textContent) || "").trim();
  const f = txt.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2,4})(?:,?\s+(\d{1,2}):(\d{2}))?/);
  if (f) return new Date(+(f[3].length === 2 ? "20" + f[3] : f[3]), f[2] - 1, f[1], f[4] || 0, f[5] || 0).getTime();
  const n = txt.replace(/^\$\s*/, "").replace(/\./g, "").replace(",", ".");
  if (/^-?\d+(\.\d+)?$/.test(n)) return Number(n);
  return txt.toLowerCase();
}
function _ordenarCliente(t) {
  const o = S.ordenCli[t.dataset.tabla];
  if (!o) return;
  const ths = _encabezados(t), i = ths.findIndex((th, j) => _claveCol(th, j) === o.k);
  if (i < 0) return;
  for (const tb of t.tBodies) {
    const filas = [...tb.rows];
    const datos = filas.filter((r) => r.cells.length === ths.length && !r.classList.contains("fila-subtotal"));
    const resto = filas.filter((r) => !datos.includes(r));
    datos.sort((a, b) => {
      const x = _valorCelda(a.cells[i]), y = _valorCelda(b.cells[i]);
      const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "es");
      return o.dir === "desc" ? -c : c;
    });
    const arriba = resto.filter((r) => r.classList.contains("fila-grupo")), abajo = resto.filter((r) => !arriba.includes(r));
    [...arriba, ...datos, ...abajo].forEach((r) => tb.appendChild(r));
  }
}
function _marcarOrden(t) {
  const srv = t.dataset.ordenSrv, o = srv ? S.ordenSrv[srv] : S.ordenCli[t.dataset.tabla];
  _encabezados(t).forEach((th, i) => {
    if (_fijaCol(th) || th.dataset.sinOrden || th.dataset.action) return;
    th.classList.add("th-ordenable");
    th.dataset.ordenar = _claveCol(th, i);
    let ind = th.querySelector(".ind-orden");
    const txt = o && o.k === _claveCol(th, i) ? (o.dir === "desc" ? " ▼" : " ▲") : "";
    if (!ind) { ind = document.createElement("span"); ind.className = "ind-orden"; th.appendChild(ind); }
    if (ind.textContent !== txt) ind.textContent = txt;
  });
}
function mejorarTablas() {
  $$("table").forEach((t, i) => {
    if (!t.tHead || t.closest(".cols-pop")) return;
    const id = _idTabla(t, i);
    const ths = _encabezados(t);
    if (ths.length >= 4 && !t.dataset.mejorada) {
      const ancla = t.closest(".tabla-wrap") || t;
      if (!(ancla.previousElementSibling && ancla.previousElementSibling.dataset && ancla.previousElementSibling.dataset.para === id)) {
        const d = document.createElement("div");
        d.className = "cols-ctrl"; d.dataset.para = id;
        d.innerHTML = `<button class="btn btn-sm" data-action="cols-abrir" data-tabla="${esc(id)}">Columnas ▾</button>`;
        ancla.parentNode.insertBefore(d, ancla);
      }
    }
    _marcarOrden(t);
    if (!t.dataset.mejorada) { _ordenarCliente(t); t.dataset.mejorada = "1"; }
    _aplicarOcultas(t);
  });
}
let _mejorarT = null;
new MutationObserver(() => { clearTimeout(_mejorarT); _mejorarT = setTimeout(mejorarTablas, 30); })
  .observe(document.body, { childList: true, subtree: true });
function abrirColumnas(boton) {
  const id = boton.dataset.tabla;
  const t = $$("table").find((x) => x.dataset.tabla === id);
  if (!t) return;
  $$(".cols-pop").forEach((p) => p.remove());
  const ocultas = new Set(S.colsOcultas[id] || []);
  const items = _encabezados(t).map((th, i) => (_fijaCol(th) ? "" : `<label class="check"><input type="checkbox" data-col-vis="${esc(_claveCol(th, i))}"
      data-tabla="${esc(id)}" ${ocultas.has(_claveCol(th, i)) ? "" : "checked"}> ${esc((th.textContent || "").replace(/[▲▼]/g, "").trim())}</label>`)).join("");
  const pop = document.createElement("div");
  pop.className = "cols-pop";
  pop.innerHTML = `<div class="cols-pop__head">Columnas visibles</div>${items}
    <div class="toolbar"><button class="btn btn-sm" data-action="cols-todas" data-tabla="${esc(id)}">Mostrar todas</button>
    <button class="btn btn-sm" data-action="cols-cerrar">Listo</button></div>`;
  boton.parentNode.appendChild(pop);
}

/* ══════════════════════════════════════════════════════════════════════════
   Totales por profesional (solo lectura)
   ══════════════════════════════════════════════════════════════════════════ */
function ppParams() {
  return { periodo: S.pp.todos ? "" : S.periodo, desde: S.pp.desde, hasta: S.pp.hasta, estado: S.pp.estado };
}
async function ppAbrir() {
  abrirModal("Totales por profesional", `
    <div class="toolbar pp-filtros">
      <span class="badge">Solo lectura</span>
      <label>Período<select data-pp="todos">
        <option value="" ${!S.pp.todos ? "selected" : ""}>${esc(etiquetaPeriodo(S.periodo))}</option>
        <option value="1" ${S.pp.todos ? "selected" : ""}>Todos los períodos</option></select></label>
      <label>Fecha desde<input type="date" data-pp="desde" value="${esc(S.pp.desde)}"></label>
      <label>Fecha hasta<input type="date" data-pp="hasta" value="${esc(S.pp.hasta)}"></label>
      <label>Estado<select data-pp="estado">
        ${[["", "Todas (sin eliminadas)"], ["PENDIENTE", "Pendientes"], ["APROBADA", "Aprobadas"], ["EMITIDA", "Emitidas"]]
          .map(([v, l]) => `<option value="${v}" ${S.pp.estado === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label>Profesional<span id="pp-selector"></span></label>
      <span class="grow"></span>
      <button class="btn btn-sm" data-action="pp-limpiar">Limpiar fechas</button>
      <button class="btn btn-sm" data-action="pp-excel">Exportar a Excel</button>
    </div>
    <div id="pp-cuerpo"><div class="cargando">Cargando…</div></div>`);
  const profs = await opcionesProfesionales();
  const sel = $("#pp-selector");
  if (sel) sel.innerHTML = selectorProfesional("pp", profs);
  await ppCargar();
}
async function ppCargar() {
  const cuerpo = $("#pp-cuerpo");
  if (!cuerpo) return;
  try {
    if (S.pp.det) S.pp.det = await api(`/api/practicas/por-profesional/${encodeURIComponent(S.pp.det.cuit)}${qs(ppParams())}`);
    else S.pp.data = await api(`/api/practicas/por-profesional${qs(ppParams())}`);
    ppPintar();
  } catch (e) { cuerpo.innerHTML = `<div class="note note--err">${esc(e.message)}</div>`; }
}
function ppPintar() {
  const cuerpo = $("#pp-cuerpo");
  if (cuerpo) cuerpo.innerHTML = S.pp.det ? ppDetalleHtml() : ppListaHtml();
}
const cnt = (n) => Number(n || 0).toLocaleString("es-AR", { maximumFractionDigits: 2 });
function ppListaHtml() {
  const d = S.pp.data;
  if (!d || !d.filas.length) return '<div class="vacio">No hay prácticas extraídas para estos filtros.</div>';
  const q = S.pp.q.trim().toLowerCase();
  let filas = d.filas.filter((f) => !q || (f.profesional || "").toLowerCase().includes(q) || (f.cuit || "").includes(q));
  const k = S.pp.orden, dir = S.pp.asc ? 1 : -1;
  filas = [...filas].sort((a, b) => (typeof a[k] === "number" ? (a[k] - b[k]) : String(a[k] || "").localeCompare(String(b[k] || ""))) * dir);
  const th = (key, l, num) => `<th class="${num ? "num" : ""} th-orden" data-action="pp-orden" data-k="${key}">${l}${S.pp.orden === key ? (S.pp.asc ? " ▲" : " ▼") : ""}</th>`;
  const t = d.totales;
  return `<div class="toolbar"><input class="search" type="search" placeholder="Buscar profesional o CUIT" value="${esc(S.pp.q)}" data-pp-buscar>
      <span class="muted">${filas.length} de ${t.profesionales} profesionales. Clic en un profesional para ver el detalle.</span></div>
    <div class="tabla-wrap h-52vh"><table class="t-compacta t-pp">
      <thead><tr>${th("profesional", "Profesional")}${th("cuit", "CUIT")}
        ${th("amb_cant", "Ambulatorio<br>cantidad", 1)}${th("amb_total", "Ambulatorio<br>total extraído", 1)}
        ${th("esp_cant", "Prácticas Esp<br>cantidad", 1)}${th("esp_total", "Prácticas Esp<br>total extraído", 1)}
        ${th("total", "Total<br>extraído", 1)}</tr></thead>
      <tbody>${filas.map((f) => `<tr class="fila-link" data-action="pp-ver" data-cuit="${esc(f.cuit || "")}">
        <td><a href="#">${esc(f.profesional)}</a></td><td>${esc(f.cuit || "")}</td>
        <td class="num">${cnt(f.amb_cant)}</td><td class="num">${money(f.amb_total)}</td>
        <td class="num">${cnt(f.esp_cant)}</td><td class="num">${money(f.esp_total)}</td>
        <td class="num"><b>${money(f.total)}</b></td></tr>`).join("")}</tbody>
      <tfoot><tr><td>Total (${t.profesionales} profesionales)</td><td></td>
        <td class="num">${cnt(t.amb_cant)}</td><td class="num">${money(t.amb_total)}</td>
        <td class="num">${cnt(t.esp_cant)}</td><td class="num">${money(t.esp_total)}</td>
        <td class="num">${money(t.total)}</td></tr></tfoot>
    </table></div>
    <p class="muted">Ambulatorio cuenta la cantidad informada en cada línea. Prácticas Esp cuenta prácticas: cada una viene
      en dos filas del reporte (honorario y gasto). Los importes son los considerados para facturar; el Total Fact. informativo no se suma.</p>`;
}
function ppDetalleHtml() {
  const d = S.pp.det, r = d.resumen || { amb_cant: 0, amb_total: 0, esp_cant: 0, esp_total: 0, total: 0 };
  const grupos = ["AMBULATORIO", "PRACTICAS_ESP"].map((t) => [t, d.filas.filter((f) => f.tipo === t)]).filter(([, f]) => f.length);
  return `<div class="toolbar"><button class="btn btn-sm" data-action="pp-volver">← Volver a la lista</button>
      <b>${esc(d.profesional)}</b><span class="muted">CUIT ${esc(d.cuit)} · Cuenta</span> ${celdaCuenta(d.cuit, d.cuenta)}</div>
    <div class="stats my-2">
      <div class="stat"><b>${cnt(r.amb_cant)}</b><span>ambulatorio: cantidad</span></div>
      <div class="stat"><b>${money(r.amb_total)}</b><span>ambulatorio: total extraído</span></div>
      <div class="stat"><b>${cnt(r.esp_cant)}</b><span>prácticas esp: cantidad</span></div>
      <div class="stat"><b>${money(r.esp_total)}</b><span>prácticas esp: total extraído</span></div>
      <div class="stat"><b>${money(r.total)}</b><span>total extraído</span></div>
    </div>
    ${grupos.length ? `<div class="tabla-wrap h-52vh"><table class="t-compacta">
      <thead><tr><th>Fecha</th><th>Afiliado</th><th>Código</th><th>H/G</th><th class="num">Cant.</th><th class="num">Honorario</th>
        <th class="num">Gasto</th><th class="num">Importe</th><th class="num">Total Fact. (info)</th><th>RRN</th><th>Estado</th><th>Control</th></tr></thead>
      ${grupos.map(([t, filas]) => `<tbody><tr class="fila-grupo"><td colspan="12">${esc(TIPOS[t])} — ${filas.length} líneas</td></tr>
        ${filas.map((p) => `<tr><td>${fechaLocal(p.fecha_prestacion)}</td>
          <td>${esc(p.afiliado_denominacion || "")}<span class="sub">${esc(p.afiliado_numero || "")}</span></td>
          <td>${esc(p.cod_practica || "")}<span class="sub">${esc(p.descripcion || "")}</span></td><td>${esc(p.tipo_importe || "")}</td>
          <td class="num">${cnt(p.cantidad)}</td><td class="num">${money(p.honorario)}</td><td class="num">${money(p.gasto)}</td>
          <td class="num">${money(p.total)}</td><td class="num muted">${p.total_fact != null && Number(p.total_fact) !== Number(p.total) ? money(p.total_fact) : ""}</td>
          <td>${esc(p.rrn || "")}</td><td>${badgeEstado(p.estado)}</td><td>${badgeControl(p.control)}</td></tr>`).join("")}
        <tr class="fila-subtotal"><td colspan="5">Subtotal ${esc(TIPOS[t])}</td>
          <td class="num">${money(filas.reduce((a, f) => a + Number(f.honorario || 0), 0))}</td>
          <td class="num">${money(filas.reduce((a, f) => a + Number(f.gasto || 0), 0))}</td>
          <td class="num">${money(filas.reduce((a, f) => a + Number(f.total || 0), 0))}</td><td colspan="4"></td></tr></tbody>`).join("")}
    </table></div>` : '<div class="vacio">Sin prácticas para estos filtros.</div>'}`;
}

/* ══════════════════════════════════════════════════════════════════════════
   Drawer de práctica: edición + historial de versiones
   ══════════════════════════════════════════════════════════════════════════ */
async function editarPractica(id, soloVersiones = false) {
  const r = await api(`/api/practicas/${id}/versiones`);
  const p = r.practica;
  const val = (k) => (k === "fecha_prestacion" ? fechaLocal(p[k]) : (p[k] ?? ""));
  const editable = !["EMITIDA", "ELIMINADA"].includes(p.estado) && !soloVersiones;
  abrirDrawer(`${p.afiliado_denominacion || "Práctica"} (${TIPOS[p.tipo]})`, `
    <div class="muted">${esc(p.profesional_nombre)} · CUIT ${esc(p.cuit)} ${badgeEstado(p.estado)}</div>
    <div class="stats">
      <div class="stat"><b>${money(p.total)}</b><span>importe considerado (honorario + gasto)</span></div>
      ${p.total_fact != null ? `<div class="stat stat--info"><b>${money(p.total_fact)}</b><span>Total Fact. del reporte: dato informativo, no se suma</span></div>` : ""}
      <div class="stat"><b>${money(p.saldo)}</b><span>saldo</span></div>
      <div class="stat"><b>${money(p.anticipo)}</b><span>anticipo</span></div>
    </div>
    ${p.observaciones ? `<div class="note">${esc(p.observaciones)}</div>` : ""}
    ${editable ? `<form class="grid-form" data-form="practica" data-id="${p.id}">
      ${CAMPOS_EDIT.map(([k, l]) => `<label>${esc(l)}<input name="${k}" value="${esc(val(k))}"></label>`).join("")}
      <label>Cuenta solo para esta práctica<input name="cuenta" maxlength="20" value="${esc(p.cuenta || "")}" placeholder="la del profesional"></label>
      <div class="toolbar"><button class="btn btn--primary" type="submit">Guardar cambios</button></div>
    </form>` : ""}
    ${p.datos_origen && p.datos_origen._texto ? `<details><summary>Fila tal como salió del reporte</summary>
      <p class="muted">Lectura: ${esc(p.datos_origen._estrategia || "")}</p><div class="log">${esc(p.datos_origen._texto)}</div></details>` : ""}
    <h3>Versiones</h3>
    <table><thead><tr><th>v.</th><th>Acción</th><th>Usuario</th><th>Fecha</th><th></th></tr></thead><tbody>
      ${r.versiones.map((x) => `<tr><td>${x.version}</td><td>${esc(x.accion)}<span class="sub">Hon. ${money(x.datos.honorario)}, gasto ${money(x.datos.gasto)}, cant. ${cant(x.datos.cantidad)}</span></td>
        <td>${esc(x.usuario || "")}</td><td>${fechaUTC(x.fecha)}</td>
        <td>${editable && x.version !== p.version ? `<button class="btn btn-sm" data-action="restaurar-version" data-id="${p.id}" data-v="${x.version}">Restaurar</button>` : ""}</td></tr>`).join("")}
    </tbody></table>`);
}

/* ══════════════════════════════════════════════════════════════════════════
   Eventos (delegación)
   ══════════════════════════════════════════════════════════════════════════ */
let _buscarT = null;
document.addEventListener("input", (e) => {
  if (e.target.matches("[data-pp-buscar]")) {
    S.pp.q = e.target.value;
    clearTimeout(_buscarT);
    _buscarT = setTimeout(() => { ppPintar(); const n = $("[data-pp-buscar]"); if (n) { n.focus(); n.setSelectionRange(n.value.length, n.value.length); } }, 200);
    return;
  }
  const b = e.target.closest("[data-buscar]");
  if (!b) return;
  clearTimeout(_buscarT);
  _buscarT = setTimeout(() => { S.q[b.dataset.buscar] = b.value; if (S.pag[b.dataset.buscar]) reiniciarLista(b.dataset.buscar); guardarEstado(); render().then(() => { const n = $(`[data-buscar="${b.dataset.buscar}"]`); if (n) { n.focus(); n.setSelectionRange(n.value.length, n.value.length); } }); }, 350);
});

document.addEventListener("change", async (e) => {
  const t = e.target;
  if (t.matches("[data-sel]")) {
    const sec = t.dataset.sel, id = Number(t.value);
    if (S.selTodo[sec] && cubreTodo(sec)) {   // "todas" → selección explícita menos la destildada
      S.selTodo[sec] = false;
      S.sel[sec] = (S.cache[sec] || []).map((f) => f.id);
    }
    const s = new Set(S.sel[sec]); t.checked ? s.add(id) : s.delete(id);
    S.sel[sec] = [...s];
    if (cubreTodo(sec) && S.sel[sec].length === (S.cache[sec] || []).length) { S.selTodo[sec] = true; S.sel[sec] = []; }
    guardarEstado(); refrescarSeleccion(sec);
  } else if (t.matches("[data-sel-todas]")) {
    const sec = t.dataset.selTodas;
    const pagina = (S.cache[sec] || []).map((f) => f.id);
    if (cubreTodo(sec)) {                     // se ven todas: tildar = todas las que coinciden
      S.selTodo[sec] = t.checked; S.sel[sec] = [];
      $$(`[data-sel="${sec}"]`).forEach((c) => { c.checked = t.checked; });
      guardarEstado(); refrescarSeleccion(sec);
      return;
    }
    const set = new Set(S.sel[sec]);
    if (t.checked) pagina.forEach((i) => set.add(i)); else { pagina.forEach((i) => set.delete(i)); S.selTodo[sec] = false; }
    S.sel[sec] = [...set]; guardarEstado(); render();
  } else if (t.matches('[data-action="ver-eliminadas"]')) {
    S.verEliminadas = t.checked; reiniciarLista("administracion"); guardarEstado(); render();
  } else if (t.matches("[data-pp]")) {
    const k = t.dataset.pp;
    S.pp[k] = k === "todos" ? !!t.value : t.value;
    await ppCargar();
  } else if (t.matches("[data-col-vis]")) {
    const id = t.dataset.tabla, set = new Set(S.colsOcultas[id] || []);
    if (t.checked) set.delete(t.dataset.colVis); else set.add(t.dataset.colVis);
    S.colsOcultas[id] = [...set];
    const tabla = $$("table").find((x) => x.dataset.tabla === id);
    if (tabla) _aplicarOcultas(tabla);
    guardarEstado();
  } else if (t.matches('[data-action="filtro-prof"]')) {
    const sec = t.dataset.seccion;
    if (sec === "pp") { S.pp.det = t.value ? { cuit: t.value } : null; await ppCargar(); return; }
    S.filtroProf[sec] = t.value;
    if (["administracion", "emitir"].includes(sec)) reiniciarLista(sec);
    guardarEstado(); render();
  } else if (t.matches('[data-action="por-pagina"]')) {
    const sec = t.dataset.seccion;
    S.porPagina[sec] = Number(t.value);
    if (sec === "historial") S.q.historial = { ...(S.q.historial || {}), pagina: 1 };
    else S.pag[sec] = 1;
    if (Number(t.value) === 0 && sec !== "historial" && (S.meta[sec] || {}).total > 3000) toast("Cargando todas las filas: puede tardar unos segundos");
    guardarEstado(); render();
  } else if (t.matches('[data-action="filtro-control"]')) {
    S.filtroControl = t.value; reiniciarLista("administracion"); guardarEstado(); render();
  } else if (t.matches('[data-action="tipo-emitir"]')) {
    S.tipoEmitir = t.value; reiniciarLista("emitir"); guardarEstado(); render();
  } else if (t.id === "imp-file" && t.files.length) {
    const fd = new FormData(); fd.append("file", t.files[0]); fd.append("reemplazar", $("#imp-reemplazar").checked);
    const r = await intentar(() => api("/api/usuarios/importar", { method: "POST", form: fd }));
    if (r) toast(`Base importada: ${r.profesionales_nuevos} profesionales nuevos, ${r.accesos_nuevos} accesos nuevos, ${r.accesos_actualizados} actualizados, ${r.sin_credenciales} sin credenciales.`);
    t.value = ""; render();
  } else if (t.id === "subir-pdf" && t.files.length) {
    const fd = new FormData(); fd.append("tipo", S.tipoAdmin); fd.append("periodo", S.periodo);
    [...t.files].forEach((f) => fd.append("files", f));
    const r = await intentar(() => api("/api/archivos/subir", { method: "POST", form: fd }));
    if (r) {
      const react = r.reactivados || [];
      const listos = [...r.creados, ...react];
      const otros = [...new Set(listos.map((x) => x.tipo).filter((x) => x && x !== S.tipoAdmin))];
      let msg = `${r.creados.length} PDF cargados`;
      if (react.length) msg += `, ${react.length} que ya estaban cargados sin prácticas quedaron listos para analizar de nuevo`;
      if (r.rechazados.length) msg += `, ${r.rechazados.length} rechazados (${r.rechazados.map((x) => x.motivo).join("; ")})`;
      if (otros.length) msg += `. Según su encabezado, ${listos.filter((x) => x.tipo !== S.tipoAdmin).length} son de ${otros.map((x) => TIPOS[x]).join(", ")} y se cargaron ahí`;
      // si todo lo cargado es del otro tipo, se pasa a esa solapa para que el botón Analizar sea el correcto
      if (listos.length && listos.every((x) => x.tipo && x.tipo === listos[0].tipo) && listos[0].tipo !== S.tipoAdmin) { S.tipoAdmin = listos[0].tipo; reiniciarLista("administracion"); S.verEliminadas = false; }
      toast(listos.length ? `${msg}. Tocá Analizar ${TIPOS[listos[0].tipo || S.tipoAdmin]}.` : `${msg}.`, !listos.length && r.rechazados.length > 0);
    }
    t.value = ""; render();
  }
});

function refrescarSeleccion(sec) {
  const s = new Set(S.sel[sec]);
  const todo = S.selTodo[sec];
  $$(`[data-sel="${sec}"]`).forEach((c) => {
    const on = todo || s.has(Number(c.value));
    c.checked = on; c.closest("tr").classList.toggle("is-sel", on);
  });
  const cab = $(`[data-sel-todas="${sec}"]`);
  if (cab) cab.checked = todo || ((S.cache[sec] || []).length > 0 && (S.cache[sec] || []).every((f) => s.has(f.id)));
  const vieja = $(".bulk"); if (vieja) vieja.remove();
  $("#vista").insertAdjacentHTML("beforeend", barraMasiva(sec));
  const ex = $(`[data-action="exportar"][data-seccion="${sec}"]`);
  if (ex) ex.textContent = etiquetaExportar(sec);
  if (sec === "emitir") actualizarTarjeta();
  if (sec === "emitir") { const b = $('[data-action="preparar"]'); const n = nSeleccion(sec);
    if (b) b.textContent = `Preparar template${n ? ` (${n.toLocaleString("es-AR")} seleccionadas)` : ` (${(S.meta.emitir || {}).total || 0})`}`; }
}

document.addEventListener("submit", async (e) => {
  const f = e.target.closest("[data-form]");
  if (!f || f.id === "login-form") return;
  e.preventDefault();
  const d = Object.fromEntries(new FormData(f));
  const tipo = f.dataset.form;
  if (tipo === "prof" || tipo === "prof-nuevo") {
    const body = { ...d, activo: tipo === "prof-nuevo" ? true : !!d.activo };
    const r = await intentar(() => tipo === "prof"
      ? api(`/api/profesionales/${f.dataset.id}`, { method: "PUT", body })
      : api("/api/profesionales", { method: "POST", body }), "Profesional guardado");
    if (r) { await verProfesional(r.id); render(); }
  } else if (tipo === "acceso") {
    const r = await intentar(() => api(`/api/profesionales/${f.dataset.prof}/accesos`, { method: "POST", body: d }), "Acceso agregado");
    if (r) { await verProfesional(f.dataset.prof); render(); }
  } else if (tipo === "parametros") {
    const val = {};
    for (const [k, x] of Object.entries(d)) {
      const [c, i] = k.split(".");
      if (i === undefined) val[c] = Number(x);
      else { val[c] = val[c] || []; if (x !== "") val[c][Number(i)] = Number(x); }
    }
    if ((val.ventana_horaria || []).length !== 2) val.ventana_horaria = [];
    await intentar(() => api("/api/facturacion/parametros", { method: "PUT", body: val }), "Parámetros guardados");
  } else if (tipo === "practica") {
    const r = await intentar(() => api(`/api/practicas/${f.dataset.id}`, { method: "PATCH", body: d }),
      (x) => `Práctica guardada (versión ${x.version})`);
    if (r) { S.preview = null; await editarPractica(r.id); render(); }
  } else if (tipo === "masiva") {
    const sec = S.seccion, n = nSeleccion(sec);
    const { importe_reporte_a, ...campos } = d;
    const cambios = Object.fromEntries(Object.entries(campos).filter(([, v]) => String(v).trim() !== ""));
    if (!Object.keys(cambios).length && !importe_reporte_a) { toast("No completaste ningún campo para cambiar", true); return; }
    const body = S.selTodo[sec] ? { accion: "editar", filtro: filtroActual(sec) } : { accion: "editar", ids: S.sel[sec] };
    if (Object.keys(cambios).length) body.cambios = cambios;
    if (importe_reporte_a) body.importe_reporte_a = importe_reporte_a;
    const nombres = { cuenta: "Cuenta", ...Object.fromEntries(CAMPOS_EDIT) };
    const detalle = [...Object.entries(cambios).map(([k, v]) => `${nombres[k] || k}: "${v}"`),
      ...(importe_reporte_a ? [`${nombres[importe_reporte_a]}: el importe impreso en el reporte de cada fila`] : [])].join(" · ");
    if (!(await confirmar(`¿Aplicar a ${n.toLocaleString("es-AR")} prácticas?`, detalle))) return;
    const r = await intentar(() => api("/api/practicas/bulk", { method: "POST", body }));
    if (r) {
      toast(`${r.procesadas} editadas${r.saltadas ? `, ${r.saltadas} sin cambios` : ""}`);
      S.preview = null; guardarEstado(); render(); actualizarContadores();
    }
  } else if (tipo === "historial") {
    S.q.historial = { ...d, pagina: 1 }; guardarEstado(); render();
  }
});

document.addEventListener("click", async (e) => {
  const ir = e.target.closest("[data-ir]");
  if (ir) { location.hash = "#/" + ir.dataset.ir; return; }
  if (e.target.closest('a[href="#"]')) e.preventDefault();
  if (!e.target.closest(".cols-pop") && !e.target.closest('[data-action="cols-abrir"]')) $$(".cols-pop").forEach((p) => p.remove());
  const th = e.target.closest("th[data-ordenar]");
  if (th && !e.target.closest("input")) {
    const t = th.closest("table"), k = th.dataset.ordenar, srv = t.dataset.ordenSrv;
    const actual = srv ? S.ordenSrv[srv] : S.ordenCli[t.dataset.tabla];
    const nuevo = { k, dir: actual && actual.k === k && actual.dir === "asc" ? "desc" : "asc" };
    if (srv) { S.ordenSrv[srv] = nuevo; S.pag[srv] = 1; guardarEstado(); render(); return; }
    S.ordenCli[t.dataset.tabla] = nuevo; guardarEstado(); _ordenarCliente(t); _marcarOrden(t); return;
  }
  const b = e.target.closest("[data-action]");
  if (!b || b.matches("input[type=checkbox]") || b.tagName === "SELECT") return;
  const a = b.dataset.action, id = b.dataset.id;
  if (b.tagName === "A") e.preventDefault();

  switch (a) {
    case "logout": location.href = "/"; break;
    case "cerrar-drawer": cerrarDrawer(); break;
    case "cerrar-modal": cerrarModal(); break;

    /* Usuarios */
    case "importar-base": $("#imp-file").click(); break;
    case "nuevo-prof": nuevoProfesional(); break;
    case "ver-prof": await intentar(() => verProfesional(id)); break;
    case "borrar-prof":
      if (await confirmar("¿Eliminar profesional?", "Se borran también sus accesos a Conexia. Las prácticas ya extraídas se conservan.")) {
        if (await intentar(() => api(`/api/profesionales/${id}`, { method: "DELETE" }), "Profesional eliminado")) { cerrarDrawer(); render(); }
      }
      break;
    case "ver-clave": {
      const r = await intentar(() => api(`/api/accesos/${id}/clave`));
      if (r) { const s = $(`#clave-${id}`); s.textContent = r.clave; setTimeout(() => { s.textContent = "••••••"; }, 15000); }
      break;
    }
    case "editar-acceso": {
      abrirModal("Editar acceso", `<form class="grid-form" data-acc-form>
        <label>Usuario de Conexia<input name="usuario_conexia" value="${esc(b.dataset.usuario)}" required></label>
        <label>Nueva clave (vacío = no cambiar)<input name="clave" type="password" autocomplete="new-password"></label>
        <label>Estado<select name="estado"><option value="">Sin cambio</option><option value="ok">ok</option><option value="inactiva">inactiva</option></select></label></form>`,
        `<button class="btn" data-action="cerrar-modal">Cancelar</button><button class="btn btn--primary" data-action="guardar-acceso" data-id="${id}" data-prof="${b.dataset.prof}">Guardar</button>`, true);
      break;
    }
    case "guardar-acceso": {
      const d = Object.fromEntries(new FormData($("[data-acc-form]")));
      if (!d.clave) delete d.clave; if (!d.estado) delete d.estado;
      if (await intentar(() => api(`/api/accesos/${id}`, { method: "PUT", body: d }), "Acceso actualizado")) {
        cerrarModal(); await verProfesional(b.dataset.prof); render();
      }
      break;
    }
    case "borrar-acceso":
      if (await confirmar("¿Eliminar este acceso?")) {
        if (await intentar(() => api(`/api/accesos/${id}`, { method: "DELETE" }), "Acceso eliminado")) { await verProfesional(b.dataset.prof); render(); }
      }
      break;

    /* Facturación */
    case "iniciar": {
      const tipo = b.dataset.tipo;
      if (!(await confirmar(`¿Iniciar ${TIPOS[tipo]}?`, `Se descargará el Reporte Facturación de ${etiquetaPeriodo(S.periodo)} CUIT por CUIT, agrupado por usuario de Conexia y respetando las pausas anti-bloqueo.`))) break;
      const r = await intentar(() => api("/api/facturacion/iniciar", { method: "POST", body: { tipo, periodo: S.periodo, redescargar: $("#redescargar").checked } }),
        (x) => x.reanudado ? `Se retomó la descarga de ${TIPOS[tipo]} donde había quedado` : `Descarga de ${TIPOS[tipo]} en cola: ${x.total} tareas`);
      if (r) refrescarJobs(true);
      break;
    }
    case "job": {
      const acc = b.dataset.accion;
      if (acc === "cancelar" && !(await confirmar("¿Cancelar la descarga?", "Lo ya descargado queda guardado."))) break;
      if (await intentar(() => api(`/api/facturacion/jobs/${id}/${acc}`, { method: "POST" }), "Listo")) refrescarJobs(true);
      break;
    }

    /* Administración / emitir */
    case "analizar": {
      const tipo = b.dataset.tipo;
      if (S.tipoAdmin !== tipo) { S.tipoAdmin = tipo; reiniciarLista("administracion"); S.verEliminadas = false; }
      guardarEstado();
      const r = await intentar(() => api("/api/practicas/analizar", { method: "POST", body: { tipo, periodo: S.periodo } }));
      if (r) {
        S.analisis[tipo] = r;
        if (r.estado === "ejecutando") { seguirAnalisis(tipo); render(); }
        else { S.ultimoAnalisis = { ...r, tipo }; toast(r.total ? "Análisis terminado" : "No hay reportes nuevos para analizar"); render(); }
      }
      break;
    }
    case "reanalizar": {
      b.disabled = true; b.textContent = "Leyendo…";
      const r = await intentar(() => api(`/api/archivos/${id}/reanalizar`, { method: "POST" }));
      if (r) {
        if (r.estado === "ejecutando") { S.analisis[r.tipo] = r; seguirAnalisis(r.tipo); toast("Leyendo el reporte en segundo plano…"); }
        else toast(r.errores ? "Sigue sin poder leerse: revisá el PDF" : `Leído: ${r.nuevas} prácticas nuevas`, !!r.errores);
      }
      cerrarModal(); render(); actualizarContadores();
      break;
    }
    case "eliminar-reporte": {
      const sin = await api(`/api/archivos/${id}`, { method: "DELETE" }).then(() => true).catch((e) => e);
      if (sin === true) { toast("Reporte eliminado"); cerrarModal(); render(); actualizarContadores(); break; }
      const msg = String(sin.message || sin);
      if (!/tiene \d+ práctica/.test(msg)) { toast(msg, true); break; }     // emitidas u otro error: se informa
      const n = (msg.match(/(\d+)/) || [])[1];
      if (await confirmar("¿Eliminar el reporte y sus prácticas?",
        `${msg}. Se eliminan el PDF y sus ${n} práctica(s) pendientes o aprobadas (queda registrado en el Historial). Podés volver a subirlo o bajarlo con el bot.`)) {
        const r = await intentar(() => api(`/api/archivos/${id}?con_practicas=true`, { method: "DELETE" }));
        if (r) { toast(`Reporte eliminado con ${r.practicas_eliminadas} práctica(s)`); cerrarModal(); render(); actualizarContadores(); }
      }
      break;
    }
    case "descartar":
      if (await confirmar("¿Descartar este reporte?", "Se borra el PDF de la aplicación (queda registrado en el Historial). Podés volver a subirlo o descargarlo con el bot.")) {
        if (await intentar(() => api(`/api/archivos/${id}`, { method: "DELETE" }), "Reporte descartado")) { render(); actualizarContadores(); }
      }
      break;
    case "ir-pagina": S.pag[b.dataset.seccion] = Number(b.dataset.p); guardarEstado(); render(); $("#vista").scrollIntoView(); break;
    case "sel-todo": S.selTodo[b.dataset.seccion] = true; guardarEstado(); render(); break;
    case "subir-pdf": $("#subir-pdf").click(); break;
    case "editar-practica": await intentar(() => editarPractica(id)); break;
    case "versiones": await intentar(() => editarPractica(id, true)); break;
    case "restaurar-version":
      if (await intentar(() => api(`/api/practicas/${id}/restaurar-version`, { method: "POST", body: { version: Number(b.dataset.v) } }), "Versión restaurada")) {
        await editarPractica(id); render();
      }
      break;
    case "uno": case "masivo": {
      const sec = S.seccion;
      const porFiltro = a === "masivo" && S.selTodo[sec];
      const ids = a === "uno" ? [Number(id)] : S.sel[sec];
      const n = a === "uno" ? 1 : nSeleccion(sec);
      const acc = b.dataset.accion;
      const body = porFiltro ? { accion: acc, filtro: filtroActual(sec) } : { ids, accion: acc };
      if (acc === "aprobar") {
        const conDif = porFiltro ? 0 : (S.cache[sec] || []).filter((f) => ids.includes(f.id) && f.control === "DIFERENCIA").length;
        if (conDif && !(await confirmar(`¿Aprobar igual?`, `${conDif} de las prácticas seleccionadas vienen de reportes cuyo control de totales no coincide. No se podrán emitir sin justificar.`))) break;
      } else if (a === "masivo" && ["eliminar", "devolver"].includes(acc)) {
        if (!(await confirmar(`¿Eliminar ${n.toLocaleString("es-AR")} prácticas?`, acc === "devolver" ? "Vuelven a Administración de prácticas." : "Quedan en 'Ver eliminadas' y se pueden restaurar."))) break;
      }
      const r = await intentar(() => api("/api/practicas/bulk", { method: "POST", body }));
      if (r) {
        const verbo = { aprobar: "aprobadas", eliminar: "eliminadas", devolver: "devueltas a Administración", restaurar: "restauradas", editar: "editadas" }[acc];
        toast(`${r.procesadas} ${verbo}${r.saltadas ? `, ${r.saltadas} sin cambios` : ""}`);
        if (porFiltro && acc !== "editar") reiniciarLista(sec);
        else S.sel[sec] = acc === "editar" ? S.sel[sec] : S.sel[sec].filter((x) => !ids.includes(x));
        S.preview = null; guardarEstado(); render(); actualizarContadores();
      }
      break;
    }
    case "masiva-abrir": abrirMasiva(); break;
    case "masiva-cerrar": cerrarModal(); break;
    case "limpiar-sel": S.sel[b.dataset.seccion] = []; S.selTodo[b.dataset.seccion] = false; guardarEstado(); render(); break;
    case "preparar": {
      const usarIds = S.sel.emitir.length && !S.selTodo.emitir;
      const r = await intentar(() => api("/api/templates/preparar", { method: "POST",
        body: { ids: usarIds ? S.sel.emitir : null, filtro: usarIds ? null : filtroActual("emitir"), periodo: S.periodo } }));
      if (r) { S.preview = r; render(); toast(`Template preparado: ${r.totales.filas} filas. Abrí la vista previa.`); }
      break;
    }
    case "vista-previa": modalVistaPrevia(); break;
    case "cols-abrir": abrirColumnas(b); break;
    case "cuenta-editar": editarCuenta(b); break;
    case "cuenta-guardar": await guardarCuenta(b); break;
    case "cuenta-cancelar": { const cel = b.closest(".cuenta-edit").parentElement; cel.innerHTML = cel.dataset.antes || ""; break; }
    case "actualizar-codigos": {
      if (!(await confirmar("¿Actualizar los códigos de práctica?",
        "Se recalcula el código EVWEB de todas las prácticas pendientes y aprobadas desde su código original (Ambulatorio: A4201010 → 420101). Los códigos que cambiaste a mano se respetan, las prácticas ya emitidas no se tocan y cada cambio queda como nueva versión."))) break;
      b.disabled = true; b.textContent = "Actualizando…";
      const r = await intentar(() => api("/api/practicas/actualizar-codigos", { method: "POST", body: {} }));
      if (r) toast(`${r.actualizadas} código(s) actualizados de ${r.revisadas} prácticas` + (r.editadas_a_mano ? `; ${r.editadas_a_mano} editados a mano se respetaron` : "") + (r.emitidas_sin_tocar ? `; ${r.emitidas_sin_tocar} ya emitidas sin tocar` : ""));
      render();
      break;
    }
    case "cols-cerrar": $$(".cols-pop").forEach((p) => p.remove()); break;
    case "cols-todas": {
      S.colsOcultas[b.dataset.tabla] = []; guardarEstado();
      const tabla = $$("table").find((x) => x.dataset.tabla === b.dataset.tabla);
      if (tabla) _aplicarOcultas(tabla);
      $$(".cols-pop [data-col-vis]").forEach((c) => { c.checked = true; });
      break;
    }
    case "pp-abrir": S.pp.det = null; await ppAbrir(); break;
    case "pp-ver": S.pp.det = { cuit: b.dataset.cuit }; await ppCargar(); break;
    case "pp-volver": S.pp.det = null; await ppCargar(); break;
    case "pp-orden": S.pp.asc = S.pp.orden === b.dataset.k ? !S.pp.asc : true; S.pp.orden = b.dataset.k; ppPintar(); break;
    case "pp-limpiar": S.pp.desde = ""; S.pp.hasta = ""; $$('[data-pp="desde"],[data-pp="hasta"]').forEach((i) => { i.value = ""; }); await ppCargar(); break;
    case "pp-excel": await descargarPost(`/api/practicas/por-profesional/excel${qs(ppParams())}`, undefined, b); break;
    case "exportar": await descargarPost("/api/practicas/exportar", { ...seleccionParaServidor(b.dataset.seccion), seccion: b.dataset.seccion }, b); break;
    case "exportar-facturacion": await descargarPost(`/api/facturacion/exportar${qs({ periodo: S.periodo })}`, undefined, b); break;
    case "ver-control": await intentar(() => verControl(id)); break;
    case "criterio": {
      const r = await intentar(() => api(`/api/archivos/${id}/criterio`, { method: "POST", body: { criterio: b.dataset.criterio } }));
      if (r) { toast(`${r.cambiadas} práctica(s) actualizadas. Control: ${(CONTROL[r.estado] || [, r.estado])[1]}`); await verControl(id); render(); }
      break;
    }
    case "revisar-cargado": {
      if (!(await confirmar(`¿Revisar la información cargada de ${etiquetaPeriodo(S.periodo)}?`,
        "Se releen todos los reportes del período (Ambulatorio y Prácticas Esp) con los controles actuales y se corrigen las prácticas pendientes y las aprobadas en Facturación a emitir: importes leídos mal, líneas que falten y líneas que sobren (se marcan, no se borran). Las aprobadas siguen aprobadas. Las prácticas ya emitidas en un template o eliminadas no se modifican, y cada cambio queda como versión."))) break;
      const r = await intentar(() => api("/api/control/revisar", { method: "POST", body: { periodo: S.periodo } }));
      if (r) {
        S.revision = r; S.ultimaRevision = null;
        if (r.estado === "ejecutando") seguirRevision(); else { S.ultimaRevision = r; toast("No hay reportes cargados en el período"); }
        render();
      }
      break;
    }
    case "cerrar-revision": S.ultimaRevision = null; render(); break;
    case "restaurar-eliminada": {
      const r = await intentar(() => api("/api/practicas/bulk", { method: "POST", body: { ids: [Number(id)], accion: "restaurar" } }));
      if (r) { toast("Práctica restaurada: está en Administración de prácticas como pendiente"); await verControl(b.dataset.archivo); render(); actualizarContadores(); }
      break;
    }
    case "ajuste-unitario": {
      b.disabled = true; b.textContent = "Ajustando…";
      const r = await intentar(() => api(`/api/archivos/${id}/ajustar-unitario`, { method: "POST" }));
      if (r) {
        toast(`${r.cambiadas} línea(s) ajustadas. Control: ${(CONTROL[r.estado] || [, r.estado])[1]}` +
          (r.protegidas_emitidas ? `. ${r.protegidas_emitidas} ya emitidas no se tocaron` : ""), r.estado === "DIFERENCIA");
        await verControl(id); render();
      } else { b.disabled = false; b.textContent = "Ajustar al importe unitario"; }
      break;
    }
    case "ajuste-unitario-masivo": {
      if (!(await confirmar("¿Ajustar al importe unitario?", "Se releen los reportes con diferencias y cada práctica se lleva al valor unitario del resumen del PDF, solo cuando lo impreso es el comienzo de ese valor (corte de impresión). Las prácticas ya emitidas no se modifican. Cada cambio queda como nueva versión."))) break;
      b.disabled = true; b.textContent = "Ajustando…";
      const r = await intentar(() => api("/api/control/ajustar-unitario", { method: "POST", body: { periodo: S.periodo, tipo: S.tipoAdmin } }));
      if (r) toast(`${r.reportes} reporte(s): ${r.ahora_coinciden} ahora coinciden, ${r.siguen_con_diferencia} siguen con diferencia (${r.cambiadas} líneas ajustadas)`, !!r.siguen_con_diferencia);
      render(); actualizarContadores();
      break;
    }
    case "criterio-saldo-masivo": {
      if (!(await confirmar("¿Tomar los honorarios de Saldo?", "En los reportes de Prácticas Esp. cuyo control no coincide, el honorario de las filas H pasa a ser el Saldo. El Total Fact. queda como dato informativo y no se suma. Las prácticas ya emitidas no se modifican. Se puede revertir por reporte."))) break;
      const r = await intentar(() => api("/api/control/criterio-saldo", { method: "POST", body: { periodo: S.periodo } }));
      if (r) { toast(`${r.reportes} reporte(s): ${r.ahora_coinciden} ahora coinciden, ${r.siguen_con_diferencia} siguen con diferencia`, !!r.siguen_con_diferencia); render(); }
      break;
    }
    case "preview-no": cerrarModal(); toast("Sin cambios: revisá el listado y volvé a preparar."); break;
    case "preview-si": {
      b.disabled = true;
      const ids = S.preview.filas.map((f) => f._practica_id);
      const forzar = !!($("#forzar") && $("#forzar").checked);
      const body = { ids, forzar, motivo: forzar ? $("#motivo").value.trim() : null };
      const r = await intentar(() => api("/api/templates/aceptar", { method: "POST", body }));
      if (r) {
        cerrarModal(); reiniciarLista("emitir"); guardarEstado();
        toast(`Template v${r.version} emitido con ${r.filas} filas. Quedó en Repositorios.`);
        location.hash = "#/repositorios"; actualizarContadores();
      } else b.disabled = false;
      break;
    }

    /* Repositorios / historial */
    case "zip": descargar(b.dataset.url); break;
    case "deshacer":
      if (await confirmar(`¿DESHACER el template v${b.dataset.v}?`, "Sus prácticas vuelven a Facturación a emitir y el lote queda marcado como deshecho (se conserva en el historial).")) {
        const r = await intentar(() => api(`/api/lotes/${id}/deshacer`, { method: "POST" }));
        if (r) { toast(`${r.practicas_devueltas} prácticas volvieron a Facturación a emitir`); render(); actualizarContadores(); }
      }
      break;
    case "pag": S.q.historial = { ...(S.q.historial || {}), pagina: Number(b.dataset.p) }; guardarEstado(); render(); break;
    default: break;
  }
});

document.addEventListener("toggle", (e) => {
  const d = e.target;
  if (d.matches && d.matches("details[data-job]")) { S.jobAbierto[d.dataset.job] = d.open; guardarEstado(); }
}, true);
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches(".input-cuenta")) {
    e.preventDefault(); const g = e.target.parentElement.querySelector('[data-action="cuenta-guardar"]'); if (g) g.click(); return;
  } if (e.key === "Escape") { cerrarModal(); cerrarDrawer(); } });
$("#drawer").addEventListener("click", (e) => { if (e.target.id === "drawer") cerrarDrawer(); });

arrancar();
