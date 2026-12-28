"use strict";
/* Interfaz sin dependencias de build. Todo texto de datos pasa por esc(). */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pesos = n => "$ " + Number(n || 0).toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const miles = n => Number(n || 0).toLocaleString("es-AR");

const SECCIONES = [
  ["padron", "Padrón", "padron"],
  ["valores", "Valores", "valores"],
  ["bot", "Bot EVWEB", null],
  ["evweb", "Datos extraídos EVWEB", "evweb"],
  ["prefact", "Pre-facturación", "prefact"],
  ["fact", "Facturación", "facturacion"],
  ["templates", "Templates", "templates"],
  ["present", "Presentaciones", null],
];
const ICO = {izq: `<svg class="ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 3 5 8l5 5"/></svg>`, der: `<svg class="ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg>`, ok: `<svg class="ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m3 8.5 3.2 3.2L13 5"/></svg>`, volver: `<svg class="ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 3 2.5 8 7 13M3 8h10.5"/></svg>`};
const NOMBRES = { AVALIAN: "AVALIAN", SANCOR: "SANCOR", GALENO: "GALENO", SWISS: "SWISS MEDICAL" };

const S = {
  os: null, sec: "padron",
  me: null, sel: new Set(), filas: [], pagina: 0, limite: 500, filtros: {}, pollBot: null,
};

function periodoPorDefecto() {
  const d = new Date();
  return String(d.getMonth() + 1).padStart(2, "0") + d.getFullYear();
}

async function api(url, opt = {}) {
  opt.headers = Object.assign({ "X-Requested-With": "app" }, opt.headers || {});
  if (opt.json !== undefined) {
    opt.body = JSON.stringify(opt.json);
    opt.headers["Content-Type"] = "application/json";
    opt.method = opt.method || "POST";
  }
  const r = await fetch(url, opt);
  if (r.status === 401 && !url.endsWith("/login")) { mostrarLogin(); throw new Error("Sesión vencida"); }
  if (!r.ok) {
    let m = "Error " + r.status;
    let datos = null;
    try { datos = await r.json(); m = typeof datos.detail === "string" ? datos.detail : JSON.stringify(datos.detail); } catch (e) { /* sin cuerpo */ }
    const err = new Error(m);
    err.estado = r.status;
    err.datos = datos;
    throw err;
  }
  return opt.crudo ? r : r.json();
}

function toast(msg, mal) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (mal ? " mal" : "");
  t.setAttribute("role", mal ? "alert" : "status");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => t.classList.add("oculto"), mal ? 7000 : 3500);
}
const fallo = e => toast(e.message || String(e), true);

let focoPrevio = null;
function modal(html) {
  focoPrevio = document.activeElement;
  $("#modalCaja").innerHTML = html;
  $("#modal").classList.remove("oculto");
  $$("[data-cerrar]", $("#modalCaja")).forEach(b => b.onclick = cerrarModal);
  const primero = $("#modalCaja input:not([type=checkbox]), #modalCaja select, #modalCaja .pie .btn.primario, #modalCaja .pie .btn");
  if (primero) primero.focus();
}
function cerrarModal() {
  if ($("#modal").classList.contains("oculto")) return;
  $("#modal").classList.add("oculto");
  if (focoPrevio && document.contains(focoPrevio)) focoPrevio.focus();
}
$("#modal").addEventListener("mousedown", e => { if (e.target.id === "modal") cerrarModal(); });
document.addEventListener("keydown", e => {
  // No se cierra con Escape el cambio obligatorio de contraseña (no tiene botón de cancelar)
  if (e.key === "Escape" && !$("#modal").classList.contains("oculto") && $("#modalCaja [data-cerrar], #modalCaja #cNo")) {
    const no = $("#cNo"); no ? no.click() : cerrarModal();
  }
});

function confirmar(texto, etiqueta = "Confirmar", clase = "primario") {
  return new Promise(res => {
    modal(`<h3>${esc(texto)}</h3><div class="pie"><button class="btn" id="cNo">Cancelar</button>
      <button class="btn ${clase}" id="cSi">${esc(etiqueta)}</button></div>`);
    $("#cNo").onclick = () => { cerrarModal(); res(false); };
    $("#cSi").onclick = () => { cerrarModal(); res(true); };
  });
}

function descargarBlob(blob, nombre) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = nombre;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
}
const norm = t => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const qs = o => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null)).toString();

/* ───────────── sesión y navegación ───────────── */

function pantalla(id) {
  ["login", "inicio", "app"].forEach(p => $("#" + p).classList.toggle("oculto", p !== id));
}
function mostrarLogin() { clearInterval(S.pollBot); cerrarModal(); S.me = null; S.os = null; pantalla("login"); }

$("#fLogin").onsubmit = async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  $("#loginError").textContent = "";
  try {
    await api("/api/login", { json: { usuario: f.get("usuario"), clave: f.get("clave") } });
    e.target.reset();
    iniciar();
  } catch (err) { $("#loginError").textContent = err.message; }
};
const salir = async () => { try { await api("/api/logout", { method: "POST" }); } catch (e) { /* ya sin sesión */ } mostrarLogin(); };
$("#salir").onclick = $("#salir0").onclick = salir;
$("#volver").onclick = () => iniciar();
$("#miClave").onclick = () => cambiarClave(false);
$$("[data-global]").forEach(b => b.onclick = () => abrir(null, b.dataset.global));
$("#volverMenu").onclick = () => { S.inicioVista = "menu"; iniciar(); };
const ROLES = { admin: "Administrador", supervisor: "Operador administrador", operador: "Operador de facturación", atencion: "Operador de Atención al socio" };

function cambiarClave(obligatorio) {
  modal(`<h3>${obligatorio ? "Tenés que cambiar tu contraseña para continuar" : "Cambiar contraseña"}</h3>
    <form id="fc"><div class="rejilla">
      <label>Contraseña actual<input name="actual" type="password" autocomplete="current-password" required></label>
      <label>Nueva (mínimo 10, con letras y números)<input name="nueva" type="password" autocomplete="new-password" required minlength="10"></label>
      <label>Repetir nueva<input name="rep" type="password" autocomplete="new-password" required></label></div>
    <div class="pie">${obligatorio ? "" : `<button type="button" class="btn" data-cerrar>Cancelar</button>`}<button class="btn primario">Guardar</button></div></form>`);
  $("#fc").onsubmit = async e => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(e.target));
    if (d.nueva !== d.rep) return toast("Las contraseñas nuevas no coinciden", true);
    try { await api("/api/mi-clave", { json: { actual: d.actual, nueva: d.nueva } }); cerrarModal(); toast("Contraseña actualizada"); iniciar(); } catch (err) { fallo(err); }
  };
}

/* Pantalla de inicio: se elige la obra social y recién ahí aparece el menú estándar. */
async function iniciar() {
  clearInterval(S.pollBot);
  verVersion();
  try { S.me = await api("/api/me"); } catch (e) { return mostrarLogin(); }
  S.os = null; S.modo = null;
  pantalla("inicio");
  $("#quien").textContent = `${S.me.nombre || S.me.usuario} · ${ROLES[S.me.rol] || S.me.rol}`;
  // El operador de Atención al socio no entra a la facturación: no ve esa tarjeta
  const ve = m => S.me.modulos.includes(m), factura = ve("prefact");
  if (!factura) S.inicioVista = "menu";
  const enPre = S.inicioVista === "prefact";
  $("#iniMenu").classList.toggle("oculto", enPre);
  $("#iniPrefact").classList.toggle("oculto", !enPre);
  $("#adminZona").classList.toggle("oculto", S.me.rol !== "admin" || enPre);
  const tot = Object.values(S.me.resumen).reduce((a, r) => ({ p: a.p + r.prefact, f: a.f + r.facturacion }), { p: 0, f: 0 });
  $("#tarjetasMenu").innerHTML = (factura ? `<button data-menu="prefact"><strong>Pre-facturación</strong><small>Facturación a las obras sociales y Portal de presentación</small>
      <span class="datos"><span><b>${miles(tot.p)}</b>en pre-facturación</span><span><b>${miles(tot.f)}</b>en facturación</span></span></button>` : "")
    + (ve("atencion") ? `<button data-menu="atencion"><strong>Atención al socio</strong><small>Consultas, reclamos, avisos y devoluciones${S.me.atencion_gestiona ? "" : " · solo consulta"}</small>
      <span class="datos" id="menuAS"><span><b>—</b>tickets abiertos</span><span><b>—</b>vencidos</span></span></button>` : "") + `
    ${ve("factprof") ? `<button data-menu="factprof"><strong>Facturación a profesionales</strong><small>Facturas individuales que exigen MEDIFE, SWISS MEDICAL, OSDE y SEROS</small>
      <span class="datos" id="menuFP"><span><b>—</b>por conseguir</span><span><b>—</b>para presentar</span></span></button>` : ""}
    ${ve("tareas") ? `<button data-menu="tareas"><strong>Seguimiento de tareas</strong><small>Tareas del equipo, vencimientos y ranking</small>
      <span class="datos" id="menuTA"><span><b>—</b>tareas mías</span><span><b>—</b>vencidas</span></span></button>` : ""}
    <button data-menu="ayuda"><strong>Ayuda</strong><small>Tutoriales en video y preguntas frecuentes de cada sección</small>
      <span class="datos" id="menuAY"><span>Cómo se usa cada pantalla</span></span></button>`;
  $$("#tarjetasMenu button").forEach(b => b.onclick = () => {
    if (b.dataset.menu === "prefact") { S.inicioVista = "prefact"; iniciar(); }
    else if (b.dataset.menu === "atencion") abrir(null, "as_panel");
    else if (b.dataset.menu === "factprof") { FP.factura = null; abrir(null, "fp_panel"); }
    else if (b.dataset.menu === "ayuda") abrir(null, "ay_inicio");
    else abrir(null, "ta_panel");
  });
  api("/api/ayuda/todo").then(d => { AY.d = d; const m = $("#menuAY"); if (m) m.innerHTML = `<span><b>${miles(d.videos.length)}</b>videos</span><span><b>${miles(d.faqs.length)}</b>preguntas</span>${d.admin ? `<span><b>${miles(d.pendientes)}</b>consultas por responder</span>` : ""}`; }).catch(() => {});
  if (ve("atencion")) api("/api/atencion/panel").then(p => { const m = $("#menuAS"); if (m) m.innerHTML = `<span><b>${miles(p.abiertos)}</b>tickets abiertos</span><span><b>${miles(p.vencidos)}</b>vencidos</span><span><b>${miles(p.novedades.length)}</b>novedades</span>`; }).catch(() => {});
  if (ve("tareas")) api("/api/tareas/yo").then(y => { TA.yo = y; const m = $("#menuTA"); if (m) m.innerHTML = `<span><b>${miles(y.pendientes)}</b>tareas mías</span><span><b>${miles(y.vencidas)}</b>vencidas</span>${y.es_jefe ? `<span><b>${miles(y.solicitudes)}</b>solicitudes</span>` : `<span><b>${miles(y.nuevas)}</b>nuevas</span>`}`; }).catch(() => {});
  if (ve("factprof")) api("/api/factprof/resumen").then(p => { const m = $("#menuFP"); if (m) m.innerHTML = `<span><b>${miles(p.pendientes)}</b>por conseguir</span><span><b>${miles(p.confeccionadas)}</b>para presentar</span><span><b>${miles(p.vencidas)}</b>sin respuesta</span>`; }).catch(() => {});
  $("#tarjetasOS").innerHTML = Object.keys(NOMBRES).filter(k => S.me.obras[k]).map(k => {
    const r = S.me.resumen[k];
    return `<button data-os="${k}"><strong>${NOMBRES[k]}</strong><small>${esc(S.me.obras[k].nombre)}</small>
      <span class="datos"><span><b>${miles(r.prefact)}</b>en pre-facturación</span><span><b>${miles(r.facturacion)}</b>en facturación</span><span><b>${miles(r.templates)}</b>templates</span></span></button>`;
  }).join("") + `<button data-seros="1"><strong>S.E.R.O.S.</strong><small>Reportes de Conexia: Ambulatorio y Prácticas</small>
      <span class="datos" id="menuSEROS"><span>Descarga, control de totales y template EVWEB</span></span></button>` + (factura ? `<button data-portal="1"><strong>Portal de presentación</strong><small>Contactos, portales y modalidad de presentación de cada financiador</small>
      <span class="datos"><span>Presentación a las obras sociales</span></span></button>` : "");
  $$("#tarjetasOS button").forEach(b => b.onclick = () => b.dataset.seros ? (location.href = "/seros/") : b.dataset.portal ? abrir(null, "financiadores") : abrir(b.dataset.os, "padron"));
  if (factura) fetch("/seros/api/practicas/contadores", { credentials: "same-origin" }).then(r => r.ok ? r.json() : null).then(c => { const m = $("#menuSEROS"); if (!c || !m) return;
    const n = e => Object.values(c.practicas).reduce((s, t) => s + (t[e] || 0), 0);
    m.innerHTML = `<span><b>${miles(n("PENDIENTE"))}</b>por revisar</span><span><b>${miles(n("APROBADA"))}</b>a emitir</span><span><b>${miles(n("EMITIDA"))}</b>emitidas</span>`; }).catch(() => {});
  if (S.me.debe_cambiar) cambiarClave(true);
}

const GLOBALES = { financiadores: "Portal de presentación", auditoria: "Auditoría", backups: "Copias de seguridad", archivo: "Archivo", usuarios: "Usuarios" };
// Las secciones de administración son solo para administradores; el Portal de Financiadores es para todos
// El Portal de presentación se abre solo desde Pre-facturación; las de administración, juntas
const globalesVisibles = () => S.sec === "financiadores" ? [["financiadores", GLOBALES.financiadores]]
  : Object.entries(GLOBALES).filter(([id]) => id !== "financiadores" && S.me && S.me.rol === "admin");
const esAtencion = sec => String(sec).startsWith("as_");
const esFP = sec => String(sec).startsWith("fp_");
const esTA = sec => String(sec).startsWith("ta_");
const esAY = sec => String(sec).startsWith("ay_");

function abrir(os, sec) {
  S.os = os;
  S.modo = esAtencion(sec) ? "atencion" : esFP(sec) ? "factprof" : esTA(sec) ? "tareas" : esAY(sec) ? "ayuda" : null;
  S.sec = sec;
  S.inicioVista = os || sec === "financiadores" ? "prefact" : "menu";
  pantalla("app");
  $("#quien2").textContent = S.me.usuario;
  $("#osLateral").textContent = os ? NOMBRES[os] : S.modo === "factprof" ? "Facturación a profesionales" : S.modo === "tareas" ? "Seguimiento de tareas" : S.modo === "ayuda" ? "Ayuda" : S.modo ? "Atención al socio" : (sec === "financiadores" ? "Portal de presentación" : "Administración");
  $("#osActual").classList.toggle("oculto", !os);
  ir(sec);
}

async function contadores() {
  if (S.modo === "atencion") {
    $("#nav").innerHTML = asVisibles().map(([id, n]) => `<button data-sec="${id}" class="${id === S.sec ? "activo" : ""}">${n}</button>`).join("");
  } else if (S.modo === "factprof") {
    $("#nav").innerHTML = FP_SECCIONES.map(([id, n]) => `<button data-sec="${id}" class="${id === S.sec ? "activo" : ""}">${n}</button>`).join("");
  } else if (S.modo === "ayuda") {
    $("#nav").innerHTML = ayVisibles().map(([id, n]) => `<button data-sec="${id}" class="${id === S.sec ? "activo" : ""}">${n}${id === "ay_admin" && AY.d && AY.d.pendientes ? `<b>${AY.d.pendientes}</b>` : ""}</button>`).join("");
  } else if (S.modo === "tareas") {
    $("#nav").innerHTML = taVisibles().map(([id, n]) => `<button data-sec="${id}" class="${id === S.sec ? "activo" : ""}">${n}${id === "ta_gestion" && TA.yo && TA.yo.solicitudes ? `<b>${TA.yo.solicitudes}</b>` : id === "ta_mias" && TA.yo && TA.yo.nuevas ? `<b>${TA.yo.nuevas}</b>` : ""}</button>`).join("");
  } else if (!S.os) {
    $("#nav").innerHTML = globalesVisibles().map(([id, n]) => `<button data-sec="${id}" class="${id === S.sec ? "activo" : ""}">${n}</button>`).join("");
  } else {
    let r = {};
    try { r = await api("/api/resumen?os=" + S.os); } catch (e) { return; }
    $("#nav").innerHTML = SECCIONES.map(([id, nombre, clave]) =>
      `<button data-sec="${id}" class="${id === S.sec ? "activo" : ""}">${nombre}${clave && r[clave] ? `<b>${miles(r[clave])}</b>` : ""}</button>`).join("");
  }
  $$("#nav button").forEach(b => b.onclick = () => ir(b.dataset.sec));
}

function ir(sec) {
  if (S.modo === "atencion") { if (!asVisibles().some(([id]) => id === sec)) sec = "as_panel"; }
  else if (S.modo === "factprof") { if (!FP_SECCIONES.some(([id]) => id === sec)) sec = "fp_panel"; }
  else if (S.modo === "ayuda") { if (!ayVisibles().some(([id]) => id === sec)) sec = "ay_inicio"; }
  else if (S.modo === "tareas") { if (!taVisibles().some(([id]) => id === sec)) sec = "ta_panel"; }
  else if (S.os ? !SECCIONES.some(s => s[0] === sec) : !(sec in GLOBALES && (sec === "financiadores" || S.me.rol === "admin"))) sec = S.os ? "padron" : "financiadores";
  S.sec = sec;
  S.sel = new Set(); S.pagina = 0; S.filtros = {};
  clearInterval(S.pollBot);
  if (S.os) $("#osActual").textContent = S.me.obras[S.os].nombre;
  $("#titulo").textContent = S.modo === "ayuda" ? AY_SECCIONES.find(s => s[0] === sec)[1] : S.modo === "tareas" ? TA_SECCIONES.find(s => s[0] === sec)[1] : S.modo === "factprof" ? FP_SECCIONES.find(s => s[0] === sec)[1] : S.modo === "atencion" ? AS_SECCIONES.find(s => s[0] === sec)[1] : S.os ? SECCIONES.find(s => s[0] === sec)[1] : GLOBALES[sec];
  $("#subtitulo").textContent = "";
  $("#vista").innerHTML = `<div class="cargando" role="status"><span class="girando" aria-hidden="true"></span>Cargando</div>`;
  contadores();
  VISTAS[sec]().catch(fallo);
}

/* ───────────── tabla genérica ───────────── */

/* Orden de columnas elegido por el usuario: se arrastra el encabezado y queda guardado en el navegador */
function ordenGuardado(clave) {
  try { return JSON.parse(localStorage.getItem("cols:" + clave) || "[]"); } catch (e) { return []; }
}
function ordenarCols(cols, clave) {
  const orden = ordenGuardado(clave);
  if (!orden.length) return cols;
  const pos = k => { const i = orden.indexOf(k); return i < 0 ? 1e6 + cols.findIndex(c => c.k === k) : i; };
  return [...cols].sort((a, b) => pos(a.k) - pos(b.k));
}
function enlazarColumnas(clave, cols, recargar) {
  const ths = $$("th[data-k]");
  let origen = null;
  ths.forEach(th => {
    th.ondragstart = e => { origen = th.dataset.k; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", origen); th.classList.add("moviendo"); };
    th.ondragend = () => { th.classList.remove("moviendo"); ths.forEach(x => x.classList.remove("destino")); };
    th.ondragover = e => { if (origen && origen !== th.dataset.k) { e.preventDefault(); th.classList.add("destino"); } };
    th.ondragleave = () => th.classList.remove("destino");
    th.ondrop = e => {
      e.preventDefault();
      const destino = th.dataset.k;
      if (!origen || origen === destino) return;
      const orden = cols.map(c => c.k).filter(k => k !== origen);
      orden.splice(orden.indexOf(destino), 0, origen);      // la columna arrastrada queda delante de la de destino
      try { localStorage.setItem("cols:" + clave, JSON.stringify(orden)); } catch (err) { /* sin almacenamiento: no se guarda */ }
      recargar();
    };
  });
  const b = $("#colsReset");
  if (b) b.onclick = () => { try { localStorage.removeItem("cols:" + clave); } catch (err) { /* nada */ } recargar(); };
}

function tabla(cols, filas, opt = {}) {
  if (!filas.length) return `<div class="tabla"><div class="vacio">${esc(opt.vacio || "Sin datos.")}</div></div>`;
  const th = cols.map(c => `<th class="${c.num ? "num" : ""}${opt.mover ? " movible" : ""}" ${opt.mover ? `draggable="true" data-k="${esc(c.k)}" title="Arrastrá para mover la columna"` : ""}>${esc(c.t)}</th>`).join("");
  const tr = filas.map((f, i) => {
    const tds = cols.map(c => {
      const v = c.f ? c.f(f) : esc(f[c.k]);
      return `<td class="${c.num ? "num" : ""}" title="${c.f ? "" : esc(f[c.k])}">${v}</td>`;
    }).join("");
    const sel = opt.sel ? `<td><input type="checkbox" data-id="${f.id}" ${S.sel.has(f.id) ? "checked" : ""}></td>` : "";
    const acc = opt.acciones ? `<td class="acc">${opt.acciones(f, i)}</td>` : "";
    return `<tr data-id="${f.id ?? i}" class="${opt.sel && S.sel.has(f.id) ? "sel" : ""}">${sel}${tds}${acc}</tr>`;
  }).join("");
  return `<div class="tabla"><table><thead><tr>${opt.sel ? `<th><input type="checkbox" id="selTodo"></th>` : ""}${th}${opt.acciones ? "<th></th>" : ""}</tr></thead><tbody>${tr}</tbody></table></div>`;
}

function enlazarSeleccion(alCambiar, opt = {}) {
  const todo = $("#selTodo");
  const cajas = $$("tbody input[type=checkbox][data-id]");
  const refrescar = () => {
    cajas.forEach(c => c.closest("tr").classList.toggle("sel", c.checked));
    if (todo) todo.checked = cajas.length > 0 && cajas.every(c => c.checked);
    alCambiar();
  };
  cajas.forEach(c => c.onchange = () => { const id = +c.dataset.id; c.checked ? S.sel.add(id) : S.sel.delete(id); refrescar(); });
  // La casilla de la cabecera selecciona TODAS las filas que cumplen el filtro (también las de otras páginas)
  // cuando la vista sabe traer sus ids; si no, solo las de la página.
  if (todo) todo.onchange = async () => {
    const marcar = todo.checked;
    if (opt.traerIds && opt.total > cajas.length) {
      todo.disabled = true;
      try {
        if (marcar) { const ids = await opt.traerIds(); S.sel.clear(); ids.forEach(i => S.sel.add(i)); toast(`${miles(ids.length)} línea(s) seleccionada(s): todas las que cumplen el filtro`); }
        else S.sel.clear();
      } catch (err) { fallo(err); }
      todo.disabled = false;
      cajas.forEach(c => { c.checked = S.sel.has(+c.dataset.id); });
    } else cajas.forEach(c => { c.checked = marcar; const id = +c.dataset.id; marcar ? S.sel.add(id) : S.sel.delete(id); });
    refrescar();
  };
  refrescar();
  return () => { cajas.forEach(c => { c.checked = S.sel.has(+c.dataset.id); }); refrescar(); };
}

const MAX_TODAS = 2000;
function paginador(total) {
  if (S.limite === 0 && total > MAX_TODAS) S.limite = 500;
  const lim = S.limite;
  const pags = lim > 0 ? Math.max(1, Math.ceil(total / lim)) : 1;
  if (S.pagina >= pags) S.pagina = pags - 1;
  const desde = lim > 0 ? S.pagina * lim + 1 : 1;
  const hasta = lim > 0 ? Math.min(total, (S.pagina + 1) * lim) : total;
  // «todas» solo se ofrece con pocas filas: dibujar miles de filas juntas cuelga el navegador
  return `<label>Ver<select id="pLim">${[200, 500, 1500].map(n => `<option value="${n}" ${lim === n ? "selected" : ""}>de a ${n} filas</option>`).join("")}
    ${total <= MAX_TODAS ? `<option value="0" ${lim === 0 ? "selected" : ""}>todas</option>` : ""}</select></label>
    ${lim > 0 && pags > 1 ? `<button class="btn" id="pAnt" ${S.pagina === 0 ? "disabled" : ""} aria-label="Página anterior">${ICO.izq}</button>
    <span class="suave">${miles(desde)}–${miles(hasta)} de ${miles(total)}</span>
    <button class="btn" id="pSig" ${S.pagina >= pags - 1 ? "disabled" : ""} aria-label="Página siguiente">${ICO.der}</button>` : `<span class="suave">${miles(total)} filas</span>`}`;
}
function enlazarPaginador(recargar) {
  $("#pLim").onchange = e => { S.limite = +e.target.value; S.pagina = 0; recargar(); };
  if ($("#pAnt")) $("#pAnt").onclick = () => { S.pagina--; recargar(); };
  if ($("#pSig")) $("#pSig").onclick = () => { S.pagina++; recargar(); };
}
function filtrosBusqueda(F, profesionales) {
  return `<label>Cuenta - profesional<input id="fProf" list="lProf" value="${esc(F.prof || "")}" placeholder="Elegí o escribí" autocomplete="off">
      <datalist id="lProf">${profesionales.map(p => `<option value="${esc(p)}">`).join("")}</datalist></label>
    <label>N° de transacción<input id="fNro" value="${esc(F.nro || "")}" inputmode="numeric" placeholder="Ej: 137713973" size="14"></label>
    <label>Texto libre<input id="q" value="${esc(F.q || "")}" placeholder="Afiliado, código, prestación…"></label>
    ${F.prof || F.nro || F.q || F.fdesde || F.fhasta ? `<button class="btn" id="fLimpiar">Limpiar filtros</button>` : ""}`;
}
function enlazarBusqueda(F, recargar) {
  const tras = id => () => recargar().then(() => { const i = $("#" + id); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } });
  $("#fProf").onchange = e => { F.prof = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  $("#fProf").oninput = e => { if (!e.target.value && F.prof) { F.prof = ""; S.pagina = 0; recargar(); } };
  $("#fNro").oninput = conDemora(e => { F.nro = e.target.value; S.pagina = 0; tras("fNro")(); });
  $("#q").oninput = conDemora(e => { F.q = e.target.value; S.pagina = 0; tras("q")(); });
  if ($("#fLimpiar")) $("#fLimpiar").onclick = () => { ["prof", "nro", "q", "fdesde", "fhasta"].forEach(k => delete F[k]); S.pagina = 0; recargar(); };
}
const conDemora = (fn, ms = 350) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

async function subir(url, campos, archivo) {
  const fd = new FormData();
  Object.entries(campos).forEach(([k, v]) => fd.append(k, v));
  fd.append("archivo", archivo);
  return api(url, { method: "POST", body: fd });
}

const VISTAS = {};

/* ───────────── Padrón ───────────── */

VISTAS.padron = async () => {
  $("#subtitulo").textContent = "Base de profesionales de la obra social. Se usa para completar cuenta, matrícula, CUIT, especialidad y categoría.";
  const q = S.filtros.q || "";
  const { filas } = await api("/api/padron?" + qs({ os: S.os, q }));
  S.filas = filas;
  const cols = [{ k: "cuenta", t: "Cuenta" }, { k: "nombre", t: "Profesional" }, { k: "cuit", t: "CUIT" },
    { k: "especialidad", t: "Especialidad" }, { k: "categoria", t: "Categoría" }, { k: "resp_fiscal", t: "Resp. fiscal" },
    { k: "matricula", t: "Matrícula (MP)" }, { k: "efector", t: "Efector" },
    { k: "codigo_iva", t: "Código de IVA", f: f => `<span class="et ${f.codigo_iva ? "ok" : ""}">${f.codigo_iva ? "1" : "0"}</span>` }];
  $("#vista").innerHTML = `
    <div class="barra">
      <label>Buscar<input id="q" value="${esc(q)}" placeholder="Nombre, cuenta, CUIT, matrícula…"></label>
      <span class="suave">${miles(filas.length)} profesionales</span><span class="sep"></span>
      <button class="btn" id="nuevo">+ Agregar</button>
      <button class="btn primario" id="pArca" title="Consulta en ARCA la condición fiscal de cada profesional">Actualizar condición desde ARCA</button>
      <label class="btn">Importar base (.xlsx)<input type="file" id="arch" accept=".xlsx,.xls,.csv" class="oculto"></label>
      <a class="btn" href="/api/padron/exportar?os=${S.os}">Exportar Excel</a>
    </div>
    ${S.os === "GALENO" && filas.length && !filas.some(f => f.matricula) ? `<div class="aviso info">La base de GALENO no trae matrícula provincial (MP). Para la planilla de Galeno se toma la MP del mismo CUIT en los padrones de SANCOR / AVALIAN; también podés cargarla acá.</div>` : ""}
    ${tabla(cols, filas, { vacio: "Padrón vacío. Importá la base de profesionales de esta obra social.",
      acciones: f => `<button class="btn mini ico-solo" data-ed="${f.id}" title="Editar" aria-label="Editar">${ICO_LAPIZ}</button>` })}`;
  $("#q").oninput = conDemora(e => { S.filtros.q = e.target.value; VISTAS.padron().then(() => { const i = $("#q"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }); });
  $("#arch").onchange = async e => {
    const a = e.target.files[0]; if (!a) return;
    if (filas.length && !await confirmar(`Se reemplaza el padrón de ${S.os} (${filas.length} profesionales) por el archivo. ¿Continuar?`, "Reemplazar")) return;
    try { const r = await subir("/api/padron/importar", { os: S.os }, a); toast(`${r.importados} profesionales importados`); ir("padron"); } catch (err) { fallo(err); }
  };
  // Actualización de la responsabilidad fiscal con ARCA (a través de Arcanum): corre en segundo plano
  const informeArca = j => {
    const lista = (t, xs, f) => xs.length ? `<p class="suave">${t}</p><pre class="log">${esc(xs.map(f).join("\n"))}</pre>` : "";
    modal(`<h3>${j.estado === "error" ? "La actualización desde ARCA se interrumpió" : "Padrón actualizado con ARCA"}</h3>
      ${j.error ? `<div class="aviso mal sinMargen" role="alert">${esc(j.error)}</div>` : ""}
      <dl class="detalleFila">
        <div><dt>CUIT consultados</dt><dd>${miles(j.hechos)} de ${miles(j.total)}</dd></div>
        <div><dt>Con cambio de condición</dt><dd>${miles(j.n_cambios)}</dd></div>
        <div><dt>Sin dato en ARCA</dt><dd>${miles(j.n_sin_datos)}</dd></div>
        <div><dt>No se pudieron consultar</dt><dd>${miles(j.n_errores)}</dd></div>
        ${j.sin_cuit ? `<div><dt>Sin CUIT en el padrón</dt><dd>${miles(j.sin_cuit)}</dd></div>` : ""}
      </dl>
      ${lista("Cambios aplicados (responsabilidad fiscal y código de IVA):", j.cambios, c => `${c.profesional} (${c.cuit}): ${c.antes || "—"} → ${c.despues} · código de IVA ${c.codigo_iva}`)}
      ${lista("Sin dato en ARCA (se dejó lo que estaba cargado):", j.sin_datos, c => `${c.profesional} (${c.cuit}): ${c.motivo}`)}
      ${lista("No se pudieron consultar:", j.errores, c => `${c.profesional} (${c.cuit}): ${c.motivo}`)}
      <div class="pie"><button class="btn primario" data-cerrar>Cerrar</button></div>`);
  };
  const seguirArca = async () => {
    const b = $("#pArca"); if (!b) return;
    try {
      const { job } = await api("/api/padron/arca?os=" + S.os);
      if (!job) return;
      if (job.estado === "corriendo") {
        b.disabled = true; b.textContent = `Consultando ARCA… ${miles(job.hechos)} de ${miles(job.total)}`;
        setTimeout(seguirArca, 2000);
      } else if (b.disabled) { await VISTAS.padron(); informeArca(job); }
    } catch (err) { fallo(err); }
  };
  $("#pArca").onclick = async () => {
    if (!await confirmar(`Se va a consultar en ARCA la condición fiscal de los ${miles(filas.length)} profesionales de ${NOMBRES[S.os]} y actualizar la responsabilidad fiscal y el código de IVA de los que hayan cambiado. Antes se hace una copia de seguridad. ¿Actualizar?`, "Actualizar")) return;
    try { await api("/api/padron/arca", { json: { os: S.os } }); $("#pArca").disabled = true; seguirArca(); } catch (err) { fallo(err); }
  };
  seguirArca();
  const form = f => {
    const campos = [["cuenta", "Cuenta"], ["nombre", "Profesional"], ["cuit", "CUIT"], ["especialidad", "Especialidad"],
      ["categoria", "Categoría"], ["resp_fiscal", "Responsabilidad fiscal"], ["matricula", "Matrícula (MP)"], ["efector", "Efector"]];
    modal(`<h3>${f ? "Editar profesional" : "Agregar profesional"}</h3><form id="fp"><div class="rejilla">
      ${campos.map(([k, t]) => `<label>${t}<input name="${k}" value="${esc(f ? (f[k] || "") : "")}"></label>`).join("")}</div>
      <p class="suave">El código de IVA se calcula solo: 1 si la responsabilidad fiscal es «Responsable Inscripto», 0 en los demás casos.</p>
      <div class="pie">${f ? `<button type="button" class="btn peligro" id="pBorrar">Eliminar</button>` : ""}
      <button type="button" class="btn" id="pArcaUno">Consultar ARCA</button><span class="sep"></span>
      <button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Guardar</button></div></form>`);
    // Trae de ARCA la condición fiscal del CUIT cargado y la deja en el formulario (se guarda con «Guardar»)
    $("#pArcaUno").onclick = async () => {
      const fp = $("#fp"), cuit = fp.elements.cuit.value.replace(/\D/g, "");
      if (cuit.length !== 11) return toast("Cargá un CUIT de 11 dígitos", true);
      const b = $("#pArcaUno"); b.disabled = true; b.textContent = "Consultando…";
      try {
        const r = await api("/api/padron/arca/" + cuit);
        if (r.resp_fiscal) { fp.elements.resp_fiscal.value = r.resp_fiscal; toast(`ARCA: ${r.resp_fiscal} · código de IVA ${r.codigo_iva}`); }
        else toast("ARCA no informa la condición frente al IVA" + (r.observacion ? ": " + r.observacion : ""), true);
        if (r.razon_social && !fp.elements.nombre.value) fp.elements.nombre.value = r.razon_social;
      } catch (err) { fallo(err); }
      b.disabled = false; b.textContent = "Consultar ARCA";
    };
    $("#fp").onsubmit = async e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target)); d.os = S.os;
      try { await api(f ? "/api/padron/" + f.id : "/api/padron", { method: f ? "PUT" : "POST", json: d }); cerrarModal(); toast("Guardado"); ir("padron"); } catch (err) { fallo(err); }
    };
    if (f) $("#pBorrar").onclick = async () => { try { await api("/api/padron/" + f.id, { method: "DELETE" }); cerrarModal(); ir("padron"); } catch (err) { fallo(err); } };
  };
  $("#nuevo").onclick = () => form(null);
  $$("[data-ed]").forEach(b => b.onclick = () => form(filas.find(f => f.id === +b.dataset.ed)));
};

/* ───────────── Valores ───────────── */

VISTAS.valores = async () => {
  $("#subtitulo").textContent = S.os === "SWISS" ? "Valores fijos (reporte del sistema) y valores por unidades (unidades × valor de la unidad), consolidados por período de vigencia. En «Unidades» se cargan los valores de cada unidad." : "Grilla normalizada: todas las solapas del Excel unificadas. En «Unidades» están los valores por unidad, que son los que se cambian cada período.";
  const meta = await api("/api/valores/meta?os=" + S.os);
  const F = S.filtros;
  const per = F.periodo && meta.periodos.includes(F.periodo) ? F.periodo : (meta.periodos[0] || "");
  let d = { total: 0, filas: [], unidades: [], por_unidad: 0, fijas: 0 };
  if (per) d = await api("/api/valores?" + qs({ os: S.os, periodo: per, especialidad: F.esp || "", q: F.q || "", tipo: F.tipo || "", unidad: F.unidad || "", limite: S.limite, desde: S.pagina * S.limite }));
  const num = n => Number(n).toLocaleString("es-AR", { maximumFractionDigits: 2 });
  const cols = [
    { k: "codigo", t: "Código", f: f => esc(f.codigo || f.codigo_prestador) + (f.codigo && f.codigo_prestador && f.codigo !== f.codigo_prestador ? ` <span class="suave">/ ${esc(f.codigo_prestador)}</span>` : "") },
    { k: "descripcion", t: "Descripción", f: f => esc(f.descripcion) + (f.grupo ? ` <span class="suave">· ${esc(f.grupo)}</span>` : "") },
    { k: "especialidad", t: "Especialidad" },
    { k: "categoria", t: "Cat.", f: f => f.categoria === "R" ? `<span class="et avi">Recert.</span>` : esc(f.categoria) },
    { k: "unidades", t: "Cant. unidades", num: true, f: f => f.tipo_valor === "unidad" ? num(f.unidades) : `<span class="suave">N/A</span>` },
    { k: "valor", t: "Valor", num: true, f: f => f.valor ? pesos(f.valor) : `<span class="et mal">sin unidad</span>` },
    { k: "tipo_valor", t: "Tipo de valor", f: f => f.tipo_valor === "unidad" ? `<span class="et ok">Por unidad</span>` : `<span class="et">Fijo</span>` },
    { k: "tipo_unidad", t: "Unidad", f: f => f.tipo_unidad ? `${esc(f.tipo_unidad)} <span class="suave">${pesos(f.valor_unidad)}</span>` : "" },
  ];
  const opc = (v, t, sel) => `<option value="${esc(v)}" ${String(v) === String(sel || "") ? "selected" : ""}>${esc(t)}</option>`;
  $("#vista").innerHTML = `
    <div class="tarjeta bloque"><h3>${S.os === "SWISS" ? "Actualizar valores de SWISS MEDICAL" : "Subir grilla de " + NOMBRES[S.os]}</h3>
      ${S.os === "SWISS" ? `<p class="suave sinMargen">Subí el <b>reporte de valores fijos</b> que sale del sistema, la tabla <b>unidades</b> (valor de cada unidad) o la tabla <b>Valor en unidades</b> (unidades por prestación); también se acepta el Excel con las tres juntas. La vigencia indicada se usa cuando el archivo no trae su propia columna de período. Los valores fijos y los valores por unidades (unidades × valor de la unidad) quedan consolidados en la solapa «Valores».</p>` : ""}
      <div class="fila">
        <label>${S.os === "SWISS" ? "Vigencia de los valores (MMAAAA)" : "Período de la grilla (MMAAAA)"}<input id="gPer" value="${esc(S.os === "SWISS" ? periodoPorDefecto() : (per || periodoPorDefecto()))}" maxlength="6" size="8"></label>
        <label>${S.os === "SWISS" ? "Archivo (valores fijos, unidades, Valor en unidades, o la base completa)" : "Archivo de la grilla (Excel con todas las solapas)"}<input type="file" id="gArch" accept=".xlsx,.xls"></label>
        <button class="btn primario" id="gSubir">${S.os === "SWISS" ? "Subir y actualizar" : "Subir y extraer"}</button>
        ${per ? `<span class="sep"></span><button class="btn" id="gCopiar">Nuevo período a partir de ${per}</button>` : ""}
      </div><div id="gRes"></div>
    </div>
    ${per ? `
    <div class="pestanas" role="tablist">
      <button role="tab" aria-selected="${F.tab !== "unid" && F.tab !== "otros"}" class="${F.tab !== "unid" && F.tab !== "otros" ? "activo" : ""}" data-tab="prest">Valores</button>
      <button role="tab" aria-selected="${F.tab === "unid"}" class="${F.tab === "unid" ? "activo" : ""}" data-tab="unid">Unidades <b>${miles(d.unidades.length)}</b></button>
      <button role="tab" aria-selected="${F.tab === "otros"}" class="${F.tab === "otros" ? "activo" : ""}" data-tab="otros">Otros</button>
    </div>
    <div id="gCuerpo">
    <div class="banda"><div class="kpis">
      <div class="kpi"><span>Prestaciones</span><b>${miles(d.total)}</b></div>
      <div class="kpi"><span>Por unidad</span><b>${miles(d.por_unidad)}</b></div>
      <div class="kpi"><span>Valor fijo</span><b>${miles(d.fijas)}</b></div>
      <div class="kpi"><span>Valores de unidad</span><b>${miles(d.unidades.length)}</b></div></div>
      <div class="acciones"><a class="btn" href="/api/valores/exportar?${qs({ os: S.os, periodo: per, especialidad: F.esp || "", q: F.q || "", tipo: F.tipo || "", unidad: F.unidad || "" })}">Exportar Excel</a>
      <button class="btn" id="gBorrar">Eliminar período</button></div></div>
    ${F.tab === "unid" ? `
    <div class="filtros">
      <label>Período<select id="fPer">${meta.periodos.map(p => opc(p, p, per)).join("")}</select></label>
      <label>Especialidad<select id="fEsp">${opc("", "Todas", F.esp)}${(meta.especialidades[per] || []).map(e => opc(e, e, F.esp)).join("")}</select></label>
      <span class="suave">Al cambiar un valor se recalculan todas las prestaciones que usan esa unidad (unidades × valor).</span>
      <span class="sep"></span><button class="btn primario" id="uRecalc">Actualizar valores por unidades</button>
    </div>
    ${tabla([
      { k: "especialidad", t: "Especialidad" }, { k: "tipo_unidad", t: "Tipo de unidad", f: x => `<b>${esc(x.tipo_unidad)}</b>` },
      { k: "periodo", t: "Período" },
      { k: "valor", t: "Valor", num: true, f: x => `<input class="valorU" value="${esc(String(x.valor).replace(".", ","))}" data-uid="${x.id}" data-orig="${x.valor}" inputmode="decimal" aria-label="Valor de ${esc(x.tipo_unidad)} · ${esc(x.especialidad)}">` },
      { k: "prestaciones", t: "Prestaciones", num: true, f: x => x.prestaciones ? `<button class="btn mini" data-ver="${x.id}">${miles(x.prestaciones)} · ver</button>` : `<span class="suave">${x.origen === "general" ? "referencia" : "sin uso"}</span>` },
      { k: "origen", t: "Origen", f: x => ({ declarada: "Declarada en la grilla", deducida: "Deducida de la grilla", general: "Listado general", modificada: "Modificada a mano" }[x.origen] || esc(x.origen)) },
    ], d.unidades, { vacio: "Esta selección no tiene valores por unidad.", acciones: x => `<button class="btn mini primario" data-guardar="${x.id}" disabled>Guardar</button>` })}` : `
    <div class="filtros">
      <label>Período<select id="fPer">${meta.periodos.map(p => opc(p, p, per)).join("")}</select></label>
      <label>Especialidad<select id="fEsp">${opc("", "Todas", F.esp)}${(meta.especialidades[per] || []).map(e => opc(e, e, F.esp)).join("")}</select></label>
      <label>Tipo de valor<select id="fTipo">${opc("", "Todos", F.tipo)}${opc("unidad", "Por unidad", F.tipo)}${opc("fijo", "Fijo", F.tipo)}</select></label>
      <label>Buscar<input id="q" value="${esc(F.q || "")}" placeholder="Código o descripción"></label>
      ${F.unidad ? `<button class="btn" id="uQuitar">Quitar filtro de unidad</button>` : ""}
      <button class="btn peligro" id="vElim" disabled>Eliminar seleccionadas</button>
      ${paginador(d.total)}
    </div>
    ${tabla(cols, d.filas, { sel: true, vacio: "Sin prestaciones para ese filtro.", acciones: f => f.tipo_valor === "fijo" ? `<button class="btn mini ico-solo" data-fijo="${f.id}" title="Cambiar valor" aria-label="Cambiar valor">${ICO_LAPIZ}</button>` : "" })}`}
    </div>
` : `<div class="tabla"><div class="vacio">Todavía no hay grillas cargadas para esta obra social. Subí el Excel de la grilla tal como lo entrega la obra social.</div></div>`}`;

  const recargar = () => VISTAS.valores().catch(fallo);
  $("#gSubir").onclick = async () => {
    const a = $("#gArch").files[0]; if (!a) return toast("Elegí el archivo de la grilla", true);
    const b = $("#gSubir"); b.disabled = true; b.setAttribute("aria-busy", "true"); b.textContent = "Procesando…";
    try {
      const r = await subir("/api/valores/importar", { os: S.os, periodo: $("#gPer").value }, a);
      S.filtros = { periodo: r.periodo, tab: "prest" }; S.pagina = 0;
      contadores(); await VISTAS.valores();
      $("#gRes").innerHTML = `<div class="aviso ok sinMargen" role="status">${ICO.ok}${miles(r.filas)} prestaciones unificadas de ${r.hojas.length} solapa(s): ${miles(r.por_unidad)} por unidad y ${miles(r.fijas)} de valor fijo · ${miles(r.unidades)} valores de unidad.</div>
        <div class="chips sinMargen">${r.hojas.map(h => `<span>${esc(h.hoja)}: ${miles(h.prestaciones)}</span>`).join("")}</div>`;
    } catch (err) { fallo(err); b.disabled = false; b.removeAttribute("aria-busy"); b.textContent = "Subir y extraer"; }
  };
  if (!per) return;
  $("#gCopiar").onclick = () => {
    modal(`<h3>Nuevo período a partir de ${per}</h3><p class="suave">Copia las prestaciones y los valores por unidad de ${per}. Después solo cambiás los valores de unidad del período nuevo.</p>
      <form id="fcp"><label>Período nuevo (MMAAAA)<input name="destino" maxlength="6" required pattern="(0[1-9]|1[0-2])[0-9]{4}"></label>
      <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Crear período</button></div></form>`);
    $("#fcp").onsubmit = async e => {
      e.preventDefault();
      const destino = new FormData(e.target).get("destino");
      try { const r = await api("/api/valores/copiar", { json: { os: S.os, origen: per, destino } }); cerrarModal(); toast(`Período ${destino} creado con ${miles(r.prestaciones)} prestaciones`); S.filtros = { periodo: destino }; contadores(); recargar(); } catch (err) { fallo(err); }
    };
  };
  $$("[data-tab]").forEach(b => b.onclick = () => { F.tab = b.dataset.tab; F.unidad = ""; S.pagina = 0; S.sel.clear(); recargar(); });
  // Solapa «Otros»: valores cargados a mano para prestaciones que la grilla no trae
  if (F.tab === "otros") {
    const { filas: otros } = await api("/api/otros?os=" + S.os);
    const monto = v => v ? pesos(v) : `<span class="et mal">completar</span>`;
    $("#gCuerpo").innerHTML = `
      <div class="barra">
        <span class="suave">Valores cargados a mano: mandan sobre la grilla. Sirven para prestaciones que la grilla no trae y para corregir un valor sin tocarla. El valor rige desde la vigencia indicada; para un valor nuevo agregá otra fila con la nueva vigencia. Si el valor depende de la especialidad del profesional, cargá una fila por especialidad. La categoría R usa «Valor R» si está cargado.</span>
        <span class="sep"></span>
        <button class="btn peligro" id="oElim" disabled>Eliminar seleccionadas</button>
        <button class="btn primario" id="oNuevo">+ Agregar</button>
        <label class="btn">Importar Excel<input type="file" id="oArch" accept=".xlsx,.xls,.csv" class="oculto"></label>
        <a class="btn" href="/api/otros/exportar?os=${S.os}">Exportar Excel</a>
      </div>
      ${tabla([
        { k: "codigo", t: "Código", f: x => `<b>${esc(x.codigo)}</b>` }, { k: "descripcion", t: "Descripción" },
        { k: "especialidad", t: "Especialidad", f: x => x.especialidad ? esc(x.especialidad) : `<span class="suave">todas</span>` },
        { k: "vigencia", t: "Vigencia desde" },
        { k: "valor", t: "Valor · todas las categorías", num: true, f: x => monto(x.valor) },
        { k: "valor_r", t: "Valor · categoría R", num: true, f: x => x.valor_r ? pesos(x.valor_r) : `<span class="suave">igual al general</span>` },
      ], otros, { sel: true, vacio: "Todavía no hay valores cargados a mano.", acciones: x => `<button class="btn mini ico-solo" data-otro="${x.id}" title="Editar" aria-label="Editar">${ICO_LAPIZ}</button>` })}`;
    const formOtro = x => {
      const v = n => n ? String(n).replace(".", ",") : "";
      modal(`<h3>${x ? "Editar valor" : "Agregar valor"}</h3><form id="fo"><div class="rejilla">
        <label>Código de prestación<input name="codigo" value="${esc(x ? x.codigo : "")}" required></label>
        <label>Vigencia desde (MMAAAA)<input name="vigencia" value="${esc(x ? x.vigencia : (per || periodoPorDefecto()))}" maxlength="6" required pattern="(0[1-9]|1[0-2])[0-9]{4}"></label>
        <label>Descripción<input name="descripcion" value="${esc(x ? x.descripcion || "" : "")}"></label>
        <label>Especialidad (vacío = todas; escribila como figura en el padrón)<input name="especialidad" value="${esc(x ? x.especialidad || "" : "")}" placeholder="Ej: CARDIOLOGIA"></label>
        <label>Valor · todas las categorías<input name="valor" value="${esc(x ? v(x.valor) : "")}" inputmode="decimal"></label>
        <label>Valor · categoría R (vacío = igual al general)<input name="valor_r" value="${esc(x ? v(x.valor_r) : "")}" inputmode="decimal"></label></div>
        <div class="pie">${x ? `<button type="button" class="btn peligro" id="oBorrar">Eliminar</button>` : ""}<span class="sep"></span>
        <button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Guardar</button></div></form>`);
      $("#fo").onsubmit = async e => {
        e.preventDefault();
        const d = Object.fromEntries(new FormData(e.target)); d.os = S.os;
        try { await api(x ? "/api/otros/" + x.id : "/api/otros", { method: x ? "PUT" : "POST", json: d }); cerrarModal(); toast("Guardado"); recargar(); } catch (err) { fallo(err); }
      };
      if (x) $("#oBorrar").onclick = async () => {
        if (!await confirmar(`¿Eliminar el valor del código ${x.codigo} (vigencia ${x.vigencia})?`, "Eliminar", "peligro")) return;
        try { await api("/api/otros/" + x.id, { method: "DELETE" }); cerrarModal(); recargar(); } catch (err) { fallo(err); }
      };
    };
    // Selección y borrado en bloque
    enlazarSeleccion(() => { $("#oElim").disabled = S.sel.size === 0; $("#oElim").textContent = S.sel.size ? `Eliminar ${miles(S.sel.size)} seleccionada(s)` : "Eliminar seleccionadas"; });
    $("#oElim").onclick = async () => {
      if (!await confirmar(`¿Eliminar ${miles(S.sel.size)} valor(es) de «Otros»? Queda registrado en la auditoría.`, "Eliminar", "peligro")) return;
      try { const r = await api("/api/otros/eliminar", { json: { os: S.os, ids: [...S.sel] } }); S.sel.clear(); toast(`${miles(r.eliminadas)} valor(es) eliminados`); recargar(); } catch (err) { fallo(err); }
    };
    $("#oNuevo").onclick = () => formOtro(null);
    $$("[data-otro]").forEach(b => b.onclick = () => formOtro(otros.find(x => x.id === +b.dataset.otro)));
    $("#oArch").onchange = async e => {
      const a = e.target.files[0]; if (!a) return;
      try { const r = await subir("/api/otros/importar", { os: S.os }, a); toast(`${miles(r.nuevos)} valor(es) agregados · ${miles(r.actualizados)} actualizados`); recargar(); } catch (err) { fallo(err); }
    };
    return;
  }
  if ($("#pLim")) enlazarPaginador(recargar);
  $("#fPer").onchange = e => { S.filtros = { periodo: e.target.value, tab: F.tab }; S.pagina = 0; recargar(); };
  $("#fEsp").onchange = e => { F.esp = e.target.value; F.unidad = ""; S.pagina = 0; recargar(); };
  if ($("#fTipo")) $("#fTipo").onchange = e => { F.tipo = e.target.value; S.pagina = 0; recargar(); };
  if ($("#q")) $("#q").oninput = conDemora(e => { F.q = e.target.value; S.pagina = 0; VISTAS.valores().then(() => { const i = $("#q"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }).catch(fallo); });
  if ($("#uQuitar")) $("#uQuitar").onclick = () => { F.unidad = ""; S.pagina = 0; recargar(); };
  // Recalcula todo el período: valor de cada prestación por unidad = unidades × valor de su unidad
  if ($("#uRecalc")) $("#uRecalc").onclick = async () => {
    const b = $("#uRecalc"); b.disabled = true; b.textContent = "Actualizando…";
    try { const r = await api("/api/valores/recalcular", { json: { os: S.os, periodo: per } }); toast(`${miles(r.recalculadas)} prestaciones recalculadas (unidades × valor de la unidad) para ${per}`); recargar(); }
    catch (err) { fallo(err); b.disabled = false; b.textContent = "Actualizar valores por unidades"; }
  };
  // Selección y borrado en bloque de prestaciones de la grilla
  if ($("#vElim")) {
    enlazarSeleccion(() => { $("#vElim").disabled = S.sel.size === 0; $("#vElim").textContent = S.sel.size ? `Eliminar ${miles(S.sel.size)} seleccionada(s)` : "Eliminar seleccionadas"; });
    $("#vElim").onclick = async () => {
      if (!await confirmar(`¿Eliminar ${miles(S.sel.size)} prestación(es) de la grilla del período ${per}? Las líneas que usen esos códigos quedarán sin valor de grilla. Queda registrado en la auditoría.`, "Eliminar", "peligro")) return;
      try { const r = await api("/api/valores/eliminar", { json: { os: S.os, ids: [...S.sel] } }); S.sel.clear(); toast(`${miles(r.eliminadas)} prestación(es) eliminadas`); contadores(); recargar(); } catch (err) { fallo(err); }
    };
  }
  $$("[data-ver]").forEach(b => b.onclick = () => { F.unidad = b.dataset.ver; F.esp = ""; F.tab = "prest"; S.pagina = 0; recargar(); });
  const aNum = t => Number(String(t).trim().replace(/\./g, "").replace(",", "."));
  $$("[data-uid]").forEach(i => {
    const boton = $(`[data-guardar="${i.dataset.uid}"]`);
    i.oninput = () => { const v = aNum(i.value); boton.disabled = !(v > 0) || Math.abs(v - Number(i.dataset.orig)) < 0.00005; };
    i.onkeydown = e => { if (e.key === "Enter" && !boton.disabled) boton.click(); };
    boton.onclick = async () => {
      const x = d.unidades.find(u => u.id === +i.dataset.uid), v = aNum(i.value);
      if (!await confirmar(`¿Cambiar «${x.tipo_unidad}» de ${x.especialidad} de ${pesos(x.valor)} a ${pesos(v)}? Se recalculan ${miles(x.prestaciones)} prestaciones del período ${per}.`, "Cambiar valor")) return;
      try { const r = await api("/api/unidades/" + x.id, { method: "PUT", json: { valor: v } }); toast(`Unidad actualizada · ${miles(r.recalculadas)} prestaciones recalculadas`); recargar(); } catch (err) { fallo(err); }
    };
  });
  $$("[data-fijo]").forEach(b => b.onclick = () => {
    const f = d.filas.find(x => x.id === +b.dataset.fijo);
    modal(`<h3>Cambiar valor fijo</h3><p>${esc(f.codigo || f.codigo_prestador)} · ${esc(f.descripcion)}</p>
      <form id="ffj"><label>Valor<input name="valor" value="${esc(String(f.valor).replace(".", ","))}" inputmode="decimal" required></label>
      <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Guardar</button></div></form>`);
    $("#ffj").onsubmit = async e => {
      e.preventDefault();
      try { await api("/api/valores/" + f.id, { method: "PUT", json: { valor: aNum(new FormData(e.target).get("valor")) } }); cerrarModal(); toast("Valor actualizado"); recargar(); } catch (err) { fallo(err); }
    };
  });
  $("#gBorrar").onclick = async () => {
    if (!await confirmar(`¿Eliminar la grilla ${per} de ${S.os}, con sus valores por unidad?`, "Eliminar", "peligro")) return;
    try { await api("/api/valores?" + qs({ os: S.os, periodo: per }), { method: "DELETE" }); S.filtros = {}; ir("valores"); } catch (err) { fallo(err); }
  };
};

/* ───────────── Bot EVWEB ───────────── */

VISTAS.bot = async () => {
  const o = S.me.obras[S.os];
  $("#subtitulo").textContent = "Extrae de EVWEB las prestaciones validadas. El rango se fragmenta en tramos de 9 días.";
  const hoy = new Date(), iso = d => d.toISOString().slice(0, 10);
  const ini = new Date(hoy.getFullYear(), hoy.getMonth(), 1, 12);
  $("#vista").innerHTML = `
    <div class="pasos">
      <div class="tarjeta"><h3>Parámetros</h3>
        <div class="rejilla">
          <label>Obra social<input value="${esc(o.nombre)}" disabled></label>
          <label>Estado de auditoría<input value="APROBADO EN OBRA SOCIAL" disabled></label>
          <label>Facturadas<input value="NO" disabled></label>
          <label>Fecha de carga desde<input type="date" id="bDesde" value="${iso(ini)}"></label>
          <label>Fecha de carga hasta<input type="date" id="bHasta" value="${iso(hoy)}"></label>
        </div>
        ${S.os === "SWISS" ? `<p class="suave">SWISS MEDICAL tiene dos códigos: el bot extrae primero 11062 (I.V.A.) y después 11060, y acumula ambos en Datos extraídos EVWEB.</p>` : ""}
        <p class="suave" id="bTramos"></p>
      </div>
      <div class="tarjeta"><h3>Credenciales EVWEB</h3>
        <div class="rejilla">
          <label>Usuario<input id="bUsu" autocomplete="off"></label>
          <label>Contraseña<input id="bCla" type="password" autocomplete="new-password"></label>
        </div>
        <p class="suave">Se usan solo para esta extracción; no se guardan.</p>
        <button class="btn primario" id="bIniciar">Iniciar extracción · ${NOMBRES[S.os]}</button>
      </div>
    </div>
    <div id="bEstado" class="bloque"></div>
    <div class="tarjeta"><h3>¿Ya tenés el Excel de EVWEB?</h3>
      <p class="suave">Podés cargar un «Exportar prácticas Excel» descargado a mano; queda guardado igual en Datos extraídos EVWEB.</p>
      <div class="fila"><input type="file" id="bArch" accept=".xlsx,.xls,.csv"><button class="btn" id="bImportar">Importar archivo</button></div>
    </div>`;
  const tramos = async () => {
    const r = await api("/api/evweb/tramos?" + qs({ desde: $("#bDesde").value, hasta: $("#bHasta").value }));
    $("#bTramos").innerHTML = r.tramos.length ? `<b>${r.tramos.length} tramo(s):</b> <span class="chips">${r.tramos.map(t => `<span>${t[0]} → ${t[1]}</span>`).join("")}</span>` : "Indicá un rango de fechas válido.";
  };
  $("#bDesde").onchange = $("#bHasta").onchange = tramos; tramos();

  const pintar = j => {
    const c = $("#bEstado"); if (!c) return;
    if (!j) { c.innerHTML = ""; return; }
    const [txt, pct] = j.progreso;
    const cab = j.estado === "corriendo" ? `<div class="aviso info" role="status"><span class="girando" aria-hidden="true"></span>${esc(NOMBRES[j.os])}: ${esc(txt)}</div>`
      : j.estado === "listo" ? `<div class="aviso ok" role="status">${ICO.ok}Extracción finalizada: ${miles(j.resultado.filas)} filas descargadas (${miles(j.resultado.nuevas)} nuevas) en ${j.resultado.descargados} de ${j.resultado.tramos} tramo(s). <a class="enlace" href="#" id="bVer">Ver datos extraídos</a></div>`
      : `<div class="aviso mal">Error: ${esc(j.error)}</div>`;
    c.innerHTML = `<div class="tarjeta">${cab}<div class="progreso"><div id="bBarra"></div></div>
      ${j.avisos.length ? `<div class="aviso">${j.avisos.map(esc).join("<br>")}</div>` : ""}<pre class="log">${esc(j.log.join("\n"))}</pre></div>`;
    $("#bBarra").style.width = Math.round(Math.min(pct, 1) * 100) + "%";
    if ($("#bVer")) $("#bVer").onclick = e => { e.preventDefault(); ir("evweb"); };
    $("#bIniciar").disabled = j.estado === "corriendo";
  };
  const seguir = id => {
    clearInterval(S.pollBot);
    const tick = async () => {
      try { const { job } = await api("/api/evweb/job?id=" + id); pintar(job); if (!job || job.estado !== "corriendo") { clearInterval(S.pollBot); contadores(); } } catch (e) { clearInterval(S.pollBot); }
    };
    tick(); S.pollBot = setInterval(tick, 3000);
  };
  const { job } = await api("/api/evweb/job");
  if (job) seguir(job.id);
  $("#bIniciar").onclick = async () => {
    try {
      const r = await api("/api/evweb/extraer", { json: { os: S.os, usuario: $("#bUsu").value, clave: $("#bCla").value, desde: $("#bDesde").value, hasta: $("#bHasta").value } });
      $("#bCla").value = ""; seguir(r.job);
    } catch (err) { fallo(err); }
  };
  $("#bImportar").onclick = async () => {
    const a = $("#bArch").files[0]; if (!a) return toast("Elegí el archivo", true);
    try { const r = await subir("/api/evweb/importar", { os: S.os }, a); toast(`${miles(r.filas)} filas leídas, ${miles(r.nuevas)} nuevas`); contadores(); } catch (err) { fallo(err); }
  };
};

/* ───────────── Datos extraídos EVWEB (solo consulta) ───────────── */

VISTAS.evweb = async () => {
  $("#subtitulo").textContent = "Información validada extraída de EVWEB. Solo consulta: no se puede modificar.";
  const F = S.filtros;
  const par = { os: S.os, q: F.q || "", fdesde: F.fdesde || "", fhasta: F.fhasta || "", prof: F.prof || "", nro: F.nro || "" };
  const d = await api("/api/evweb?" + qs({ ...par, limite: S.limite, desde: S.pagina * S.limite }));
  const cols = d.columnas.map(c => ({ k: c, t: c }));
  const fecha = t => t ? t.split("-").reverse().join("/") : "";
  $("#vista").innerHTML = `
    <div class="filtros">
      <label>Fecha desde<input type="date" id="fDesde" value="${esc(F.fdesde || "")}"></label>
      <label>Fecha hasta<input type="date" id="fHasta" value="${esc(F.fhasta || "")}"></label>
      ${filtrosBusqueda(F, d.profesionales)}
      ${paginador(d.total)}<span class="sep"></span>
      <a class="btn primario" href="/api/evweb/exportar?${qs(par)}">Exportar Excel</a>
      ${d.rango.n ? `<button class="btn peligro" id="evQuitar">Quitar datos EVWEB</button>` : ""}
    </div>
    ${tabla(cols, d.filas, { vacio: d.rango.n ? "Ninguna fila coincide con los filtros." : "Todavía no hay datos extraídos de EVWEB para esta obra social. Usá la sección Bot EVWEB." })}
    <p class="suave">${d.total ? "Hacé doble clic en una fila para ver todo su detalle. " : ""}${d.rango.n ? `En vista: ${miles(d.rango.n)} filas, prestaciones del ${fecha(d.rango.d)} al ${fecha(d.rango.h)}. ` : ""}El día 25 de cada mes se archivan los datos hasta el período ${esc(d.archivar_hasta)} y se quitan de esta vista; el administrador los descarga desde Inicio → Archivo.</p>
    ${d.extracciones.length ? `<p class="suave">Últimas extracciones: ${d.extracciones.slice(0, 6).map(e => `${esc(e.fecha)} (${esc(e.origen)}${e.desde ? ` ${esc(e.desde)}→${esc(e.hasta)}` : ""}: ${miles(e.filas)} filas, ${miles(e.nuevas)} nuevas)`).join(" · ")}</p>` : ""}`;
  const recargar = () => VISTAS.evweb().catch(fallo);
  if ($("#evQuitar")) $("#evQuitar").onclick = async () => {
    const ok = await confirmar(`ATENCIÓN: se van a borrar las ${miles(d.rango.n)} filas extraídas de EVWEB para ${NOMBRES[S.os]}. `
      + "No se puede deshacer desde la aplicación. Si no las borrás, se archivan solas el día 25. ¿Borrar todo ahora?", "Borrar todo", "peligro");
    if (!ok) return;
    try { const r = await api("/api/evweb?os=" + S.os, { method: "DELETE" }); toast(`${miles(r.filas)} filas de EVWEB borradas`); S.filtros = {}; contadores(); recargar(); } catch (err) { fallo(err); }
  };
  // Doble clic (o Enter con la fila enfocada) abre el detalle completo de la fila. Solo lectura.
  const detalle = i => {
    const f = d.filas[i]; if (!f) return;
    const campos = Object.entries(f).filter(([, v]) => String(v ?? "").trim() !== "");
    const vacios = Object.keys(f).length - campos.length;
    modal(`<h3>Detalle de la fila${f[d.columnas[0]] ? " · " + esc(f[d.columnas[0]]) : ""}</h3>
      <dl class="detalleFila">${campos.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>
      ${vacios ? `<p class="suave">${vacios} campo(s) sin dato no se muestran.</p>` : ""}
      <div class="pie"><button class="btn primario" data-cerrar>Cerrar</button></div>`);
  };
  $$("#vista tbody tr").forEach(tr => {
    tr.tabIndex = 0;
    tr.title = "Doble clic para ver el detalle";
    tr.ondblclick = () => detalle(+tr.dataset.id);
    // preventDefault: sin esto, el mismo Enter "aprieta" el botón Cerrar que recibe el foco
    tr.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); detalle(+tr.dataset.id); } };
  });
  enlazarPaginador(recargar);
  $("#fDesde").onchange = e => { F.fdesde = e.target.value; S.pagina = 0; recargar(); };
  $("#fHasta").onchange = e => { F.fhasta = e.target.value; S.pagina = 0; recargar(); };
  enlazarBusqueda(F, () => VISTAS.evweb());
};

/* ───────────── líneas (pre-facturación y facturación) ───────────── */

const COLS_LINEA = [
  { k: "cruce", t: "Cruce", f: f => `<span class="et ${f.cruce === "OK" || f.cruce === "GRILLA" ? "ok" : f.cruce === "MANUAL" ? "avi" : "mal"}">${esc(f.cruce)}</span>` },
  { k: "periodo", t: "Período" }, { k: "nro_transaccion", t: "N° transacción" }, { k: "fecha_prestacion", t: "Fecha" },
  { k: "afiliado_numero", t: "N° afiliado" }, { k: "afiliado_nombre", t: "Afiliado" },
  { k: "cod_practica", t: "Cód. archivo" },
  { k: "cod_propuesto", t: "Cód. propuesto", f: f => f.codigos === "Difieren cód." ? `<b title="${esc(f.desc_propuesta || "")}">${esc(f.cod_propuesto)}</b>` : esc(f.cod_propuesto || f.cod_practica) },
  { k: "codigos", t: "Códigos", f: f => `<span class="et ${f.codigos === "Difieren cód." ? "avi" : "ok"}">${esc(f.codigos || "")}</span>` },
  { k: "descripcion", t: "Prestación" }, { k: "cantidad", t: "Cant.", num: true },
  { k: "cuenta", t: "Cuenta" }, { k: "matricula", t: "Matrícula" }, { k: "profesional", t: "Profesional" },
  { k: "especialidad", t: "Especialidad" }, { k: "categoria", t: "Cat." },
  { k: "valor_unit", t: "Valor unit.", num: true, f: f => f.valor_unit ? pesos(f.valor_unit) : `<span class="et mal">sin valor</span>` },
  { k: "total", t: "Total", num: true, f: f => pesos(f.total) },
  { k: "coseguro", t: "Coseguro", num: true, f: f => f.coseguro ? pesos(f.coseguro) : `<span class="suave">—</span>` },
  { k: "valor_archivo", t: "Total archivo", num: true, f: f => f.valor_archivo ? pesos(f.valor_archivo * (f.cantidad || 1)) : `<span class="suave">—</span>` },
  { k: "valor_grilla", t: "Valor grilla", num: true, f: f => {
    if (!f.valor_grilla) return `<span class="suave">sin grilla</span>`;
    const tg = f.valor_grilla * (f.cantidad || 1), dif = Math.abs(tg - (f.total || 0)) > Math.max(1, tg * 0.001);
    return dif ? `<span class="et avi" title="Difiere del total de la línea">${pesos(tg)}</span>` : pesos(tg);
  } },
  { k: "origen_valor", t: "Origen valor" }, { k: "observacion", t: "Observación" },
];

function editarLinea(f, recargar) {
  const campos = [["nro_transaccion", "N° transacción"], ["fecha_prestacion", "Fecha prestación (dd/mm/aaaa)"], ["periodo", "Período (MMAAAA)"],
    ["afiliado_numero", "N° afiliado"], ["afiliado_nombre", "Afiliado"], ["cod_practica", "Código de prestación"],
    ["descripcion", "Descripción"], ["cantidad", "Cantidad"], ["valor_unit", "Valor unitario"], ["coseguro", "Coseguro"],
    ["cuenta", "Cuenta"], ["matricula", "Matrícula"], ["profesional", "Profesional"], ["cuit", "CUIT"],
    ["especialidad", "Especialidad"], ["categoria", "Categoría"], ["observacion", "Observación"]];
  modal(`<h3>Modificar línea · transacción ${esc(f.nro_transaccion)}</h3>
    <form id="fl"><div class="rejilla">${campos.map(([k, t]) => `<label>${t}<input name="${k}" value="${esc(f[k])}"></label>`).join("")}
      <label>Incremento % sobre el valor unitario<input name="incremento" id="lInc" inputmode="decimal" placeholder="Ej: 20 (negativo = descuento)"></label></div>
    <p class="suave" id="lIncVista"></p>
    <p><label class="enLinea"><input type="checkbox" id="auto" checked>
      Al cambiar cuenta o matrícula, completar el profesional desde el padrón; al cambiar código o categoría, tomar el valor de la grilla</label></p>
    <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Guardar</button></div></form>`);
  // Vista previa del incremento: valor actual → valor con el porcentaje aplicado
  const fl = $("#fl");
  const vistaInc = () => {
    const p = Number(String($("#lInc").value).trim().replace(",", ".")), base = Number(String(fl.elements.valor_unit.value).replace(",", "."));
    $("#lIncVista").textContent = p && base ? `Valor unitario ${pesos(base)} ${p > 0 ? "+" : "−"} ${Math.abs(p)} % = ${pesos(Math.round(base * (1 + p / 100) * 100) / 100)}. Queda anotado en la línea y en la auditoría.` : "";
  };
  $("#lInc").oninput = vistaInc; fl.elements.valor_unit.oninput = vistaInc;
  $("#fl").onsubmit = async e => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(e.target)), cambios = {};
    for (const [k] of campos) if (String(d[k]).trim() !== String(f[k] ?? "").trim()) cambios[k] = d[k];
    if (String(d.incremento || "").trim()) cambios.incremento = String(d.incremento).trim().replace(",", ".");
    if (!Object.keys(cambios).length) return cerrarModal();
    try { await api("/api/lineas/" + f.id, { method: "PUT", json: { cambios, autocompletar: $("#auto").checked } }); cerrarModal(); toast("Línea actualizada"); recargar(); } catch (err) { fallo(err); }
  };
}

function edicionMasiva(recargar) {
  const campos = [["cuenta", "Cuenta"], ["matricula", "Matrícula"], ["cod_practica", "Código de prestación"], ["valor_unit", "Valor unitario"], ["incremento", "Incremento % sobre el valor (ej: 20)"], ["categoria", "Categoría"], ["periodo", "Período (MMAAAA)"]];
  modal(`<h3>Modificar ${S.sel.size} línea(s) seleccionada(s)</h3><p class="suave">Completá solo lo que quieras cambiar; lo vacío no se toca.</p>
    <form id="fm"><div class="rejilla">${campos.map(([k, t]) => `<label>${t}<input name="${k}"></label>`).join("")}</div>
    <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Aplicar</button></div></form>`);
  $("#fm").onsubmit = async e => {
    e.preventDefault();
    const cambios = Object.fromEntries([...new FormData(e.target)].filter(([, v]) => String(v).trim() !== ""));
    if (!Object.keys(cambios).length) return cerrarModal();
    try { const r = await api("/api/lineas/accion", { json: { os: S.os, accion: "editar", ids: [...S.sel], cambios } }); cerrarModal(); informe(r, "modificada(s)"); recargar(); } catch (err) { fallo(err); }
  };
}

function informe(r, verbo) {
  if (!r.n_omitidas) return toast(`${miles(r.hechas)} línea(s) ${verbo}`);
  modal(`<h3>${miles(r.hechas)} línea(s) ${verbo} · ${miles(r.n_omitidas)} omitida(s)</h3>
    <div class="tabla tablaCorta"><table><thead><tr><th>Transacción</th><th>Motivo</th></tr></thead><tbody>
    ${r.omitidas.map(o => `<tr><td>${esc(o.nro)}</td><td>Falta: ${esc(o.faltan.join(", "))}</td></tr>`).join("")}</tbody></table></div>
    <div class="pie"><button class="btn primario" data-cerrar>Entendido</button></div>`);
}

async function accion(nombre, ids, recargar, verbo, extra = {}) {
  try {
    const r = await api("/api/lineas/accion", { json: { os: S.os, accion: nombre, ids, ...extra } });
    ids.forEach(i => S.sel.delete(i));
    if (r.fuente && !r.n_omitidas) toast(`${miles(r.hechas)} línea(s) enviada(s) a Facturación · ${miles(r.con_fuente)} con el valor ${r.fuente === "grilla" ? "de la grilla" : "del archivo"}${r.sin_fuente ? ` · ${miles(r.sin_fuente)} conservaron su valor` : ""}`);
    else informe(r, verbo);
    contadores(); recargar();
  } catch (err) { fallo(err); }
}

/* Al procesar se pregunta qué valor total queda: el del archivo validado o el de la grilla. */
function procesarConFuente(ids, recargar) {
  const sel = S.filas.filter(f => ids.includes(f.id));
  const suma = k => sel.reduce((t, f) => t + (f[k] ? f[k] * (f.cantidad || 1) : 0), 0);
  const cuenta = k => sel.filter(f => f[k] > 0).length;
  const fuera = ids.length - sel.length;
  modal(`<h3>Procesar ${miles(ids.length)} línea(s): ¿qué valor total tomar?</h3>
    <div class="opciones">
      <button class="opcion" data-fuente="archivo" ${cuenta("valor_archivo") || fuera ? "" : "disabled"}>
        <b>Valor total del archivo</b><span>${pesos(suma("valor_archivo"))}</span>
        <small>${miles(cuenta("valor_archivo"))} de ${miles(sel.length)} línea(s) en pantalla traen valor en el archivo validado</small></button>
      <button class="opcion" data-fuente="grilla" ${cuenta("valor_grilla") || fuera ? "" : "disabled"}>
        <b>Valor total de la grilla</b><span>${pesos(suma("valor_grilla"))}</span>
        <small>${miles(cuenta("valor_grilla"))} de ${miles(sel.length)} línea(s) en pantalla tienen valor en la grilla</small></button>
      <button class="opcion" data-fuente="actual">
        <b>Valor actual de la línea</b><span>${pesos(sel.reduce((t, f) => t + (f.total || 0), 0))}</span>
        <small>Procesa cada línea con el total que muestra ahora, sin cambiarlo</small></button>
    </div>
    <p class="suave">Las líneas que no tengan valor en la fuente elegida, y las que tienen un valor cargado a mano, conservan el valor que muestran ahora.${fuera ? ` Hay ${miles(fuera)} línea(s) seleccionada(s) en otras páginas: los totales de arriba son solo de las que están en pantalla.` : ""}</p>
    <div class="pie"><button class="btn" data-cerrar>Cancelar</button></div>`);
  $$(".opcion").forEach(b => b.onclick = async () => {
    cerrarModal();
    const fuente = b.dataset.fuente;
    // Si alguna línea tiene código propuesto distinto del archivo, se pregunta cuál queda
    let r = { difieren: 0, cambios: [] };
    try { r = await api("/api/lineas/resumen", { json: { os: S.os, ids } }); } catch (err) { return fallo(err); }
    if (!r.difieren) return accion("procesar", ids, recargar, "enviada(s) a Facturación", { fuente, codigo: "archivo" });
    modal(`<h3>¿Qué código de prestación dejar?</h3>
      <p>En ${miles(r.difieren)} de las ${miles(ids.length)} línea(s) el código propuesto difiere del código del archivo validado.</p>
      <div class="opciones">
        <button class="opcion" data-codigo="archivo"><b>Código del archivo</b><small>Deja el código tal como vino en el archivo validado</small></button>
        <button class="opcion" data-codigo="propuesto"><b>Código propuesto</b><small>Reemplaza el código por el propuesto en esas ${miles(r.difieren)} línea(s)</small></button>
      </div>
      <p class="suave">Cambios propuestos: ${esc(r.cambios.map(([k, n]) => `${k} (${miles(n)})`).join(" · "))}. El valor de la línea no cambia con esta elección.</p>
      <div class="pie"><button class="btn" data-cerrar>Cancelar</button></div>`);
    $$("[data-codigo]").forEach(c => c.onclick = () => { cerrarModal(); accion("procesar", ids, recargar, "enviada(s) a Facturación", { fuente, codigo: c.dataset.codigo }); });
  });
}

const CON_CLASIF = ["SANCOR"];      // obras sociales que separan VALIDADA de VALIDADA MANUAL
const etClasif = c => `<span class="et ${c === "VALIDADA MANUAL" ? "avi" : "ok"}" title="${c === "VALIDADA MANUAL" ? "Validada manual" : "Validada"}">${c === "VALIDADA MANUAL" ? "VM" : "V"}</span>`;
const etClasifLargo = c => `<span class="et ${c === "VALIDADA MANUAL" ? "avi" : "ok"}">${c === "VALIDADA MANUAL" ? "Validada manual" : "Validada"}</span>`;
// íconos de las acciones de cada fila: lápiz (modificar), tacho (eliminar) y tilde (procesar)
const ICO_LAPIZ = `<svg class="ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11.2 2.6l2.2 2.2L5.6 12.6l-3 .8.8-3z"/><path d="M9.8 4l2.2 2.2"/></svg>`;
const ICO_TACHO = `<svg class="ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 4.5h11"/><path d="M6 4.5V3a.8.8 0 0 1 .8-.8h2.4A.8.8 0 0 1 10 3v1.5"/><path d="M4 4.5l.6 8a1.2 1.2 0 0 0 1.2 1.1h4.4a1.2 1.2 0 0 0 1.2-1.1l.6-8"/><path d="M6.7 7v4M9.3 7v4"/></svg>`;
const ICO_TILDE = `<svg class="ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 4.8"/></svg>`;
const btnIco = (clase, dato, id, ico, texto) => `<button class="btn mini ico-solo ${clase}" data-${dato}="${id}" title="${texto}" aria-label="${texto}">${ico}</button>`;
// dos hojas superpuestas: copiar
const ICO_COPIAR = `<svg class="ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.6"/><path d="M10.5 5.5V4a1.5 1.5 0 0 0-1.5-1.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5"/></svg>`;

async function vistaLineas(estado, cfg) {
  const F = S.filtros;
  const conClasif = CON_CLASIF.includes(S.os) && estado !== "template";
  if (conClasif && estado === "facturacion" && !F.clasif) F.clasif = "VALIDADA";      // Facturación abre en la solapa «Validadas»
  const par = { os: S.os, estado, periodo: F.periodo || "", q: F.q || "", cruce: F.cruce || "", prof: F.prof || "", nro: F.nro || "", rf: F.rf || "", afil: F.afil || "", cods: F.cods || "", valor: F.valor || "", cat: F.cat || "", esp: F.esp || "", clasif: conClasif ? (F.clasif || "") : "" };
  const conIva = estado !== "template";
  const opcCond = (lista, sel) => lista.map(c => `<option value="${esc(c)}" ${c === sel ? "selected" : ""}>${c === "-" ? "Sin dato" : esc(c)}</option>`).join("");
  const d = await api("/api/lineas?" + qs({ ...par, limite: S.limite, desde: S.pagina * S.limite }));
  S.filas = d.filas;
  const colsLineas = ordenarCols([...(conClasif ? [{ k: "clasif", t: "Estado", f: f => etClasif(f.clasif) }] : []), ...COLS_LINEA.slice(0, -1),
    ...(conClasif ? [{ k: "cambios_txt", t: "Qué cambió", f: f => f.cambios_txt ? `<span class="cambio">${esc(f.cambios_txt)}</span>` : "" }] : []),
    { k: "resp_fiscal", t: "Cond. profesional" },
    ...(d.cond_afil.some(c => c !== "-") ? [{ k: "cond_afiliado", t: "Cond. afiliado" }] : []),
    { k: "iva", t: "IVA", f: f => f.iva === null || f.iva === undefined ? "" : `<span class="et ${f.iva ? "ok" : ""}">${esc(f.iva)}</span>` },
    COLS_LINEA[COLS_LINEA.length - 1]], "lineas");
  const recargar = () => vistaLineas(estado, cfg).catch(fallo);
  const porClasif = k => (d.clasificacion && d.clasificacion[k]) || { lineas: 0, importe: 0 };
  $("#lista").innerHTML = `
    ${conClasif && estado === "facturacion" ? `<div class="pestanas" role="tablist">
      <button role="tab" aria-selected="${F.clasif !== "VALIDADA MANUAL"}" class="${F.clasif !== "VALIDADA MANUAL" ? "activo" : ""}" data-clasif="VALIDADA">Validadas <b>${miles(porClasif("VALIDADA").lineas)}</b></button>
      <button role="tab" aria-selected="${F.clasif === "VALIDADA MANUAL"}" class="${F.clasif === "VALIDADA MANUAL" ? "activo" : ""}" data-clasif="VALIDADA MANUAL">Validadas manuales <b>${miles(porClasif("VALIDADA MANUAL").lineas)}</b></button>
    </div>` : ""}
    <div class="banda"><div class="kpis"><div class="kpi"><span>Líneas</span><b>${miles(d.total)}</b></div>
      <div class="kpi"><span>Importe</span><b>${pesos(d.importe)}</b></div>
      ${estado === "prefact" ? `<div class="kpi"><span>Listas para procesar</span><b>${miles(d.listas)}</b></div><div class="kpi"><span>A revisar</span><b>${miles(d.total - d.listas)}</b></div>` : ""}
      ${conClasif && estado === "prefact" ? `<div class="kpi"><span>Validadas (V)</span><b>${miles(porClasif("VALIDADA").lineas)}</b></div><div class="kpi"><span>Validadas manuales (VM)</span><b>${miles(porClasif("VALIDADA MANUAL").lineas)}</b></div>` : ""}
      <div class="kpi"><span>Seleccionadas</span><b id="nSel">0</b></div></div>
      <div class="acciones">${cfg.masivas}${conIva ? `<button class="btn" data-masiva id="mReval">Revalorizar seleccionadas</button><button class="btn" data-masiva id="mIva">Asignar IVA</button>` : ""}</div></div>
    <div class="filtros">
      <label>Período<select id="fPer"><option value="">Todos</option>${d.periodos.map(p => `<option ${p === F.periodo ? "selected" : ""}>${p}</option>`).join("")}</select></label>
      ${estado === "prefact" ? `<label>Cruce<select id="fCru"><option value="">Todos</option>${["OK", ...(S.os === "SWISS" ? ["GRILLA"] : []), "MANUAL", "SIN EVWEB", "SIN PADRON"].map(c => `<option ${c === F.cruce ? "selected" : ""}>${c}</option>`).join("")}</select></label>` : ""}
      ${d.cond_prof.some(c => c !== "-") ? `<label>Condición del profesional<select id="fRf"><option value="">Todas</option>${opcCond(d.cond_prof, F.rf)}</select></label>` : ""}
      ${d.cond_afil.some(c => c !== "-") ? `<label>Condición del afiliado<select id="fAfil"><option value="">Todas</option>${opcCond(d.cond_afil, F.afil)}</select></label>` : ""}
      ${conClasif && estado === "prefact" ? `<label>Estado<select id="fClasif"><option value="">Todos</option><option value="VALIDADA" ${F.clasif === "VALIDADA" ? "selected" : ""}>V · Validada</option><option value="VALIDADA MANUAL" ${F.clasif === "VALIDADA MANUAL" ? "selected" : ""}>VM · Validada manual</option></select></label>` : ""}
      <label>Cat.<select id="fCat"><option value="">Todas</option>${opcCond(d.categorias, F.cat)}</select></label>
      <label>Especialidad<select id="fEspL"><option value="">Todas</option>${opcCond(d.especialidades, F.esp)}</select></label>
      <label>Valor unitario<select id="fValor"><option value="">Todos</option><option value="sin" ${F.valor === "sin" ? "selected" : ""}>Sin valor (${miles(d.sin_valor)})</option><option value="con" ${F.valor === "con" ? "selected" : ""}>Con valor</option></select></label>
      ${d.difieren || F.cods ? `<label>Códigos<select id="fCods"><option value="">Todos</option><option value="difieren" ${F.cods === "difieren" ? "selected" : ""}>Difieren cód. (${miles(d.difieren)})</option><option value="coinciden" ${F.cods === "coinciden" ? "selected" : ""}>Coinciden códigos</option></select></label>` : ""}
      ${filtrosBusqueda(F, d.profesionales)}
      ${paginador(d.total)}<span class="sep"></span>
      ${conClasif && estado === "prefact" ? `<button class="btn primario" id="lAgregar" title="Agregar una línea a mano">＋ Agregar línea</button>` : ""}
      ${conIva && d.total ? `<button class="btn" id="selFiltradas">Seleccionar las ${miles(d.total)} filtradas</button>` : ""}
      <a class="btn" href="/api/lineas/exportar?${qs(par)}">Exportar Excel</a>
      ${ordenGuardado("lineas").length ? `<button class="btn" id="colsReset">Restablecer columnas</button>` : ""}
    </div>
    <p class="suave sinMargen">Para cambiar el orden de las columnas, arrastrá el encabezado de una columna hasta el lugar donde la querés. El orden queda guardado en este navegador.</p>
    ${tabla(colsLineas, d.filas, { sel: true, mover: true, vacio: (F.prof || F.nro || F.q || F.periodo || F.cruce || F.rf || F.afil || F.cat || F.esp || F.valor || F.cods || (estado === "prefact" && F.clasif)) ? "Ninguna línea coincide con los filtros." : cfg.vacio, acciones: f => (conClasif && estado === "prefact" ? btnIco("", "copiar", f.id, ICO_COPIAR, "Copiar") : "") + cfg.acciones(f) })}`;
  enlazarPaginador(recargar);
  enlazarColumnas("lineas", colsLineas, recargar);
  // ── clasificación (SANCOR): solapas de Facturación, filtro de estado, alta manual y copia
  $$("[data-clasif]").forEach(b => b.onclick = () => { F.clasif = b.dataset.clasif; S.pagina = 0; S.sel.clear(); recargar(); });
  if ($("#fClasif")) $("#fClasif").onchange = e => { F.clasif = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  $$("[data-copiar]").forEach(b => b.onclick = async () => {
    try {
      const r = await api(`/api/lineas/${b.dataset.copiar}/copiar`, { method: "POST" });
      toast("Prestación copiada: queda como validada manual (VM), lista para editar"); contadores(); await vistaLineas(estado, cfg);
      editarLinea(r, recargar);
    } catch (err) { fallo(err); }
  });
  if ($("#lAgregar")) $("#lAgregar").onclick = () => {
    const campos = [["nro_transaccion", "N° de orden / transacción", "required"], ["periodo", "Período (MMAAAA)", `required value="${esc(F.periodo || (d.periodos[0] || periodoPorDefecto()))}" maxlength="6"`],
      ["fecha_prestacion", "Fecha de la prestación (dd/mm/aaaa)", ""], ["afiliado_numero", "N° de afiliado", ""], ["afiliado_nombre", "Afiliado", ""],
      ["cod_practica", "Código de prestación", "required"], ["descripcion", "Descripción", ""], ["cantidad", "Cantidad", 'value="1" inputmode="decimal"'],
      ["cuenta", "Cuenta del profesional", ""], ["valor_unit", "Valor unitario (vacío = el de la grilla)", 'inputmode="decimal"']];
    modal(`<h3>Agregar línea a mano · ${NOMBRES[S.os]}</h3>
      <form id="fla"><div class="rejilla">${campos.map(([k, t, extra]) => `<label>${t}<input name="${k}" ${extra}></label>`).join("")}</div>
      <p class="suave">El profesional, la matrícula, la especialidad y la categoría se completan desde el padrón con la cuenta. La línea queda como validada manual (VM).</p>
      <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Agregar línea</button></div></form>`);
    $("#fla").onsubmit = async e => {
      e.preventDefault();
      try { await api("/api/lineas", { json: { os: S.os, ...Object.fromEntries(new FormData(e.target)) } }); cerrarModal(); toast("Línea agregada como validada manual (VM)"); contadores(); recargar(); } catch (err) { fallo(err); }
    };
  };
  if ($("#fRf")) $("#fRf").onchange = e => { F.rf = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  if ($("#fAfil")) $("#fAfil").onchange = e => { F.afil = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  if ($("#fCods")) $("#fCods").onchange = e => { F.cods = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  $("#fCat").onchange = e => { F.cat = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  $("#fEspL").onchange = e => { F.esp = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  $("#fValor").onchange = e => { F.valor = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  // Selección masiva: todas las líneas que cumplen los filtros, no solo las de la página
  if ($("#selFiltradas")) $("#selFiltradas").onclick = async () => {
    try {
      const ids = await traerIds();
      S.sel.clear(); ids.forEach(i => S.sel.add(i));
      toast(`${miles(ids.length)} línea(s) seleccionada(s)`); repintarSeleccion();   // sin volver a dibujar la tabla
    } catch (err) { fallo(err); }
  };
  // Revalorización en bloque: volver a valorizar, asignar un valor o aplicar un incremento
  if ($("#mReval")) $("#mReval").onclick = () => {
    const n = S.sel.size;
    modal(`<h3>Revalorizar ${miles(n)} línea(s) seleccionada(s)</h3>
      <h4 class="sinMargen">1 · Revalorizar automáticamente</h4>
      <p class="suave">Recalcula cada línea con lo que está cargado ahora y reemplaza también los valores puestos a mano.</p>
      <div class="fila">
        <button type="button" class="btn primario" data-rv="grilla">Revalorizar según grilla</button>
        <button type="button" class="btn primario" data-rv="evweb">Revalorizar según EVWEB</button>
      </div>
      <p class="suave"><b>Según grilla</b>: toma categoría y especialidad del padrón y el valor de la grilla y de «Otros». <b>Según EVWEB</b>: además vuelve a buscar cada transacción en los datos extraídos de EVWEB, toma de ahí el profesional (cuenta, matrícula, especialidad y categoría del padrón) y actualiza el cruce.</p>
      <h4>2 · O asignar un valor a mano</h4>
      <form id="frv"><div class="rejilla">
        <label>Asignar este valor unitario a todas<input name="valor_unit" inputmode="decimal" placeholder="Ej: 42680,25"></label>
        <label>O aplicar un incremento % sobre el valor de cada una<input name="incremento" inputmode="decimal" placeholder="Ej: 20 (negativo = descuento)"></label></div>
        <p class="suave">Completá uno solo de los dos campos. El total de cada línea se recalcula con su cantidad. Queda registrado en la auditoría.</p>
        <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Aplicar valor</button></div></form>`);
    $$("[data-rv]").forEach(b => b.onclick = async () => {
      const modo = b.dataset.rv;
      cerrarModal();
      try {
        const r = await api("/api/lineas/accion", { json: { os: S.os, accion: "revalorizar", modo, ids: [...S.sel] } });
        contadores(); recargar();
        modal(`<h3>Revalorización ${modo === "evweb" ? "según EVWEB" : "según grilla"} terminada</h3>
          <dl class="detalleFila">
            ${modo === "evweb" ? `<div><dt>Resultado del cruce</dt><dd>${esc(Object.entries(r.por_cruce).map(([k, v]) => `${k}: ${miles(v)}`).join(" · "))}</dd></div>` : ""}
            <div><dt>Revalorizadas</dt><dd>${miles(r.hechas)}</dd></div><div><dt>Con cambios</dt><dd>${miles(r.cambiaron)}</dd></div>
            <div><dt>Sin cambios</dt><dd>${miles(r.sin_cambio)}</dd></div><div><dt>Sin valor (no se tocaron)</dt><dd>${miles(r.n_omitidas)}</dd></div>
            <div><dt>Importe de las que cambiaron</dt><dd>${pesos(r.importe_antes)} → ${pesos(r.importe_despues)}</dd></div>
          </dl>
          <div class="pie"><button class="btn primario" data-cerrar>Cerrar</button></div>`);
      } catch (err) { fallo(err); }
    });
    $("#frv").onsubmit = async e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target)), v = String(d.valor_unit).trim(), inc = String(d.incremento).trim();
      if (!v && !inc) return toast("Completá el valor o el incremento", true);
      if (v && inc) return toast("Completá solo uno: valor o incremento", true);
      const cambios = v ? { valor_unit: v } : { incremento: inc.replace(",", ".") };
      try { const r = await api("/api/lineas/accion", { json: { os: S.os, accion: "editar", ids: [...S.sel], cambios } }); cerrarModal(); informe(r, v ? "con el valor asignado" : "con el incremento aplicado"); contadores(); recargar(); } catch (err) { fallo(err); }
    };
  };
  // IVA en bloque: 1 = calcula IVA, 0 = no calcula IVA
  if ($("#mIva")) $("#mIva").onclick = () => {
    modal(`<h3>Asignar IVA a ${miles(S.sel.size)} línea(s)</h3>
      <p class="suave">Se cambia solo el IVA de las líneas seleccionadas. Queda registrado en la auditoría.</p>
      <div class="opciones">
        <button class="opcion" data-iva="1"><b>1 · Calcula IVA</b><span>El template lleva IVA en estas líneas.</span></button>
        <button class="opcion" data-iva="0"><b>0 · No calcula IVA</b><span>El template va sin IVA en estas líneas.</span></button>
      </div>
      <div class="pie"><button class="btn" data-cerrar>Cancelar</button></div>`);
    $$("[data-iva]").forEach(b => b.onclick = () => { cerrarModal(); accion("iva", [...S.sel], recargar, "con IVA " + b.dataset.iva, { iva: +b.dataset.iva }); });
  };
  $("#fPer").onchange = e => { F.periodo = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  if ($("#fCru")) $("#fCru").onchange = e => { F.cruce = e.target.value; S.pagina = 0; S.sel.clear(); recargar(); };
  enlazarBusqueda(F, () => vistaLineas(estado, cfg));
  const traerIds = async () => (await api("/api/lineas?" + qs({ ...par, solo_ids: 1 }))).ids;
  const repintarSeleccion = enlazarSeleccion(() => { $("#nSel").textContent = miles(S.sel.size); $$("[data-masiva]").forEach(b => b.disabled = S.sel.size === 0); },
    { total: d.total, traerIds });
  const fila = id => d.filas.find(f => f.id === +id);
  $$("[data-editar]").forEach(b => b.onclick = () => editarLinea(fila(b.dataset.editar), recargar));
  $$("[data-eliminar]").forEach(b => b.onclick = async () => { if (await confirmar("¿Eliminar esta línea?", "Eliminar", "peligro")) accion("eliminar", [+b.dataset.eliminar], recargar, "eliminada(s)"); });
  $$("[data-procesar]").forEach(b => b.onclick = () => procesarConFuente([+b.dataset.procesar], recargar));
  $$("[data-rechazar]").forEach(b => b.onclick = () => accion("rechazar", [+b.dataset.rechazar], recargar, "devuelta(s) a Pre-facturación"));
  cfg.enlazar(recargar, d);
}

VISTAS.prefact = async () => {
  $("#subtitulo").textContent = "Cruza el archivo de prestaciones validadas con lo extraído de EVWEB por número de transacción.";
  $("#vista").innerHTML = `
    <div class="tarjeta bloque"><h3>Nueva pre-facturación · ${NOMBRES[S.os]}</h3>
      <div class="fila">
        <label>Archivo de prestaciones validadas<input type="file" id="pArch" accept=".xlsx,.xls,.csv"></label>
        <label>Período de pre-facturación (MMAAAA)<input id="pPer" value="${periodoPorDefecto()}" maxlength="6" size="8"></label>
        ${S.os === "SWISS"
          ? `<button class="btn primario" id="pIniciar" data-modo="grilla">Cruzar y valorizar según grilla</button>
             <button class="btn primario" id="pIniciar2" data-modo="evweb">Cruzar y validar según EVWEB</button>`
          : `<button class="btn primario" id="pIniciar" data-modo="evweb">Comenzar a prefacturar</button>`}
        <span class="sep"></span>
        <button class="btn peligro" id="pReiniciar">Reiniciar</button>
      </div>
      ${S.os === "SWISS" ? `<p class="suave sinMargen">El reporte de SWISS MEDICAL no viene valorizado. <b>Según grilla</b>: toma el profesional por el CUIT del efector y valoriza con la grilla de valores cargada en «Valores», sin usar EVWEB. <b>Según EVWEB</b>: además cruza cada transacción con lo extraído de EVWEB (códigos 11062 y 11060) y marca las que no estén; el valor sale igual de la base.</p>` : ""}
      <div id="pRes"></div>
    </div><div id="lista"></div>`;
  const etiquetas = {};
  $$("#pIniciar, #pIniciar2").forEach(b => { etiquetas[b.id] = b.textContent; });
  const importar = async (a, periodo, soloNuevas, modo) => {
    const botones = $$("#pIniciar, #pIniciar2");
    const b = botones.find(x => x.dataset.modo === modo) || botones[0];
    botones.forEach(x => { x.disabled = true; });
    b.setAttribute("aria-busy", "true"); b.textContent = "Cruzando…";
    try {
      const r = await subir("/api/prefacturar", { os: S.os, periodo, solo_nuevas: soloNuevas ? "1" : "", modo }, a);
      $("#pRes").innerHTML = `<div class="aviso sinMargen ${r.sin_evweb || r.sin_padron ? "" : "ok"}">
        ${r.modo ? (r.modo === "grilla" ? "Cruce y valorización según grilla · " : "Cruce y validación según EVWEB · ") : ""}${miles(r.insertadas)} línea(s) incorporadas de ${miles(r.total)} del archivo · ${r.modo === "grilla" ? "con profesional" : "cruce OK"}: ${miles(r.ok)}${r.modo === "grilla" ? "" : ` · sin EVWEB: ${miles(r.sin_evweb)}`} · sin padrón: ${miles(r.sin_padron)} · sin valor${r.modo ? " (a revisar)" : ""}: ${miles(r.sin_valor)}
        ${r.duplicadas ? ` · ya cargadas antes (omitidas): ${miles(r.duplicadas)}` : ""}${r.anuladas ? ` · anuladas (omitidas): ${miles(r.anuladas)}` : ""}
        ${r.grilla_periodo ? ` · grilla usada: ${r.grilla_periodo}` : " · sin grilla de valores cargada"}
        · ahora hay ${miles(r.en_prefacturacion)} línea(s) acumuladas en pre-facturación</div>`;
      contadores(); cargar();
    } catch (err) {
      const dup = err.estado === 409 && err.datos && err.datos.duplicado;
      if (!dup) fallo(err);
      else {
        // El archivo trae transacciones ya cargadas: no se importó nada
        $("#pRes").innerHTML = `<div class="aviso mal sinMargen" role="alert">${esc(err.message)}</div>`;
        modal(`<h3>Importación frenada: hay transacciones repetidas</h3>
          <p>${esc(err.message)}</p>
          <dl class="detalleFila">
            <div><dt>Filas del archivo</dt><dd>${miles(dup.total)}</dd></div>
            <div><dt>Ya cargadas</dt><dd>${miles(dup.duplicadas)}</dd></div>
            <div><dt>Nuevas</dt><dd>${miles(dup.nuevas)}</dd></div>
            <div><dt>Dónde están las repetidas</dt><dd>${esc(Object.entries(dup.donde).map(([k, v]) => `${miles(v)} en ${k}`).join(" · "))}</dd></div>
            <div><dt>Ejemplos de transacciones</dt><dd>${esc(dup.ejemplos.join(", "))}</dd></div>
          </dl>
          <p class="suave">${dup.nuevas ? "Si es un archivo distinto que se superpone con uno anterior, podés importar solo las transacciones nuevas; las repetidas se dejan como están." : "Todas las transacciones del archivo ya estaban cargadas: no hay nada nuevo para importar."}</p>
          <div class="pie"><button class="btn" data-cerrar>Cerrar</button>
            ${dup.nuevas ? `<button class="btn primario" id="soloNuevas">Importar solo las ${miles(dup.nuevas)} nuevas</button>` : ""}</div>`);
        if ($("#soloNuevas")) $("#soloNuevas").onclick = () => { cerrarModal(); importar(a, periodo, true, modo); };
      }
    }
    botones.forEach(x => { x.disabled = false; x.textContent = etiquetas[x.id]; });
    b.removeAttribute("aria-busy");
  };
  $$("#pIniciar, #pIniciar2").forEach(b => b.onclick = () => {
    const a = $("#pArch").files[0]; if (!a) return toast("Elegí el archivo de prestaciones validadas", true);
    importar(a, $("#pPer").value, false, b.dataset.modo);
  });
  // Reiniciar: borra lo que está en pre-facturación para empezar de nuevo
  $("#pReiniciar").onclick = async () => {
    const ok = await confirmar(`ATENCIÓN: se van a borrar TODAS las líneas que están en Pre-facturación de ${NOMBRES[S.os]}, `
      + "incluidas las correcciones hechas a mano. Lo que ya está en Facturación o en templates no se toca. ¿Reiniciar?", "Reiniciar", "peligro");
    if (!ok) return;
    try {
      const r = await api("/api/prefacturar/reiniciar", { json: { os: S.os } });
      S.sel.clear(); S.filtros = {}; S.pagina = 0;
      $("#pRes").innerHTML = `<div class="aviso info sinMargen" role="status">Pre-facturación reiniciada: se borraron ${miles(r.lineas)} línea(s) por ${pesos(r.importe)}. Podés volver a subir los archivos.</div>`;
      contadores(); cargar();
    } catch (err) { fallo(err); }
  };
  const cargar = () => vistaLineas("prefact", {
    vacio: "No hay líneas en pre-facturación. Subí el archivo de prestaciones validadas y presioná «Comenzar a prefacturar».",
    masivas: `<button class="btn ok" data-masiva id="mProc">Procesar seleccionadas</button>
      <button class="btn" data-masiva id="mEdit">Modificar seleccionadas</button>
      <button class="btn peligro" data-masiva id="mElim">Eliminar seleccionadas</button>`,
    acciones: f => btnIco("", "editar", f.id, ICO_LAPIZ, "Modificar") + btnIco("peligro", "eliminar", f.id, ICO_TACHO, "Eliminar") + btnIco("ok", "procesar", f.id, ICO_TILDE, "Procesar"),
    enlazar: recargar => {
      $("#mProc").onclick = () => procesarConFuente([...S.sel], recargar);
      $("#mEdit").onclick = () => edicionMasiva(recargar);
      $("#mElim").onclick = async () => { if (await confirmar(`¿Eliminar ${S.sel.size} línea(s)?`, "Eliminar", "peligro")) accion("eliminar", [...S.sel], recargar, "eliminada(s)"); };
    },
  });
  await cargar();
};

VISTAS.fact = async () => {
  $("#subtitulo").textContent = "Líneas procesadas desde Pre-facturación. Seleccioná y generá el template.";
  $("#vista").innerHTML = `<div id="lista"></div>`;
  await vistaLineas("facturacion", {
    vacio: "No hay líneas en facturación. Procesalas desde Pre-facturación.",
    masivas: `<button class="btn primario" data-masiva id="mTpl">Generar template</button>
      <button class="btn" data-masiva id="mEdit">Modificar seleccionadas</button>
      <button class="btn peligro" data-masiva id="mRech">Rechazar seleccionadas</button>`,
    acciones: f => btnIco("", "editar", f.id, ICO_LAPIZ, "Modificar") + `<button class="btn mini peligro" data-rechazar="${f.id}">Rechazar</button>`,
    enlazar: recargar => {
      $("#mEdit").onclick = () => edicionMasiva(recargar);
      $("#mRech").onclick = () => accion("rechazar", [...S.sel], recargar, "devuelta(s) a Pre-facturación");
      $("#mTpl").onclick = async () => {
        if (!await confirmar(`¿Generar el template con ${S.sel.size} línea(s)?`, "Generar template")) return;
        try {
          const r = await api("/api/templates", { json: { os: S.os, ids: [...S.sel] } });
          S.sel.clear(); contadores();
          modal(`<h3>Template generado</h3><p><b>${esc(r.nombre)}</b> · ${miles(r.filas)} filas${r.clasif ? " · " + (r.clasif === "VALIDADA MANUAL" ? "validadas manuales" : "validadas") : ""}</p>
            <div class="pie"><button class="btn" data-cerrar>Seguir acá</button><a class="btn" href="/api/templates/${r.id}/descargar">Descargar</a>
            <button class="btn primario" id="irTpl">Ir a Templates</button></div>`);
          $("#irTpl").onclick = () => { cerrarModal(); ir("templates"); };
          recargar();
        } catch (err) { fallo(err); }
      };
    },
  });
};

/* ───────────── Templates ───────────── */

VISTAS.templates = async () => {
  $("#subtitulo").textContent = "Templates de importación generados desde Facturación.";
  const { filas } = await api("/api/templates?os=" + S.os);
  const cols = [{ k: "nombre", t: "Template", f: f => `<b>${esc(f.nombre)}</b>` }, { k: "periodo", t: "Período" }, ...(filas.some(f => f.clasif) ? [{ k: "clasif", t: "Tipo", f: f => f.clasif ? etClasifLargo(f.clasif) : "" }] : []), { k: "fecha", t: "Generado" },
    { k: "filas", t: "Filas", num: true, f: f => miles(f.filas) }, { k: "total", t: "Importe", num: true, f: f => pesos(f.total) }];
  $("#vista").innerHTML = tabla(cols, filas, { vacio: "Todavía no se generaron templates para esta obra social.",
    acciones: f => `<a class="btn mini primario" href="/api/templates/${f.id}/descargar">Descargar</a>
      <button class="btn mini peligro" data-deshacer="${f.id}">Deshacer</button>` });
  $$("[data-deshacer]").forEach(b => b.onclick = async () => {
    const t = filas.find(f => f.id === +b.dataset.deshacer);
    if (!await confirmar(`¿Deshacer ${t.nombre}? Sus ${t.filas} líneas vuelven a Facturación y el template se elimina.`, "Deshacer", "peligro")) return;
    try { await api("/api/templates/" + t.id, { method: "DELETE" }); ir("templates"); } catch (err) { fallo(err); }
  });
};

/* ───────────── Presentaciones ───────────── */

VISTAS.present = async () => {
  const link = S.me.links[S.os];
  if (S.os === "AVALIAN") {
    $("#subtitulo").textContent = "AVALIAN no requiere conversión: la presentación se hace directamente en el portal.";
    $("#vista").innerHTML = `<div class="tarjeta"><h3>Portal de prestadores AVALIAN</h3>
      <p><a class="enlace" href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(link)}</a></p>
      <a class="btn primario" href="${esc(link)}" target="_blank" rel="noopener noreferrer">Ir a AVALIAN</a></div>`;
    return;
  }
  const galeno = S.os === "GALENO", swiss = S.os === "SWISS", conVal = galeno || swiss;
  $("#subtitulo").textContent = galeno
    ? "Convierte el archivo de facturación «PrestacionesExport» al formato PlanillaPrestaciones de GALENO."
    : swiss ? "Agrega al «PrestacionesExport» la matrícula (MP) y la columna Total: honorario menos coseguro, con IVA cuando corresponde."
    : "Agrega al «PrestacionesExport» la columna MP (matrícula del padrón) a continuación de Matricula.";
  $("#vista").innerHTML = `
    <div class="tarjeta bloque"><h3>1 · Conversor ${NOMBRES[S.os]}${swiss ? " para prestaciones validadas (con coseguro)" : ""}</h3>
      <div class="fila">
        <label>Archivo «PrestacionesExport»<input type="file" id="cArch" accept=".xlsx,.xls,.csv"></label>
        <label>Período (MMAAAA)<input id="cPer" value="${periodoPorDefecto()}" maxlength="6" size="8"></label>
        <label>N° de factura (opcional)<input id="cFac" placeholder="0005-00004519" size="16"></label>
        ${conVal ? `<label>${galeno ? "Archivo validado de Galeno (coseguros, opcional)" : "Archivo de Swiss Medical tal como sale de la obra social (coseguros)"}<input type="file" id="cVal" accept=".xlsx,.xls,.csv"></label>` : ""}
        <button class="btn primario" id="cIniciar">Iniciar conversor</button>
      </div>
      <p class="suave">Si el export trae varias obras sociales, indicá el N° de factura de ${NOMBRES[S.os]} para convertir solo esas filas.${galeno ? " El importe del anexo es el total menos el coseguro de cada transacción; los coseguros se toman del archivo validado cargado en Pre-facturación, o del que subas acá." : ""}${swiss ? " Al archivo de facturación se le agregan dos columnas: MP (matrícula del padrón) al lado de Matricula, y Total a continuación de IVA = (Honorarios − Coseguro) + IVA. El IVA es el 10,5 % de ese neto cuando la columna IVA vale 1; el coseguro se descuenta completo. El coseguro se busca por número de transacción en el archivo de Swiss: el que subas acá o, si no subís ninguno, el que ya esté cargado en Pre-facturación." : ""}</p>
      <div id="cRes"></div>
    </div>
    <div class="tarjeta${swiss ? " bloque" : ""}"><h3>${swiss ? "2 · Descargar el archivo de facturación modificado" : "2 · Descargar y presentar"}</h3>
      <div class="fila"><button class="btn ok" id="cDesc" disabled>${galeno ? "Descargar Anexo de prestaciones" : "Descargar archivo convertido"}</button>
      ${link ? `<a class="enlace" href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(link)}</a>` : ""}</div>
      ${link ? `<p class="suave">Al descargar se abre el portal de ${NOMBRES[S.os]} en otra pestaña.</p>` : ""}
    </div>`;
  let listo = null;
  $("#cIniciar").onclick = async () => {
    const a = $("#cArch").files[0]; if (!a) return toast("Elegí el archivo PrestacionesExport", true);
    const b = $("#cIniciar"); b.disabled = true; b.textContent = "Convirtiendo…";
    try {
      const fd = new FormData(); fd.append("periodo", $("#cPer").value); fd.append("factura", $("#cFac").value); fd.append("archivo", a);
      if ($("#cVal") && $("#cVal").files[0]) fd.append("validado", $("#cVal").files[0]);
      const r = await api("/api/presentaciones/" + S.os, { method: "POST", body: fd, crudo: true });
      const nombre = decodeURIComponent((r.headers.get("Content-Disposition") || "").split("''")[1] || "convertido.xlsx");
      listo = { blob: await r.blob(), nombre };
      const sinN = +r.headers.get("X-Sin-MP-N") || 0, sin = decodeURIComponent(r.headers.get("X-Sin-MP") || "");
      $("#cRes").innerHTML = `<div class="aviso ok sinMargen" role="status">${ICO.ok}${miles(r.headers.get("X-Filas"))} filas convertidas → <b>${esc(nombre)}</b></div>
        ${galeno ? `<div class="aviso info">Coseguros descontados: ${pesos(r.headers.get("X-Coseguro-Total"))} en ${miles(r.headers.get("X-Coseguro-Filas"))} fila(s).</div>` : ""}
        ${swiss ? `<dl class="detalleFila">
          <div><dt>Total honorarios</dt><dd>${pesos(r.headers.get("X-Honorarios"))}</dd></div>
          <div><dt>Total coseguro</dt><dd>${pesos(r.headers.get("X-Coseguro-Total"))}</dd></div>
          <div><dt>Importe facturado (honorarios − coseguro)</dt><dd>${pesos(r.headers.get("X-Facturado"))}</dd></div>
          <div><dt>Importe gravado (${miles(r.headers.get("X-Con-Iva"))} filas con IVA 1)</dt><dd>${pesos(r.headers.get("X-Gravado"))}</dd></div>
          <div><dt>Importe exento</dt><dd>${pesos(r.headers.get("X-Exento"))}</dd></div>
          <div><dt>Importe IVA (10,5 % del gravado)</dt><dd>${pesos(r.headers.get("X-Iva-Total"))}</dd></div>
          <div><dt>Importe final (suma de la columna Total)</dt><dd><b>${pesos(r.headers.get("X-Total"))}</b></dd></div>
        </dl>` : ""}
        ${conVal && +r.headers.get("X-Sin-Cruce-N") ? `<div class="aviso">${miles(r.headers.get("X-Sin-Cruce-N"))} transacción(es) del export no están en el archivo validado (ej: ${esc(decodeURIComponent(r.headers.get("X-Sin-Cruce") || ""))}): en esas filas no se descontó coseguro. Subí el archivo validado de ese período y volvé a convertir.</div>` : ""}
        ${swiss && +r.headers.get("X-Excedidos-N") ? `<div class="aviso">En ${miles(r.headers.get("X-Excedidos-N"))} fila(s) el coseguro es mayor que el honorario, así que su Total queda negativo (se descuenta completo, igual que en el sistema de facturación): ${esc(decodeURIComponent(r.headers.get("X-Excedidos")))}.</div>` : ""}
        ${galeno && r.headers.get("X-Excedidos") ? `<div class="aviso mal">El coseguro supera al importe en: ${esc(decodeURIComponent(r.headers.get("X-Excedidos")))}. Esas filas quedaron en 0; revisalas.</div>` : ""}
        ${+r.headers.get("X-Sin-Esp-N") ? `<div class="aviso">${r.headers.get("X-Sin-Esp-N")} cuenta(s) sin especialidad en el padrón: ${esc(decodeURIComponent(r.headers.get("X-Sin-Esp") || ""))}. La columna Especialidad queda vacía en esas filas.</div>` : ""}
        ${sinN ? `<div class="aviso">${sinN} cuenta(s) sin matrícula (MP) en el padrón: ${esc(sin)}${sinN > 60 ? "…" : ""}. Cargalas en Padrón y volvé a convertir.</div>` : ""}`;
      $("#cDesc").disabled = false;
      $("#cDesc").textContent = `Descargar ${nombre}`;
    } catch (err) { fallo(err); }
    b.disabled = false; b.textContent = "Iniciar conversor";
  };
  $("#cDesc").onclick = () => { if (!listo) return; descargarBlob(listo.blob, listo.nombre); if (link) window.open(link, "_blank", "noopener"); };
  // ── SWISS MEDICAL: conversor para prestaciones manuales (sin coseguro; suma todos los conceptos)
  if (swiss) {
    $("#vista").insertAdjacentHTML("beforeend", `
      <div class="tarjeta bloque"><h3>Conversor de Swiss para prestaciones manuales</h3>
        <div class="fila">
          <label>Archivo «PrestacionesExport» de las prestaciones manuales<input type="file" id="mArch" accept=".xlsx,.xls,.csv"></label>
          <label>Período (MMAAAA)<input id="mPer" value="${periodoPorDefecto()}" maxlength="6" size="8"></label>
          <label>N° de factura (opcional)<input id="mFac" placeholder="0088-00000376" size="16"></label>
          <button class="btn primario" id="mIniciar">Iniciar conversor</button>
          <button class="btn ok" id="mDesc" disabled>Descargar archivo convertido</button>
        </div>
        <p class="suave">Al archivo de facturación se le agregan dos columnas: MP (matrícula del padrón) al lado de Matricula, y Total a continuación de IVA. El Total suma Honorario + 1er ayudante + 2do ayudante + gasto + aparatología; si la columna IVA vale 1 se le agrega el 10,5 %, y si vale 0 queda la suma sola. Acá no se descuenta coseguro.</p>
        <div id="mRes"></div>
      </div>`);
    let manual = null;
    const nombres = { Honorario: "Honorarios", "1er_ayudante": "1er ayudante", "2do_ayudante": "2do ayudante", gasto: "Gastos", aparatologia: "Aparatología" };
    $("#mIniciar").onclick = async () => {
      const a = $("#mArch").files[0]; if (!a) return toast("Elegí el archivo PrestacionesExport", true);
      const b = $("#mIniciar"); b.disabled = true; b.textContent = "Convirtiendo…";
      try {
        const fd = new FormData(); fd.append("periodo", $("#mPer").value); fd.append("factura", $("#mFac").value); fd.append("tipo", "manual"); fd.append("archivo", a);
        const r = await api("/api/presentaciones/SWISS", { method: "POST", body: fd, crudo: true });
        const nombre = decodeURIComponent((r.headers.get("Content-Disposition") || "").split("''")[1] || "convertido.xlsx");
        manual = { blob: await r.blob(), nombre };
        let conceptos = {}; try { conceptos = JSON.parse(decodeURIComponent(r.headers.get("X-Conceptos") || "{}")); } catch (e) { /* sin detalle */ }
        const sinN = +r.headers.get("X-Sin-MP-N") || 0, sin = decodeURIComponent(r.headers.get("X-Sin-MP") || "");
        $("#mRes").innerHTML = `<div class="aviso ok sinMargen" role="status">${ICO.ok}${miles(r.headers.get("X-Filas"))} filas convertidas → <b>${esc(nombre)}</b></div>
          <dl class="detalleFila">
            ${Object.entries(conceptos).map(([k, v]) => `<div><dt>${esc(nombres[k] || k)}</dt><dd>${pesos(v)}</dd></div>`).join("")}
            <div><dt>Importe facturado (suma de los conceptos)</dt><dd>${pesos(r.headers.get("X-Facturado"))}</dd></div>
            <div><dt>Importe gravado (${miles(r.headers.get("X-Con-Iva"))} filas con IVA 1)</dt><dd>${pesos(r.headers.get("X-Gravado"))}</dd></div>
            <div><dt>Importe exento</dt><dd>${pesos(r.headers.get("X-Exento"))}</dd></div>
            <div><dt>Importe IVA (10,5 % del gravado)</dt><dd>${pesos(r.headers.get("X-Iva-Total"))}</dd></div>
            <div><dt>Importe final (suma de la columna Total)</dt><dd><b>${pesos(r.headers.get("X-Total"))}</b></dd></div>
          </dl>
          ${sinN ? `<div class="aviso">${sinN} cuenta(s) sin matrícula (MP) en el padrón: ${esc(sin)}${sinN > 60 ? "…" : ""}. Cargalas en Padrón y volvé a convertir.</div>` : ""}`;
        $("#mDesc").disabled = false; $("#mDesc").textContent = `Descargar ${nombre}`;
      } catch (err) { fallo(err); }
      b.disabled = false; b.textContent = "Iniciar conversor";
    };
    $("#mDesc").onclick = () => { if (manual) descargarBlob(manual.blob, manual.nombre); };
  }
};

/* ───────────── Administración: auditoría, copias y usuarios ───────────── */

VISTAS.auditoria = async () => {
  $("#subtitulo").textContent = "Registro de todo lo que se hace en la aplicación. No se puede modificar ni borrar.";
  const F = S.filtros, lim = 500;
  const d = await api("/api/auditoria?" + qs({ q: F.q || "", usuario: F.usuario || "", accion: F.accion || "", desde: F.desde || "", hasta: F.hasta || "", limite: lim, inicio: S.pagina * lim }));
  const det = f => { if (!f.detalle) return ""; const t = f.detalle.length > 400 ? f.detalle.slice(0, 400) + "…" : f.detalle; return esc(t); };
  const pags = Math.max(1, Math.ceil(d.total / lim));
  $("#vista").innerHTML = `
    <div class="barra">
      <label>Desde<input type="date" id="aDesde" value="${esc(F.desde || "")}"></label>
      <label>Hasta<input type="date" id="aHasta" value="${esc(F.hasta || "")}"></label>
      <label>Usuario<select id="aUsu"><option value="">Todos</option>${d.usuarios.map(x => `<option ${x === F.usuario ? "selected" : ""}>${esc(x)}</option>`).join("")}</select></label>
      <label>Tipo<select id="aAcc"><option value="">Todos</option>${d.acciones.map(x => `<option ${x === F.accion ? "selected" : ""}>${esc(x)}</option>`).join("")}</select></label>
      <label>Buscar<input id="q" value="${esc(F.q || "")}" placeholder="Transacción, cuenta, archivo…"></label>
      <button class="btn" id="aAnt" ${S.pagina === 0 ? "disabled" : ""} aria-label="Página anterior">${ICO.izq}</button><span class="suave">${miles(d.total)} registros · pág. ${S.pagina + 1}/${pags}</span>
      <button class="btn" id="aSig" ${S.pagina >= pags - 1 ? "disabled" : ""} aria-label="Página siguiente">${ICO.der}</button><span class="sep"></span>
      <a class="btn" href="/api/auditoria/exportar?${qs({ q: F.q || "", usuario: F.usuario || "", accion: F.accion || "", desde: F.desde || "", hasta: F.hasta || "" })}">Exportar Excel</a>
    </div>
    ${tabla([{ k: "fecha", t: "Fecha" }, { k: "usuario", t: "Usuario" }, { k: "ip", t: "IP" }, { k: "accion", t: "Acción" }, { k: "os", t: "Obra social" },
      { k: "entidad_id", t: "Ref." }, { k: "detalle", t: "Detalle", f: f => `<div class="detalle">${det(f)}</div>` }], d.filas,
      { vacio: "Sin registros para ese filtro.", acciones: f => (["lineas.procesar", "lineas.modificar_masivo", "linea.modificar", "padron.alta", "padron.baja"].includes(f.accion) ? `<button class="btn mini peligro" data-deshproc="${f.id}" title="Deshacer esta acción">Deshacer</button>` : "") + (f.detalle ? `<button class="btn mini" data-ver="${f.id}">Ver</button>` : "") })}`;
  const recargar = () => VISTAS.auditoria().catch(fallo);
  [["aDesde", "desde"], ["aHasta", "hasta"], ["aUsu", "usuario"], ["aAcc", "accion"]].forEach(([id, k]) => $("#" + id).onchange = e => { F[k] = e.target.value; S.pagina = 0; recargar(); });
  $("#q").oninput = conDemora(e => { F.q = e.target.value; S.pagina = 0; VISTAS.auditoria().then(() => { const i = $("#q"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }).catch(fallo); });
  $("#aAnt").onclick = () => { S.pagina--; recargar(); };
  $("#aSig").onclick = () => { S.pagina++; recargar(); };
  $$("[data-deshproc]").forEach(b => b.onclick = async () => {
    const f = d.filas.find(x => x.id === +b.dataset.deshproc);
    let n = ""; try { n = JSON.parse(f.detalle).lineas.length; } catch (e) { /* sin detalle */ }
    const cuantas = n ? miles(n) + " línea(s)" : "Las líneas";
    const pregunta = f.accion === "lineas.procesar" ? `¿Deshacer este procesamiento? ${cuantas} de ${f.os} vuelven a Pre-facturación. Las que ya estén en un template o se hayan eliminado no se tocan.`
      : f.accion === "padron.alta" ? `Atención: esto ELIMINA a ese profesional del padrón de ${f.os}. No cambia ninguna línea. Para volver las líneas a como estaban, deshacé el registro «lineas.modificar_masivo» de esa modificación. ¿Eliminar al profesional del padrón?`
        : f.accion === "padron.baja" ? `¿Deshacer esta baja? Ese profesional vuelve al padrón de ${f.os} con los mismos datos. Las líneas no se modifican.`
        : `¿Deshacer esta modificación? ${n ? cuantas : "La línea"} de ${f.os} vuelve(n) a los datos que tenía(n) antes. Los datos que se hayan vuelto a cambiar después no se tocan.`;
    if (!await confirmar(pregunta, "Deshacer", "peligro")) return;
    try {
      const r = await api(`/api/auditoria/${f.id}/deshacer`, { method: "POST" });
      toast(r.tipo === "padron_baja" ? (r.devueltas ? "El profesional volvió al padrón" : "Ese profesional ya está en el padrón")
        : r.tipo === "padron" ? (r.devueltas ? "Profesional quitado del padrón" : "Ese profesional ya no está en el padrón")
        : r.tipo === "modificacion" ? `${miles(r.devueltas)} línea(s) volvieron a sus datos anteriores` + (r.omitidas ? ` · ${miles(r.omitidas)} sin cambios para deshacer` : "")
          : `${miles(r.devueltas)} línea(s) devueltas a Pre-facturación` + (r.omitidas ? ` · ${miles(r.omitidas)} ya no estaban en Facturación` : ""));
      recargar();
    } catch (err) { fallo(err); }
  });
  $$("[data-ver]").forEach(b => b.onclick = () => {
    const f = d.filas.find(x => x.id === +b.dataset.ver);
    let txt = f.detalle; try { txt = JSON.stringify(JSON.parse(f.detalle), null, 2); } catch (e) { /* texto plano */ }
    modal(`<h3>${esc(f.accion)} · ${esc(f.fecha)} · ${esc(f.usuario)}</h3><pre class="log">${esc(txt)}</pre><div class="pie"><button class="btn primario" data-cerrar>Cerrar</button></div>`);
  });
};

VISTAS.backups = async () => {
  const d = await api("/api/backups");
  $("#subtitulo").textContent = `Copia automática cada ${d.cada_horas} h; se conservan las últimas ${d.conservar}.`;
  const mb = n => (n / 1048576).toLocaleString("es-AR", { maximumFractionDigits: 2 }) + " MB";
  $("#vista").innerHTML = `
    <div class="aviso info">Las copias quedan en el mismo servidor. Descargá una periódicamente y guardala fuera del servidor (contiene datos personales: en un lugar con acceso restringido).</div>
    <div class="barra"><button class="btn primario" id="kCrear">Crear copia ahora</button></div>
    ${tabla([{ k: "nombre", t: "Copia" }, { k: "fecha", t: "Fecha" }, { k: "bytes", t: "Tamaño", num: true, f: f => mb(f.bytes) }], d.filas.map((f, i) => ({ ...f, id: i })),
      { vacio: "Todavía no hay copias de seguridad.", acciones: f => `<a class="btn mini primario" href="/api/backups/${encodeURIComponent(f.nombre)}">Descargar</a>` })}`;
  $("#kCrear").onclick = async () => {
    $("#kCrear").disabled = true;
    try { const r = await api("/api/backups", { method: "POST" }); toast("Copia creada: " + r.nombre); VISTAS.backups(); } catch (err) { fallo(err); $("#kCrear").disabled = false; }
  };
};

VISTAS.archivo = async () => {
  const d = await api("/api/archivo");
  $("#subtitulo").textContent = `El día ${d.dia} de cada mes se copian a un Excel y se quitan de la vista los datos del período ya presentado.`;
  const mb = n => (n / 1048576).toLocaleString("es-AR", { maximumFractionDigits: 2 }) + " MB";
  const pend = Object.entries(d.pendiente).filter(([, p]) => p.evweb || p.lineas);
  $("#vista").innerHTML = `
    <div class="aviso info">Se archivan los datos extraídos de EVWEB y las líneas ya emitidas en templates, del período ${esc(d.periodo)} y anteriores. Lo que sigue pendiente en Pre-facturación y Facturación no se toca. Antes de quitar nada se hace una copia de seguridad completa. Los archivos quedan en el servidor: descargalos y guardalos fuera.</div>
    <div class="tarjeta bloque"><h3>Archivar ahora</h3>
      <form id="fAr" class="fila">
        <label>Obra social<select name="os">${Object.keys(NOMBRES).map(o => `<option value="${o}">${NOMBRES[o]}</option>`).join("")}</select></label>
        <label>Hasta el período (MMAAAA)<input name="periodo" value="${esc(d.periodo)}" maxlength="6" size="8" required></label>
        <button class="btn primario">Archivar</button>
      </form>
      <p class="suave">${pend.length ? "Pendiente de archivar hasta " + esc(d.periodo) + ": " + pend.map(([o, p]) => `${o} (${miles(p.evweb)} filas de EVWEB, ${miles(p.lineas)} líneas emitidas)`).join(" · ") : "No hay nada pendiente de archivar hasta " + esc(d.periodo) + "."}</p>
    </div>
    ${tabla([{ k: "nombre", t: "Archivo" }, { k: "os", t: "Obra social" }, { k: "hasta_periodo", t: "Hasta período" }, { k: "fecha", t: "Archivado" },
      { k: "bytes", t: "Tamaño", num: true, f: f => mb(f.bytes) }], d.filas.map((f, i) => ({ ...f, id: i })),
      { vacio: "Todavía no hay archivos.", acciones: f => `<a class="btn mini primario" href="/api/archivo/${encodeURIComponent(f.nombre)}">Descargar</a>` })}`;
  $("#fAr").onsubmit = async e => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    if (!await confirmar(`¿Archivar los datos de ${f.os} hasta el período ${f.periodo}? Se copian a un Excel y se quitan de la vista.`, "Archivar")) return;
    try { const r = await api("/api/archivo", { json: f }); toast(`Archivado: ${miles(r.evweb)} filas de EVWEB y ${miles(r.lineas)} líneas`); VISTAS.archivo(); } catch (err) { fallo(err); }
  };
};

VISTAS.usuarios = async () => {
  $("#subtitulo").textContent = "Cada persona debe tener su propio usuario: la auditoría registra quién hizo cada cosa.";
  const { filas, modulos, modulos_rol } = await api("/api/usuarios");
  $("#vista").innerHTML = `<div class="barra"><button class="btn primario" id="uNuevo">+ Nuevo usuario</button></div>
    ${tabla([{ k: "usuario", t: "Usuario" }, { k: "nombre", t: "Nombre" }, { k: "rol", t: "Rol", f: f => esc(ROLES[f.rol] || f.rol) }, { k: "mail", t: "Mail" },
      { k: "modulos", t: "Módulos", f: f => f.rol === "admin" || f.modulos.length === modulos_rol[f.rol].length ? "Todos" + (f.rol === "atencion" ? " los de su rol" : "") : esc(f.modulos.map(m => modulos[m]).join(" · ")) },
      { k: "activo", t: "Estado", f: f => f.activo ? `<span class="et ok">Activo</span>` : `<span class="et mal">Inactivo</span>` },
      { k: "ultimo_ingreso", t: "Último ingreso" }, { k: "creado", t: "Creado" }], filas,
      { acciones: f => `<button class="btn mini ico-solo" data-ed="${f.id}" title="Editar" aria-label="Editar">${ICO_LAPIZ}</button>${f.usuario === S.me.usuario ? "" : ` <button class="btn mini peligro" data-del="${f.id}">Eliminar</button>`}` })}`;
  const form = f => {
    modal(`<h3>${f ? "Editar usuario " + esc(f.usuario) : "Nuevo usuario"}</h3><form id="fu"><div class="rejilla">
      ${f ? "" : `<label>Usuario<input name="usuario" required autocomplete="off"></label>`}
      <label>Nombre<input name="nombre" value="${esc(f ? f.nombre : "")}"></label>
      <label>Rol<select name="rol">${Object.entries(ROLES).filter(([k]) => k !== "admin").concat([["admin", ROLES.admin]]).map(([k, n]) => `<option value="${k}" ${f && f.rol === k ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label>Mail (para las alertas y avisos de tareas)<input name="mail" type="email" value="${esc(f ? f.mail || "" : "")}"></label>
      ${f ? `<label>Estado<select name="activo"><option value="1">Activo</option><option value="" ${f.activo ? "" : "selected"}>Inactivo</option></select></label>` : ""}
      <label>${f ? "Nueva contraseña (vacío = no cambiar)" : "Contraseña inicial"}<input name="clave" type="password" autocomplete="new-password" ${f ? "" : "required"}></label></div>
      <fieldset class="uMods"><legend>Módulos que ve</legend>${Object.entries(modulos).map(([k, n]) => `<label><input type="checkbox" name="mod" value="${k}" ${!f || f.modulos.includes(k) ? "checked" : ""}> ${esc(n)}</label>`).join("")}
        <p class="suave" id="uModNota"></p></fieldset>
      <p class="suave">Mínimo 10 caracteres con letras y números. La persona deberá cambiarla en su primer ingreso.</p>
      <p class="suave"><b>Operador de facturación:</b> trabaja la pre-facturación y solo consulta Atención al socio. <b>Operador de Atención al socio:</b> gestiona Atención al socio y no entra a la facturación. <b>Operador administrador:</b> mando medio; gestiona todos los módulos, asigna tareas en su área y también las recibe, sin acceso a usuarios, auditoría ni copias. <b>Administrador:</b> ve y gestiona todo.</p>
      <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Guardar</button></div></form>`);
    const fu = $("#fu"), cajas = $$("#fu [name=mod]");
    const segunRol = () => { const r = fu.rol.value; cajas.forEach(c => { const ok = modulos_rol[r].includes(c.value); c.disabled = r === "admin" || !ok; if (r === "admin") c.checked = true; else if (!ok) c.checked = false; });
      $("#uModNota").textContent = r === "admin" ? "El administrador ve siempre todos los módulos." : r === "supervisor" ? "Gestiona los módulos tildados y asigna tareas en su área (la de su persona vinculada en Seguimiento de tareas). No entra a Administración." : r === "atencion" ? "El operador de Atención al socio no entra a la facturación: solo se le pueden habilitar Atención al socio y Seguimiento de tareas." : "Destildá los módulos que esta persona no debe ver."; };
    fu.rol.onchange = () => { cajas.forEach(c => c.checked = true); segunRol(); }; segunRol();
    $("#fu").onsubmit = async e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target));
      delete d.mod; d.modulos = cajas.filter(c => c.checked && !c.disabled).map(c => c.value);
      if (f) d.activo = !!d.activo;
      try { await api(f ? "/api/usuarios/" + f.id : "/api/usuarios", { method: f ? "PUT" : "POST", json: d }); cerrarModal(); toast("Guardado"); VISTAS.usuarios(); } catch (err) { fallo(err); }
    };
  };
  $("#uNuevo").onclick = () => form(null);
  $$("[data-ed]").forEach(b => b.onclick = () => form(filas.find(f => f.id === +b.dataset.ed)));
  $$("[data-del]").forEach(b => b.onclick = async () => {
    const f = filas.find(x => x.id === +b.dataset.del);
    if (!await confirmar(`¿Eliminar el usuario ${f.usuario}${f.nombre ? " (" + f.nombre + ")" : ""}? No va a poder ingresar más. Lo que hizo queda en la auditoría.`, "Eliminar", "peligro")) return;
    try { await api("/api/usuarios/" + f.id, { method: "DELETE" }); toast("Usuario eliminado"); VISTAS.usuarios(); } catch (err) { fallo(err); }
  });
};

/* ───────────── Portal de Financiadores ───────────── */

VISTAS.financiadores = async () => {
  $("#subtitulo").textContent = "Datos de contacto y de presentación de cada obra social. Elegí la obra social y usá «Presentar».";
  const d = await api("/api/financiadores");
  const F = S.filtros;
  const etiqueta = { portal: "Portal", mail: "Mail", "portal y mail": "Portal y mail", manual: "Entrega manual" };
  const b = norm(F.q || "");
  const filas = d.filas.filter(f => (!F.mod || f.modalidad === F.mod || (F.mod === "-" && !f.modalidad))
    && (!b || norm(Object.values(f).filter(v => typeof v === "string").join(" ")).includes(b)));
  const host = u => { try { return new URL(u).host.replace(/^www\./, ""); } catch (e) { return u; } };
  const cols = [
    { k: "nombre", t: "Obra social", f: f => `<b>${esc(f.nombre)}</b>` },
    { k: "modalidad", t: "Presentación", f: f => f.modalidad ? `<span class="et ${f.modalidad === "manual" ? "" : "ok"}">${esc(etiqueta[f.modalidad])}</span>` : `<span class="et avi">sin definir</span>` },
    { k: "plazo", t: "Plazo máx." }, { k: "ref_principal", t: "Referente principal" }, { k: "ref_suplente", t: "Referente suplente" },
    { k: "ref_os", t: "Referente OS", f: f => esc([f.ref_os, f.ref_os2].filter(Boolean).join(" · ")) },
    { k: "mails", t: "Mails" }, { k: "telefono", t: "Teléfono" },
    { k: "url_portal", t: "Portal", f: f => f.url_portal ? `<a class="enlace" href="${esc(f.url_portal)}" target="_blank" rel="noopener noreferrer">${esc(host(f.url_portal))}</a>` : "" },
    { k: "usuario", t: "Usuario" },
    { k: "tiene_clave", t: "Contraseña", f: f => f.tiene_clave ? `<span class="suave">●●●●●● cargada</span>` : (f.url_portal ? `<span class="et avi">falta</span>` : "") },
    { k: "ultima", t: "Última presentación", f: f => f.ultima ? `${esc(f.ultima.numero || "")} · ${esc(f.ultima.periodo)} · ${esc(f.ultima.factura)} · ${pesos(f.ultima.importe)}<br><span class="suave">${esc(f.ultima.fecha)} · por ${esc(f.ultima.via)}</span>` : `<span class="suave">—</span>` },
  ];
  $("#vista").innerHTML = `
    <div class="barra">
      <label>Buscar<input id="q" value="${esc(F.q || "")}" placeholder="Obra social, referente, mail…"></label>
      <label>Presentación<select id="fMod"><option value="">Todas</option>${d.modalidades.map(m => `<option value="${m}" ${F.mod === m ? "selected" : ""}>${etiqueta[m]}</option>`).join("")}<option value="-" ${F.mod === "-" ? "selected" : ""}>Sin definir</option></select></label>
      <span class="suave">${miles(filas.length)} de ${miles(d.filas.length)} obras sociales</span><span class="sep"></span>
      <button class="btn" id="fNuevo">+ Agregar</button>
      <label class="btn">Importar Excel<input type="file" id="fArch" accept=".xlsx" class="oculto"></label>
      <a class="btn" href="/api/financiadores/exportar">Exportar Excel</a>
      <button class="btn" id="fHist">Presentaciones realizadas</button>
    </div>
    <p class="suave sinMargen">En los mails de presentación van siempre en copia: <b>${esc(d.cc || "nadie")}</b> <button class="btn mini" id="fCc">Cambiar</button></p>
    ${tabla(cols, filas, { vacio: d.filas.length ? "Ninguna obra social coincide con la búsqueda." : "Todavía no hay financiadores. Importá el Excel «Portal de OS» o agregalos a mano.",
      acciones: f => `<button class="btn mini primario" data-presentar="${f.id}">Presentar</button><button class="btn mini ico-solo" data-ed="${f.id}" title="Editar" aria-label="Editar">${ICO_LAPIZ}</button>` })}`;
  const recargar = () => VISTAS.financiadores().catch(fallo);
  $("#q").oninput = conDemora(e => { F.q = e.target.value; VISTAS.financiadores().then(() => { const i = $("#q"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }).catch(fallo); });
  $("#fMod").onchange = e => { F.mod = e.target.value; recargar(); };
  $("#fArch").onchange = async e => {
    const a = e.target.files[0]; if (!a) return;
    try { const r = await subir("/api/financiadores/importar", {}, a); toast(`${miles(r.nuevos)} obra(s) social(es) agregadas · ${miles(r.actualizados)} actualizadas · ${miles(r.con_clave)} con contraseña de portal`); recargar(); } catch (err) { fallo(err); }
  };
  const copiar = async (texto, que) => { try { await navigator.clipboard.writeText(texto); toast(que + " copiado"); } catch (e) { toast("No se pudo copiar: seleccioná el texto y copialo a mano", true); } };

  // ── copias por defecto de los mails de presentación
  $("#fCc").onclick = () => {
    modal(`<h3>Copias de los mails de presentación</h3><form id="fcc">
      <label>Direcciones que van siempre en copia (separadas por ;)<input name="cc" value="${esc(d.cc || "")}"></label>
      <p class="suave">Se proponen en cada presentación por mail; ahí mismo se pueden cambiar para ese envío.</p>
      <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Guardar</button></div></form>`);
    $("#fcc").onsubmit = async e => {
      e.preventDefault();
      try { await api("/api/financiadores/copias", { method: "PUT", json: { cc: new FormData(e.target).get("cc") } }); cerrarModal(); toast("Copias guardadas"); recargar(); } catch (err) { fallo(err); }
    };
  };

  // ── alta y edición
  const form = f => {
    const campos = [["nombre", "Obra social"], ["plazo", "Plazo máximo de presentación"], ["ref_principal", "Referente principal"], ["ref_suplente", "Referente suplente"],
      ["ref_os", "Referente en la OS"], ["ref_os2", "Otro referente en la OS"], ["mails", "Mails (separados por ;)"], ["telefono", "Teléfono"],
      ["url_portal", "Dirección del portal (https://…)"], ["usuario", "Usuario del portal"]];
    modal(`<h3>${f ? "Editar " + esc(f.nombre) : "Agregar obra social"}</h3><form id="ff" autocomplete="off"><div class="rejilla">
      ${campos.map(([k, t]) => `<label>${t}<input name="${k}" value="${esc(f ? f[k] || "" : "")}" autocomplete="off"></label>`).join("")}
      <label>Contraseña del portal ${f && f.tiene_clave ? "(vacío = no cambiarla)" : ""}<input name="clave" type="password" autocomplete="new-password"></label>
      <label>Cómo se presenta<select name="modalidad"><option value="">Sin definir</option>${d.modalidades.map(m => `<option value="${m}" ${f && f.modalidad === m ? "selected" : ""}>${etiqueta[m]}</option>`).join("")}</select></label>
      <label>Notas<input name="notas" value="${esc(f ? f.notas || "" : "")}"></label></div>
      <p class="suave">La contraseña del portal se guarda cifrada y no se muestra en el listado.</p>
      <div class="pie">${f ? `<button type="button" class="btn peligro" id="fBorrar">Eliminar</button>` : ""}<span class="sep"></span>
      <button type="button" class="btn" data-cerrar>Cancelar</button><button class="btn primario">Guardar</button></div></form>`);
    $("#ff").onsubmit = async e => {
      e.preventDefault();
      const datos = Object.fromEntries(new FormData(e.target));
      try { await api(f ? "/api/financiadores/" + f.id : "/api/financiadores", { method: f ? "PUT" : "POST", json: datos }); cerrarModal(); toast("Guardado"); recargar(); } catch (err) { fallo(err); }
    };
    if (f) $("#fBorrar").onclick = async () => {
      if (!await confirmar(`¿Eliminar ${f.nombre} del Portal de Financiadores? Las presentaciones ya registradas se conservan.`, "Eliminar", "peligro")) return;
      try { await api("/api/financiadores/" + f.id, { method: "DELETE" }); cerrarModal(); recargar(); } catch (err) { fallo(err); }
    };
  };
  $("#fNuevo").onclick = () => form(null);
  $$("[data-ed]").forEach(x => x.onclick = () => form(d.filas.find(f => f.id === +x.dataset.ed)));

  // ── vista previa de la presentación. El número y el registro se generan recién cuando se abre
  //    el correo o el portal (confirmar): hasta ahí no queda nada guardado.
  const confirmarPresentacion = async (f, datos) => {
    const r = await api(`/api/financiadores/${f.id}/presentar`, { json: { ...datos, confirmar: true } });
    toast(`Presentación ${r.numero} registrada`);
    VISTAS.financiadores().catch(fallo);
    return r;
  };
  const mostrarPortal = (f, datos, r) => {
    modal(`<h3>Presentación por portal · ${esc(r.nombre)}</h3>
      <p id="pEstado">Período ${esc(r.periodo)}, factura ${esc(r.factura)} por ${pesos(r.importe)}. <b>Todavía no está registrada</b>: el número de presentación se genera al tocar «Abrir el portal».</p>
      <dl class="detalleFila">
        <div><dt>Portal</dt><dd>${esc(r.url)}</dd></div>
        <div><dt>Usuario</dt><dd><code id="pUsu">${esc(r.usuario || "—")}</code> ${r.usuario ? `<button class="btn mini ico-solo" id="cUsu" title="Copiar" aria-label="Copiar">${ICO_COPIAR}</button>` : ""}</dd></div>
        <div><dt>Contraseña</dt><dd>${r.clave ? `<code id="pCla">●●●●●●●●</code> <button class="btn mini" id="vCla">Mostrar</button> <button class="btn mini ico-solo" id="cCla" title="Copiar" aria-label="Copiar">${ICO_COPIAR}</button>` : `<span class="et avi">no está cargada</span>`}</dd></div>
        ${r.link ? `<div><dt>Documentación</dt><dd><a class="enlace" href="${esc(r.link)}" target="_blank" rel="noopener noreferrer">${esc(r.link)}</a> <button class="btn mini ico-solo" id="cLink" title="Copiar" aria-label="Copiar">${ICO_COPIAR}</button></dd></div>` : ""}
      </dl>
      <p class="suave">Al abrir el portal se copia el usuario; pegalo y después copiá la contraseña con su botón. Por seguridad del navegador, la aplicación no puede escribir dentro de la página de la obra social.</p>
      <div class="pie"><button class="btn" data-cerrar>Cerrar</button><button class="btn primario" id="pAbrir">Abrir el portal</button></div>`);
    if ($("#cUsu")) $("#cUsu").onclick = () => copiar(r.usuario, "Usuario");
    if ($("#cCla")) { $("#cCla").onclick = () => copiar(r.clave, "Contraseña"); $("#vCla").onclick = () => { const c = $("#pCla"), ver = c.textContent.startsWith("●"); c.textContent = ver ? r.clave : "●●●●●●●●"; $("#vCla").textContent = ver ? "Ocultar" : "Mostrar"; }; }
    if ($("#cLink")) $("#cLink").onclick = () => copiar(r.link, "Link");
    let hecha = null;
    $("#pAbrir").onclick = async () => {
      const ventana = window.open("about:blank", "_blank");      // se abre ya, dentro del clic, para que el navegador no la bloquee
      try {
        if (!hecha) hecha = await confirmarPresentacion(f, datos);
        $("#pEstado").innerHTML = `Presentación <b>${esc(hecha.numero)}</b> registrada: período ${esc(r.periodo)}, factura ${esc(r.factura)} por ${pesos(r.importe)}.`;
        $("#pAbrir").textContent = "Volver a abrir el portal";
        if (r.usuario) copiar(r.usuario, "Usuario");
        if (ventana) { ventana.opener = null; ventana.location.href = r.url; } else window.open(r.url, "_blank", "noopener");
      } catch (err) { if (ventana) ventana.close(); fallo(err); }
    };
  };
  const mostrarMail = (f, datos, r) => {
    modal(`<h3>Presentación por mail · ${esc(r.nombre)}</h3>
      <p id="mEstado">Período ${esc(r.periodo)}, factura ${esc(r.factura)} por ${pesos(r.importe)}. <b>Todavía no está registrada</b>: el número de presentación se genera al tocar «Abrir en el correo» y se agrega al pie del mensaje.</p>
      <dl class="detalleFila">
        <div><dt>Para</dt><dd>${esc(r.para)}</dd></div>
        <div><dt>Con copia</dt><dd>${esc(r.cc || "—")}</dd></div>
        <div><dt>Asunto</dt><dd>${esc(r.asunto)}</dd></div>
      </dl>
      <pre class="log" id="mCuerpo">${esc(r.cuerpo)}</pre>
      <p class="suave">«Abrir en el correo» crea el mensaje con destinatarios, copias, asunto y texto ya completos. Los adjuntos (la factura y el detalle de prestaciones) hay que agregarlos en el correo: un enlace no puede adjuntar archivos.</p>
      <div class="pie"><button class="btn" data-cerrar>Cerrar</button><button class="btn" id="mCopiar" disabled>Copiar el texto</button><button class="btn primario" id="mAbrir">Abrir en el correo</button></div>`);
    let hecha = null;
    $("#mAbrir").onclick = async () => {
      try {
        if (!hecha) hecha = await confirmarPresentacion(f, datos);
        $("#mEstado").innerHTML = `Presentación <b>${esc(hecha.numero)}</b> registrada: período ${esc(r.periodo)}, factura ${esc(r.factura)} por ${pesos(r.importe)}.`;
        $("#mCuerpo").textContent = hecha.cuerpo;
        $("#mCopiar").disabled = false; $("#mAbrir").textContent = "Volver a abrir el correo";
        window.location.href = hecha.mailto;
      } catch (err) { fallo(err); }
    };
    $("#mCopiar").onclick = () => hecha && copiar(`Para: ${hecha.para}\nCC: ${hecha.cc}\nAsunto: ${hecha.asunto}\n\n${hecha.cuerpo}`, "Texto del mail");
  };

  // ── presentar
  const presentar = f => {
    const porPortal = f.url_portal && (f.modalidad === "portal" || f.modalidad === "portal y mail" || !f.modalidad);
    const porMail = f.mails && (f.modalidad === "mail" || f.modalidad === "portal y mail" || !f.modalidad || f.modalidad === "manual");
    modal(`<h3>Presentar · ${esc(f.nombre)}</h3>
      <dl class="detalleFila">
        <div><dt>Presentación</dt><dd>${f.modalidad ? esc(etiqueta[f.modalidad]) : "sin definir"}</dd></div>
        <div><dt>Plazo máximo</dt><dd>${esc(f.plazo || "—")}</dd></div>
        <div><dt>Referente</dt><dd>${esc(f.ref_principal || "—")}${f.ref_suplente ? " · suplente: " + esc(f.ref_suplente) : ""}</dd></div>
      </dl>
      <form id="fpz"><div class="rejilla">
        <label>Período (MMAAAA)<input name="periodo" value="${esc(F.per || "")}" maxlength="6" required pattern="(0[1-9]|1[0-2])[0-9]{4}" placeholder="102026"></label>
        <label>N° de factura<input name="factura" required placeholder="0088-00000369"></label>
        <label>Importe total de la factura<input name="importe" required inputmode="decimal" placeholder="745567993,39"></label>
        <label>Link de la documentación<input name="link" type="url" placeholder="https://…"></label>
        ${porMail ? `<label>Con copia a (mail)<input name="cc" value="${esc(d.cc || "")}"></label>` : ""}</div>
        ${!porPortal && !porMail ? `<div class="aviso mal sinMargen">Esta obra social no tiene portal ni mails cargados. Completalos con «Editar».</div>` : ""}
        <p class="suave">Este paso solo prepara la presentación. Se registra y se le asigna número cuando abrís el correo o el portal.</p>
        <div class="pie"><button type="button" class="btn" data-cerrar>Cancelar</button>
          ${porMail ? `<button class="btn ${porPortal ? "" : "primario"}" data-via="mail">Presentar por mail</button>` : ""}
          ${porPortal ? `<button class="btn primario" data-via="portal">Presentar por portal</button>` : ""}</div></form>`);
    $("#fpz").onsubmit = async e => {
      e.preventDefault();
      const datos = Object.fromEntries(new FormData(e.target));
      datos.via = (e.submitter && e.submitter.dataset.via) || (porPortal ? "portal" : "mail");
      F.per = datos.periodo;
      try {
        const r = await api(`/api/financiadores/${f.id}/presentar`, { json: datos });      // vista previa: no registra
        (r.via === "portal" ? mostrarPortal : mostrarMail)(f, datos, r);
      } catch (err) { fallo(err); }
    };
  };
  $$("[data-presentar]").forEach(x => x.onclick = () => presentar(d.filas.find(f => f.id === +x.dataset.presentar)));

  // ── historial (un administrador puede borrar presentaciones, por ejemplo las de prueba)
  const historial = async () => {
    try {
      const h = await api("/api/financiadores/entregas"), admin = S.me.rol === "admin";
      modal(`<h3>Presentaciones realizadas</h3>
        ${tabla([{ k: "numero", t: "N° presentación", f: x => `<b>${esc(x.numero || "")}</b>` }, { k: "fecha", t: "Fecha" }, { k: "nombre", t: "Obra social" }, { k: "periodo", t: "Período" }, { k: "factura", t: "Factura" },
          { k: "importe", t: "Importe", num: true, f: x => pesos(x.importe) }, { k: "via", t: "Por" },
          { k: "link", t: "Documentación", f: x => x.link ? `<a class="enlace" href="${esc(x.link)}" target="_blank" rel="noopener noreferrer">abrir</a>` : "" },
          { k: "usuario", t: "Usuario" }], h.filas, { vacio: "Todavía no se registró ninguna presentación.",
          acciones: admin ? x => `<button class="btn mini ico-solo peligro" data-borrar="${x.id}" title="Eliminar" aria-label="Eliminar">${ICO_TACHO}</button>` : null })}
        <div class="pie">${admin && h.filas.length ? `<button class="btn peligro" id="hTodas">Eliminar todas</button><span class="sep"></span>` : ""}<button class="btn primario" data-cerrar>Cerrar</button></div>`);
      $$("[data-borrar]").forEach(x => x.onclick = async () => {
        const e = h.filas.find(y => y.id === +x.dataset.borrar);
        if (!await confirmar(`¿Eliminar la presentación ${e.numero} de ${e.nombre}?`, "Eliminar", "peligro")) return historial();
        try { await api("/api/financiadores/entregas?id=" + e.id, { method: "DELETE" }); toast("Presentación eliminada"); await VISTAS.financiadores(); historial(); } catch (err) { fallo(err); }
      });
      if ($("#hTodas")) $("#hTodas").onclick = async () => {
        if (!await confirmar(`¿Eliminar las ${miles(h.filas.length)} presentaciones registradas? La numeración vuelve a empezar en P-000001. Queda anotado en la auditoría.`, "Eliminar todas", "peligro")) return historial();
        try { const r = await api("/api/financiadores/entregas", { method: "DELETE" }); toast(`${miles(r.eliminadas)} presentación(es) eliminadas`); VISTAS.financiadores().catch(fallo); } catch (err) { fallo(err); }
      };
    } catch (err) { fallo(err); }
  };
  $("#fHist").onclick = historial;
};


iniciar();

/* Versión en pantalla. Si el servidor se actualizó mientras la página estaba abierta, la página sigue con el código viejo: se avisa para recargar. */
let VERSION_PAGINA = null;
function verVersion() {
  fetch("/api/health").then(r => r.json()).then(j => {
    if (!j.version || !$("#version")) return;
    if (!VERSION_PAGINA) { VERSION_PAGINA = j.version; $("#version").textContent = "Versión " + j.version; return; }
    if (j.version === VERSION_PAGINA) return;
    $("#version").innerHTML = `Hay una versión nueva (${esc(j.version)}) · <button class="btn mini primario" id="recargarVersion">Actualizar la página</button>`;
    $("#version").classList.add("nueva");
    $("#recargarVersion").onclick = () => location.reload();
  }).catch(() => {});
}
setInterval(verVersion, 120000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) verVersion(); });


/* ───────────── capturas: pegar (Ctrl+V) o arrastrar un archivo a cualquier campo de adjuntos ───────────── */
(() => {
  const acepta = (inp, archivo) => { const ext = "." + archivo.name.split(".").pop().toLowerCase(), lista = (inp.accept || "").toLowerCase().split(",").map(x => x.trim()).filter(Boolean); return !lista.length || lista.includes(ext); };
  const visibles = () => $$("input[type=file]").filter(i => !i.disabled && i.closest("label, form, div") && i.getClientRects().length + (i.closest("label") ? i.closest("label").getClientRects().length : 0) > 0);
  const destino = (archivo, cerca) => {
    const cand = visibles().filter(i => acepta(i, archivo));
    const enModal = cand.filter(i => i.closest("#modal, .modal, dialog"));
    const lista = enModal.length ? enModal : cand;
    return (cerca && lista.find(i => i === cerca || (i.closest("label") && i.closest("label").contains(cerca)))) || lista.find(i => document.activeElement && i.form && i.form.contains(document.activeElement)) || lista[0];
  };
  const poner = (inp, archivos) => {
    const dt = new DataTransfer();
    if (inp.multiple) [...inp.files].forEach(f => dt.items.add(f));
    archivos.slice(0, inp.multiple ? 10 : 1).forEach(f => dt.items.add(f));
    inp.files = dt.files; inp.dispatchEvent(new Event("change", { bubbles: true })); inp.dispatchEvent(new Event("input", { bubbles: true }));
    toast(archivos.length === 1 ? `Se adjuntó «${archivos[0].name}»` : `Se adjuntaron ${archivos.length} archivos`);
  };
  document.addEventListener("paste", e => {
    const items = [...((e.clipboardData && e.clipboardData.items) || [])].filter(i => i.kind === "file");
    if (!items.length) return;
    const hora = new Date().toTimeString().slice(0, 8).replace(/:/g, "");
    const archivos = items.map(i => i.getAsFile()).filter(Boolean).map(f => /^image\.(png|jpe?g)$/i.test(f.name) || !f.name ? new File([f], `captura-${hora}.${f.type === "image/jpeg" ? "jpg" : "png"}`, { type: f.type }) : f);
    const inp = archivos.length && destino(archivos[0]);
    if (!inp) return;
    e.preventDefault(); poner(inp, archivos.filter(f => acepta(inp, f)));
  });
  document.addEventListener("dragover", e => { if (e.dataTransfer && [...e.dataTransfer.types].includes("Files") && visibles().length) e.preventDefault(); });
  document.addEventListener("drop", e => {
    const archivos = [...((e.dataTransfer && e.dataTransfer.files) || [])];
    if (!archivos.length || e.target.matches("input[type=file]")) return;
    const inp = destino(archivos[0], e.target);
    if (!inp) return;
    e.preventDefault(); const ok = archivos.filter(f => acepta(inp, f));
    if (!ok.length) return toast("Ese tipo de archivo no se admite acá.", true);
    poner(inp, ok);
  });
  // Ayuda visible al lado de cada campo de adjuntos que admite imágenes.
  new MutationObserver(() => $$("input[type=file]").forEach(i => { if (i.dataset.pega || !/png|jpe?g/i.test(i.accept || "") || i.classList.contains("oculto")) return; i.dataset.pega = "1";
    const s = document.createElement("small"); s.className = "suave pegaAyuda"; s.textContent = "También podés pegar una captura con Ctrl+V o arrastrar el archivo acá."; i.insertAdjacentElement("afterend", s); })).observe(document.body, { childList: true, subtree: true });
})();
