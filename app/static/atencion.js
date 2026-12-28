"use strict";
/* Atención al socio. Usa los ayudantes de app.js; todo texto de datos pasa por esc().
   El servidor decide quién puede cargar o modificar: acá solo se ocultan los botones. */

const AS_SECCIONES = [["as_panel", "Panel"], ["as_tickets", "Consultas y reclamos"], ["as_otras", "Otras gestiones"], ["as_padron", "Padrón de profesionales"],
  ["as_config", "Configuración"], ["as_auditoria", "Auditoría"]];
const asVisibles = () => AS_SECCIONES.filter(([id]) => id === "as_config" ? S.me.atencion_gestiona : id === "as_auditoria" ? S.me.rol === "admin" : true);
const AS = { bases: null, orden: { k: "inicio", asc: false }, sub: "avisos" };
const asPuede = () => !!(S.me && S.me.atencion_gestiona);
const AS_DEF = {
  Consulta: "Consulta: pedido de información u orientación. No implica una disconformidad.",
  Reclamo: "Reclamo: disconformidad con un servicio o una gestión, que requiere una solución.",
};
const AS_MAX = 5 * 1024 * 1024;
const ICO_CLIP = `<svg class="ico" viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 7.5 8 12.5a3 3 0 0 1-4.3-4.3l5.6-5.5a2 2 0 0 1 2.9 2.8L6.7 11a1 1 0 0 1-1.5-1.4L10 4.9"/></svg>`;

const asDur = seg => {
  seg = Math.max(0, Math.round(seg || 0));
  const d = Math.floor(seg / 86400), h = Math.floor(seg % 86400 / 3600), m = Math.floor(seg % 3600 / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
};
const asFecha = s => s ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)}${s.length > 10 ? " " + s.slice(11, 16) : ""}` : "";
const asEstado = t => t.estatus === "Cerrado" ? `<span class="et ok">Cerrado</span>`
  : `<span class="et info">${esc(t.estatus)}</span>` + (t.vencido ? ` <span class="et mal">Vencido</span>` : t.por_vencer ? ` <span class="et avi">Por vencer</span>` : "");
const asEstrellas = (n, grande) => `<span class="asEstr${grande ? " grande" : ""}" role="img" aria-label="${n ? Number(n).toFixed(1).replace(".", ",") + " de 5" : "sin respuestas"}">`
  + [1, 2, 3, 4, 5].map(i => `<i class="${n && i <= Math.round(n) ? "si" : ""}">★</i>`).join("") + `</span>`;
const asSoloLectura = () => asPuede() ? "" : `<div class="aviso info">Tu usuario es de consulta en esta sección: podés ver todo, pero solo el operador de Atención al socio puede cargar o modificar.</div>`;
const asBases = async () => (AS.bases = await api("/api/atencion/bases"));
const asSinBase = () => AS.bases.profesionales.length ? "" : `<div class="aviso">Todavía no se importó la base de profesionales. ${asPuede() ? "Importala desde Configuración para poder cargar gestiones." : "Pedile al operador de Atención al socio que la importe."}</div>`;
const asListaProf = () => `<datalist id="asProfs">${AS.bases.profesionales.map(p => `<option value="${esc(p.cuenta + " · " + p.nombre)}"></option>`).join("")}</datalist>`;
const asProf = v => { const c = String(v || "").split(" · ")[0].trim().toUpperCase(); return AS.bases.profesionales.find(p => p.cuenta.toUpperCase() === c) || null; };
const asOpc = (lista, sel, vacio) => (vacio !== undefined ? `<option value="">${esc(vacio)}</option>` : "") + lista.map(x => `<option ${x === sel ? "selected" : ""}>${esc(x)}</option>`).join("");
const asRecargar = () => VISTAS[S.sec]().catch(fallo);
const asEnvio = (form, fn) => form.onsubmit = async e => {
  e.preventDefault();
  const b = form.querySelector("button.primario, button.ok");
  if (b) b.disabled = true;
  try { await fn(Object.fromEntries(new FormData(form))); } catch (err) { $("#asErr") ? $("#asErr").textContent = err.message : fallo(err); }
  if (b) b.disabled = false;
};
const AS_PIE = (texto, volver) => `<p id="asErr" class="error" role="alert"></p><div class="pie"><button type="button" class="btn" ${volver ? `id="asVolver"` : "data-cerrar"}>${volver ? "Volver al ticket" : "Cancelar"}</button><button class="btn primario">${texto}</button></div>`;

/* ───────────── Panel ───────────── */

const asOracion = t => { t = String(t || "").toLowerCase(); return t.charAt(0).toUpperCase() + t.slice(1); };
const asIso = d => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
function asRango(per) {
  const hoy = new Date();
  if (per.modo === "fechas" && per.desde && per.hasta) return { desde: per.desde, hasta: per.hasta };
  if (per.modo === "tres") return { desde: asIso(new Date(hoy.getFullYear(), hoy.getMonth() - 2, 1)), hasta: asIso(hoy) };
  return { desde: asIso(new Date(hoy.getFullYear(), hoy.getMonth(), 1)), hasta: asIso(hoy) };
}

// Evolución de los ingresos en el período: una línea, de consultas o de reclamos. Sin estilos en línea (CSP): todo va como atributos del SVG.
function asEvolucion(p, serie) {
  const pts = p.evolucion.puntos, vals = pts.map(x => x[serie]), total = vals.reduce((a, b) => a + b, 0);
  const tope = Math.max(1, ...vals), W = 680, H = 260, L = 22, Rm = 22, T = 34, Bm = 34;
  const x = i => pts.length > 1 ? L + i * (W - L - Rm) / (pts.length - 1) : (L + W - Rm) / 2, y = v => T + (1 - v / tope) * (H - T - Bm);
  const cada = pts.length > 16 ? 5 : 1, paso = p.evolucion.paso === "dia" ? "día por día" : "mes por mes";
  // Curva suave que no baja del cero ni pasa por encima de los valores: cada tramo sale y llega en horizontal.
  const curva = vals.map((v, i) => i ? `C${((x(i - 1) + x(i)) / 2).toFixed(1)},${y(vals[i - 1]).toFixed(1)} ${((x(i - 1) + x(i)) / 2).toFixed(1)},${y(v).toFixed(1)} ${x(i).toFixed(1)},${y(v).toFixed(1)}` : `M${x(0).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const pico = vals.indexOf(Math.max(...vals)), rotula = i => pts.length <= 12 || (i === pico && vals[i] > 0) || i === pts.length - 1;
  const nombre = serie === "consultas" ? "Consultas" : "Reclamos";
  modal(`<div class="asCab"><h3>Evolución de los ingresos</h3></div>
    <p class="suave">Del ${asFecha(p.desde)} al ${asFecha(p.hasta)}, ${paso}. ${nombre} ingresad${serie === "consultas" ? "as" : "os"} en el período: <b>${miles(total)}</b>.</p>
    <div class="asPer" role="group" aria-label="Serie">${[["consultas", "Consultas"], ["reclamos", "Reclamos"]].map(([k, t]) => `<button data-serie="${k}" class="${serie === k ? "on" : ""}" aria-pressed="${serie === k}">${t}</button>`).join("")}</div>
    <svg class="asLinea ${serie}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${nombre} ${paso}: ${pts.map((q, i) => q.rotulo + " " + vals[i]).join(", ")}">
      <line class="base" x1="${L - 8}" x2="${W - Rm + 8}" y1="${y(0)}" y2="${y(0)}"/>
      ${pts.map((q, i) => i % cada === 0 || i === pts.length - 1 ? `<text class="eje" x="${x(i).toFixed(1)}" y="${H - 10}" text-anchor="middle">${esc(q.rotulo)}</text>` : "").join("")}
      ${pts.length > 1 ? `<path class="relleno" d="${curva} L${x(pts.length - 1).toFixed(1)},${y(0)} L${x(0).toFixed(1)},${y(0)} Z"/><path class="traza" d="${curva}"/>` : ""}
      ${vals.map((v, i) => rotula(i) ? `<circle class="punto" cx="${x(i).toFixed(1)}" cy="${y(v).toFixed(1)}" r="4"/><text class="valor" x="${x(i).toFixed(1)}" y="${(y(v) - 11).toFixed(1)}" text-anchor="middle">${miles(v)}</text>` : "").join("")}
      <g id="evoMarca" class="oculto"><line class="cursor" y1="${T - 12}" y2="${H - Bm}" x1="0" x2="0"/><circle class="foco" r="6" cx="0" cy="0"/><rect class="globo" width="132" height="40" rx="6" x="0" y="0"/><text class="g1" x="0" y="0"></text><text class="g2" x="0" y="0"></text></g>
      <rect id="evoZona" class="zona" x="${L - 10}" y="0" width="${W - L - Rm + 20}" height="${H - Bm}"/>
    </svg>
    <div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`);
  $$("[data-serie]").forEach(b => b.onclick = () => asEvolucion(p, b.dataset.serie));
  const svg = $(".asLinea"), m = $("#evoMarca"), pone = (el, at) => Object.entries(at).forEach(([k, v]) => el.setAttribute(k, v));
  $("#evoZona").onmousemove = e => {
    const c = svg.getBoundingClientRect(), px = (e.clientX - c.left) / c.width * W;
    const i = Math.max(0, Math.min(pts.length - 1, Math.round(pts.length > 1 ? (px - L) / ((W - L - Rm) / (pts.length - 1)) : 0)));
    const cx = x(i), cy = y(vals[i]), gx = Math.min(W - Rm - 132, Math.max(L, cx + 10)), gy = cy - 56 < 2 ? cy + 14 : cy - 56;
    m.classList.remove("oculto");
    pone(m.querySelector(".cursor"), { x1: cx, x2: cx }); pone(m.querySelector(".foco"), { cx, cy }); pone(m.querySelector(".globo"), { x: gx, y: gy });
    pone(m.querySelector(".g1"), { x: gx + 10, y: gy + 16 }); pone(m.querySelector(".g2"), { x: gx + 10, y: gy + 32 });
    m.querySelector(".g1").textContent = p.evolucion.paso === "dia" ? `Día ${pts[i].rotulo}` : pts[i].rotulo; m.querySelector(".g2").textContent = `${miles(vals[i])} ${nombre.toLowerCase()}`;
  };
  $("#evoZona").onmouseleave = () => m.classList.add("oculto");
}

VISTAS.as_panel = async () => {
  $("#subtitulo").textContent = "Indicadores de consultas y reclamos. Los plazos corren en días hábiles: alerta al día, vencimiento a los dos días.";
  const per = AS.per = AS.per || { modo: "mes", desde: "", hasta: "" }, rango = asRango(per);
  const p = await api("/api/atencion/panel?" + qs(rango));
  const tile = (rot, val, pie, clase = "") => `<div class="asTile ${clase}"><span>${esc(rot)}</span><b>${val}</b><small>${esc(pie)}</small></div>`;
  const caja = (tit, cuerpo) => `<div class="tarjeta"><h3>${esc(tit)}</h3>${cuerpo}</div>`;
  const mini = (cab, filas, vacio) => filas.length ? `<table class="asMini"><thead><tr>${cab.map(c => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${filas.join("")}</tbody></table>` : `<p class="suave">${esc(vacio)}</p>`;
  const filaT = t => `<tr data-ticket="${t.id}" tabindex="0"><td><b>${esc(t.numero)}</b></td><td>${esc(t.profesional)}<small>${esc(t.categoria)}</small></td><td>${asEstado(t)}</td><td class="num">${asDur(t.tardanza_seg)}</td></tr>`;
  const s = p.satisfaccion, maxN = Math.max(1, ...Object.values(s.por_nota));
  // Barras apiladas: consultas + reclamos por grupo. Sin estilos en línea (CSP): las medidas van como atributos del SVG.
  const barras = (tit, filas, oracion) => {
    const tope = Math.max(1, ...filas.map(f => f.consultas + f.reclamos)), pc = n => (n / tope * 100).toFixed(2);
    const nom = f => oracion && !f.otras ? asOracion(f.nombre) : f.nombre;
    return `<div class="tarjeta asGraf"><h3>${esc(tit)}</h3>${!filas.length ? `<p class="suave">No ingresaron tickets en el período.</p>` : `
      <div class="asLey"><span><i class="sC"></i>Consultas</span><span><i class="sR"></i>Reclamos</span></div>
      <div class="asBarras" role="table" aria-label="${esc(tit)}">
        ${filas.map(f => `<div role="row" class="${f.otras ? "otras" : ""}" title="${esc(nom(f))}: ${miles(f.consultas)} consultas y ${miles(f.reclamos)} reclamos">
          <span role="rowheader">${esc(nom(f))}</span>
          <svg height="6" aria-hidden="true">${f.consultas ? `<rect class="sC" x="0" y="0" height="6" rx="3" width="${pc(f.consultas)}%"/>` : ""}${f.reclamos ? `<rect class="sR" x="${pc(f.consultas)}%" y="0" height="6" rx="3" width="${pc(f.reclamos)}%"/>` : ""}${f.consultas && f.reclamos ? `<rect class="corte" x="${pc(f.consultas)}%" y="0" height="6" width="2"/>` : ""}</svg>
          <b class="num" role="cell">${miles(f.consultas + f.reclamos)}</b></div>`).join("")}
      </div>`}</div>`;
  };
  const tipoNov = n => n.tipo === "Reclamo" ? "su reclamo" : "su consulta";
  $("#vista").innerHTML = `${asSoloLectura()}
    <div class="asPer" role="group" aria-label="Período">
      ${[["mes", "Este mes"], ["tres", "Últimos 3 meses"], ["fechas", "Elegir fechas"]].map(([k, t]) => `<button data-per="${k}" class="${per.modo === k ? "on" : ""}" aria-pressed="${per.modo === k}">${t}</button>`).join("")}
      ${per.modo === "fechas" ? `<form id="fPer"><input type="date" name="desde" value="${esc(rango.desde)}" aria-label="Desde" required><span>al</span><input type="date" name="hasta" value="${esc(rango.hasta)}" aria-label="Hasta" required><button class="btn">Aplicar</button></form>` : ""}
      <span class="suave">Ingresos, gráficos y satisfacción del ${asFecha(p.desde)} al ${asFecha(p.hasta)}</span></div>
    ${p.novedades.length ? `<div class="tarjeta bloque asNov"><h3>Novedades <span class="et avi">${p.novedades.length}</span></h3>
      <ul>${p.novedades.map(n => `<li><button data-ticket="${n.ticket_id}"><b>Novedades sobre ${tipoNov(n)} N° ${esc(n.numero)}</b>
        <span>${esc(n.persona)} respondió el ${asFecha(n.fecha)} · ${esc(n.profesional)}</span><em>${esc(n.texto)}</em></button></li>`).join("")}</ul></div>` : ""}
    <div class="asHero">
      <div class="tarjeta"><h3>Tickets abiertos <small>hoy</small></h3><div class="asGr">${miles(p.abiertos)}</div>
        <div class="asSub"><span class="${p.vencidos ? "mal" : ""}"><b>${miles(p.vencidos)}</b>vencidos</span><span class="${p.por_vencer ? "avi" : ""}"><b>${miles(p.por_vencer)}</b>por vencer</span>
          <span><b>${miles(p.novedades.length)}</b>con novedades</span><span><b>${p.abiertos ? asDur(p.mora_seg) : "—"}</b>mora promedio</span></div></div>
      <div class="tarjeta asClic" id="asIng" role="button" tabindex="0" title="Ver la evolución de los ingresos"><h3>Ingresos <small>del período</small></h3>
        <div class="asSub"><span><b>${miles(p.consultas)}</b>consultas</span><span><b>${miles(p.reclamos)}</b>reclamos</span><span><b>${miles(p.devoluciones)}</b>devoluciones</span></div>
        <p class="suave">Tiempo medio de respuesta: <b>${p.cerrados ? asDur(p.respuesta_seg) : "—"}</b> · ${miles(p.cerrados)} cerrados</p>
        <p class="suave">Área más consultada: <b>${p.area_top ? esc(p.area_top.area) : "—"}</b>${p.area_top ? ` · ${miles(p.area_top.tickets)} tickets` : ""}</p>
        <p class="asVerEvo">Ver evolución ›</p></div>
      <div class="tarjeta"><h3>Satisfacción de los profesionales</h3>
        <div class="asAnillo"><svg width="86" height="86" viewBox="0 0 90 90" role="img" aria-label="${s.promedio ? s.promedio.toFixed(1).replace(".", ",") + " de 5" : "Sin encuestas"}"><circle class="f" cx="45" cy="45" r="34"/>${s.promedio ? `<circle class="v" cx="45" cy="45" r="34" stroke-dasharray="${(s.promedio / 5 * 213.63).toFixed(1)} 213.63" transform="rotate(-90 45 45)"/>` : ""}<text x="45" y="53" text-anchor="middle">${s.promedio ? s.promedio.toFixed(1).replace(".", ",") : "—"}</text></svg>
          <div>${asEstrellas(s.promedio, true)}<p class="suave">${s.respuestas ? `${miles(s.respuestas)} encuestas respondidas` : "Todavía no hay encuestas respondidas"}</p></div></div>
        <div class="asDist">${[5, 4, 3, 2, 1].map(n => `<div>${asEstrellas(n)}<progress max="${maxN}" value="${s.por_nota[n] || 0}"></progress><span>${miles(s.por_nota[n] || 0)}</span></div>`).join("")}</div></div>
    </div>
    <div class="asDos">
      ${barras("Consultas y reclamos por especialidad", p.por_especialidad, true)}
      ${barras("Consultas y reclamos por obra social", p.por_os)}
    </div>
    <div class="asDos">
      ${caja("Tickets más vencidos", mini(["Ticket", "Profesional y tema", "Estatus", "Tardanza"], p.mas_vencidos.map(filaT), "No hay tickets vencidos."))}
      ${caja("Últimos tickets abiertos", mini(["Ticket", "Profesional y tema", "Estatus", "Tardanza"], p.ultimos.map(filaT), "No hay tickets abiertos."))}
      ${caja("Top 5 pendientes por temática y tipo", mini(["Temática", "Tipo", "Tickets"], p.pendientes.map(x => `<tr><td>${esc(x.tema)}</td><td>${esc(x.tipo)}</td><td class="num">${miles(x.tickets)}</td></tr>`), "No hay pendientes."))}
      ${caja("Top 5 áreas con mayor mora", mini(["Área", "Abiertos", "Mora promedio"], p.mora_areas.map(x => `<tr><td>${esc(x.area)}</td><td class="num">${miles(x.abiertos)}</td><td class="num">${asDur(x.seg)}</td></tr>`), "No hay tickets abiertos."))}
    </div>`;
  $$("[data-per]").forEach(b => b.onclick = () => { AS.per = { ...per, modo: b.dataset.per, ...(b.dataset.per === "fechas" ? rango : {}) }; asRecargar(); });
  if ($("#fPer")) $("#fPer").onsubmit = e => {
    e.preventDefault(); const f = e.target;
    if (!f.desde.value || !f.hasta.value || f.desde.value > f.hasta.value) return toast("Elegí una fecha inicial que no sea posterior a la final.", true);
    AS.per = { modo: "fechas", desde: f.desde.value, hasta: f.hasta.value }; asRecargar();
  };
  $("#asIng").onclick = () => asEvolucion(p, "consultas");
  $("#asIng").onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); asEvolucion(p, "consultas"); } };
  $$("[data-ticket]").forEach(tr => { tr.onclick = () => asDetalle(+tr.dataset.ticket); if (tr.tagName === "TR") tr.onkeydown = e => { if (e.key === "Enter") asDetalle(+tr.dataset.ticket); }; });
};

/* ───────────── Consultas y reclamos ───────────── */

VISTAS.as_tickets = async () => {
  $("#subtitulo").textContent = "Cada consulta o reclamo es un ticket con su trazabilidad. Doble clic en una fila para abrirlo.";
  const F = S.filtros;
  await asBases();
  const { filas } = await api("/api/atencion/tickets?" + qs({ tipo: F.tipo, estatus: F.estatus, area: F.area, desde: F.desde, hasta: F.hasta, q: F.q }));
  const o = AS.orden, cmp = (a, b) => (typeof a[o.k] === "number" ? a[o.k] - b[o.k] : String(a[o.k] ?? "").localeCompare(String(b[o.k] ?? ""), "es", { numeric: true })) * (o.asc ? 1 : -1);
  filas.sort(cmp);
  const cols = [{ k: "numero", t: "Ticket" }, { k: "tipo", t: "Tipo" }, { k: "estatus", t: "Estatus", f: t => asEstado(t) + (t.novedad ? ` <span class="et avi">Novedad</span>` : "") },
    { k: "profesional", t: "Profesional", f: t => `${esc(t.cuenta)} · ${esc(t.profesional)}` }, { k: "os", t: "Obra social" }, { k: "categoria", t: "Categoría" },
    { k: "area", t: "Área referente" }, { k: "inicio", t: "Inicio", f: t => asFecha(t.inicio) }, { k: "tardanza_seg", t: "Tardanza", num: true, f: t => asDur(t.tardanza_seg) },
    { k: "veces", t: "Veces", num: true }];
  const info = k => `<span class="asInfo" tabindex="0" title="${esc(AS_DEF[k])}" aria-label="${esc(AS_DEF[k])}">i</span>`;
  $("#vista").innerHTML = `${asSoloLectura()}${asSinBase()}
    <div class="barra">${asPuede() ? `<button class="btn primario" id="asNC">+ Nueva consulta</button>${info("Consulta")}<button class="btn primario" id="asNR">+ Nuevo reclamo</button>${info("Reclamo")}` : ""}
      <span class="sep"></span><span class="suave">${miles(filas.length)} tickets</span>
      <a class="btn" href="/api/atencion/tickets/exportar?${qs({ tipo: F.tipo, estatus: F.estatus, area: F.area, desde: F.desde, hasta: F.hasta, q: F.q })}">Exportar Excel</a></div>
    <div class="filtros">
      <label>Tipo<select id="fTipo">${asOpc(["Consulta", "Reclamo"], F.tipo, "Todos")}</select></label>
      <label>Estatus<select id="fEst">${asOpc(["Abiertos", "Abierto", "Derivado", "En tratamiento", "Vencido", "Cerrado"], F.estatus, "Todos")}</select></label>
      <label>Área referente<select id="fArea">${asOpc(Object.keys(AS.bases.areas), F.area, "Todas")}</select></label>
      <label>Desde<input type="date" id="fDesde" value="${esc(F.desde || "")}"></label>
      <label>Hasta<input type="date" id="fHasta" value="${esc(F.hasta || "")}"></label>
      <label>Buscar<input id="q" value="${esc(F.q || "")}" placeholder="Ticket, cuenta, profesional, categoría…"></label>
      <button class="btn" id="fLimpiar">Limpiar</button></div>
    ${tabla(cols, filas, { vacio: Object.values(F).some(Boolean) ? "Ningún ticket coincide con los filtros." : "Todavía no hay tickets cargados.",
      acciones: t => `<button class="btn mini" data-ver="${t.id}">Ver</button>` })}`;
  [["fTipo", "tipo"], ["fEst", "estatus"], ["fArea", "area"], ["fDesde", "desde"], ["fHasta", "hasta"]].forEach(([id, k]) => $("#" + id).onchange = e => { F[k] = e.target.value; asRecargar(); });
  $("#q").oninput = conDemora(e => { F.q = e.target.value; VISTAS.as_tickets().then(() => { const i = $("#q"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }).catch(fallo); });
  $("#fLimpiar").onclick = () => { S.filtros = {}; asRecargar(); };
  $$("#vista thead th").forEach((th, i) => {
    const c = cols[i];
    if (!c) return;
    th.classList.add("ordenable");
    th.title = "Ordenar por " + c.t;
    if (o.k === c.k) { th.textContent = c.t + (o.asc ? " ▲" : " ▼"); th.setAttribute("aria-sort", o.asc ? "ascending" : "descending"); }
    th.onclick = () => { AS.orden = { k: c.k, asc: o.k === c.k ? !o.asc : true }; asRecargar(); };
  });
  $$("#vista tbody tr").forEach(tr => tr.ondblclick = () => asDetalle(+tr.dataset.id));
  $$("[data-ver]").forEach(b => b.onclick = () => asDetalle(+b.dataset.ver));
  if (asPuede()) { $("#asNC").onclick = () => asFormTicket("Consulta"); $("#asNR").onclick = () => asFormTicket("Reclamo"); }
};

/* Alta (t = null) o modificación de los datos de un ticket abierto. */
function asFormTicket(tipo, t) {
  const B = AS.bases;
  modal(`<h3>${t ? `Modificar datos de ${esc(t.numero)}` : tipo === "Consulta" ? "Nueva consulta" : "Nuevo reclamo"}</h3>
    <p class="suave">${t ? "No cambian el número, el tipo, el estatus ni las fechas. El cambio queda en la trazabilidad." : esc(AS_DEF[tipo]) + " El número, la fecha y el estatus los pone el sistema."}</p>
    <form id="fT" novalidate><div class="rejilla">
      <label class="ancha">Profesional (cuenta o nombre)<input name="prof" list="asProfs" autocomplete="off" value="${t ? esc(t.cuenta + " · " + t.profesional) : ""}" placeholder="Escribí la cuenta o el apellido y elegí de la lista"></label>${asListaProf()}
      <label>Especialidad<input id="tEsp" disabled value="${esc(t ? t.especialidad : "")}"></label>
      <label>Obra social<select name="os">${asOpc([B.sin_os, ...B.obras.map(x => x.nombre)], t ? t.os : "", "Elegí…")}</select></label>
      <label>Referente de la obra social<input id="tRef" disabled value="${esc(t ? t.ref_os : "")}"></label>
      <label>Origen<select name="origen">${asOpc(B.origenes, t ? t.origen : "", "Elegí…")}</select></label>
      <label class="ancha">Categoría<select name="categoria">${asOpc(B.categorias.map(c => c.nombre), t ? t.categoria : "", "Elegí…")}</select></label>
      <label>Área referente<input id="tArea" disabled value="${esc(t ? t.area : "")}"></label>
      <label class="ancha"><span id="tDescRot">Descripción</span><textarea name="descripcion" rows="3" maxlength="1000">${esc(t ? t.descripcion : "")}</textarea></label>
      ${t ? "" : `<label class="ancha">Archivos adjuntos (opcional · hasta 3 · PDF, PNG, JPG, Excel o Word · 5 MB cada uno)<input type="file" name="archivos" multiple accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx"></label>`}
    </div>${t ? "" : `<p class="suave">Si después derivás el ticket a una persona, estos archivos le llegan adjuntos en el mail.</p>
      <div id="tFin" class="oculto"><label class="enLinea sinMargen"><input type="checkbox" name="finalizar" value="si"> Finalizar ahora: se resolvió en el momento</label>
        <label class="oculto" id="tResp">Respuesta dada al profesional<textarea name="respuesta" rows="3" maxlength="2000"></textarea>
        <small class="suave">Queda cerrado sin pedir evidencia. Si el profesional tiene mail, recibe la respuesta y la encuesta.</small></label></div>`}${AS_PIE(t ? "Guardar cambios" : "Cargar " + tipo.toLowerCase(), !!t)}</form>`);
  const f = $("#fT");
  const auto = () => {
    const p = asProf(f.prof.value), o = B.obras.find(x => x.nombre === f.os.value), c = B.categorias.find(x => x.nombre === f.categoria.value);
    $("#tEsp").value = p ? p.especialidad : "";
    $("#tRef").value = f.os.value === B.sin_os ? "Atención al socio" : o ? o.referente : "";
    $("#tArea").value = c ? c.area : "";
    if ($("#tFin")) { const rapido = ["Celular", "Presencial"].includes(f.origen.value); $("#tFin").classList.toggle("oculto", !rapido); if (!rapido) f.finalizar.checked = false; $("#tResp").classList.toggle("oculto", !f.finalizar.checked); }
    $("#tDescRot").textContent = f.origen.value === B.origenes[3] ? "Descripción (obligatoria en una derivación)" : "Descripción (opcional)";
  };
  f.oninput = f.onchange = auto; auto();
  if (t) $("#asVolver").onclick = () => asDetalle(t.id);
  asEnvio(f, async d => {
    const p = asProf(d.prof);
    if (!p) throw new Error("Elegí un profesional de la lista.");
    if (!d.os || !d.origen || !d.categoria) throw new Error("Completá obra social, origen y categoría.");
    if (d.origen === B.origenes[3] && !d.descripcion.trim()) throw new Error("La descripción es obligatoria cuando el origen es una derivación.");
    const cuerpo = { tipo, cuenta: p.cuenta, os: d.os, origen: d.origen, categoria: d.categoria, descripcion: d.descripcion };
    if (t) { await api("/api/atencion/tickets/" + t.id, { method: "PUT", json: cuerpo }); toast("Datos modificados"); asRecargar(); return asDetalle(t.id); }
    const arch = [...f.archivos.files], cerrar = f.finalizar.checked;
    asRevisarAdjuntos(arch);
    if (cerrar && d.respuesta.trim().length < 10) throw new Error("Detallá la respuesta dada al profesional (al menos 10 caracteres).");
    const fd = new FormData();
    Object.entries(cuerpo).forEach(([k, v]) => fd.append(k, v)); arch.forEach(x => fd.append("archivos", x));
    const r = await api("/api/atencion/tickets", { method: "POST", body: fd });
    if (cerrar && !r.reiteracion) {
      const fc = new FormData(); fc.append("respuesta", d.respuesta); fc.append("confirmado", "si");
      try { const x = await api(`/api/atencion/tickets/${r.id}/cerrar`, { method: "POST", body: fc }); toast(`Se cargó y se finalizó el ticket ${x.numero}` + (x.mail ? "" : " · sin mail al profesional")); }
      catch (e) { toast(`Se cargó el ticket ${r.numero}, pero no se pudo finalizar: ${e.message}`, true); }
      asRecargar(); return asDetalle(r.id);
    }
    toast(r.reiteracion ? `Ese profesional ya tenía abierto el ticket ${r.numero} por el mismo tema: se sumó como contacto n.º ${r.veces}, sin crear otro.` : `Se cargó el ticket ${r.numero}`);
    asRecargar();
    asDetalle(r.id);
  });
}

async function asDetalle(id) {
  let t;
  try { t = await api("/api/atencion/tickets/" + id); if (!AS.bases) await asBases(); } catch (e) { return fallo(e); }
  const dato = (r, v) => `<div><dt>${esc(r)}</dt><dd>${esc(v || "—")}</dd></div>`;
  const edita = asPuede() && t.abierto;
  if (t.novedades && asPuede()) api(`/api/atencion/tickets/${t.id}/novedades/leer`, { method: "POST" }).then(() => { if (S.sec === "as_panel" || S.sec === "as_tickets") asRecargar(); }).catch(() => {});
  modal(`<div class="asCab"><h3>${esc(t.tipo)} ${esc(t.numero)}</h3>${asEstado(t)}${t.veces > 1 ? ` <span class="et avi">${t.veces} contactos</span>` : ""}</div>
    <dl class="detalleFila">
      ${dato("Profesional", t.cuenta + " · " + t.profesional)}${dato("Especialidad", t.especialidad)}${dato("Obra social", t.os)}${dato("Referente de la obra social", t.ref_os)}
      ${dato("Origen", t.origen)}${dato("Categoría", t.categoria)}${dato("Área referente", t.area)}${dato("Derivado a", t.deriv_area ? t.deriv_area + (t.deriv_persona ? " · " + t.deriv_persona : "") : "")}
      ${dato("Inicio", asFecha(t.inicio))}${dato("Fin", asFecha(t.fin))}${dato("Tardanza", asDur(t.tardanza_seg) + ` (${asDur(t.habil_seg)} hábiles)`)}${dato("Cargado por", t.creado_por)}
    </dl>
    ${t.novedades ? `<div class="aviso">Hay ${t.novedades === 1 ? "una respuesta nueva" : t.novedades + " respuestas nuevas"} del área derivada: está en «Acciones realizadas».</div>` : ""}
    ${t.espera_respuesta ? `<p class="suave">${esc(t.resp_persona)} puede responder desde el botón «Responder aquí» del mail de derivación; la respuesta aparece acá como una acción.</p>` : ""}
    ${t.descripcion ? `<p class="asTexto"><b>Descripción.</b> ${esc(t.descripcion)}</p>` : ""}
    ${t.adjuntos.length ? `<div class="asTexto"><b>Archivos adjuntos.</b> <span class="asAdj enLin">${t.adjuntos.map(x => `<button class="btn mini" data-adj="${x.id}" title="Descargar">${ICO_CLIP}${esc(x.nombre)} · ${asTam(x.bytes)}</button>`).join("")}</span></div>` : ""}
    ${t.respuesta ? `<p class="asTexto"><b>Respuesta al profesional.</b> ${esc(t.respuesta)}</p>` : ""}
    ${t.enviados_al_prof.length ? `<p class="asTexto"><b>Archivos enviados al profesional.</b> ${esc(t.enviados_al_prof.join(", "))}</p>` : ""}
    ${t.tiene_evidencia ? `<p class="asTexto"><b>Evidencia.</b> <button class="btn mini" id="asEvi">Descargar ${esc(t.evidencia_nombre)}</button></p>` : ""}
    ${t.estatus === "Cerrado" ? `<p class="asTexto"><b>Satisfacción.</b> ${t.fb_nota ? `${asEstrellas(t.fb_nota)} ${t.fb_nota} de 5${t.fb_comentario ? " · «" + esc(t.fb_comentario) + "»" : ""}` : t.mail_cierre === "enviado" ? "Encuesta enviada, todavía sin responder." : t.mail_cierre === "sin mail válido" ? "No se envió la encuesta: el profesional no tiene un mail válido." : "El mail con la encuesta todavía no salió (" + esc(t.mail_cierre || "pendiente") + ")."}${asPuede() && !t.fb_nota && t.mail_ok && AS.bases.mail_configurado && ["sin configurar", "error"].includes(t.mail_cierre) ? ` <button class="btn mini" id="asReenviar">Reenviar mail de cierre</button>` : ""}</p>` : ""}
    ${edita ? `<div class="fila asAcc"><button class="btn" id="asMod">Modificar datos</button><button class="btn" id="asDer">Derivar</button><button class="btn" id="asAcc">Registrar acción</button><button class="btn ok" id="asFin">Finalizar ticket</button></div>` : ""}
    <h3>Acciones realizadas</h3>
    ${t.acciones.length ? `<ul class="asLista">${t.acciones.map(a => `<li class="${a.origen === "area" ? "delArea" : ""}"><span>${asFecha(a.fecha)} · ${esc(a.usuario)}${a.origen === "area" ? ` · <b>respuesta del área</b>` : ""}${a.editada ? ` · <em>modificada el ${asFecha(a.editada)}</em>` : ""}</span><p>${esc(a.texto)}</p>${a.adjuntos.length ? `<div class="asAdj">${a.adjuntos.map(x => `<button class="btn mini" data-adj="${x.id}" title="Descargar">${ICO_CLIP}${esc(x.nombre)} · ${asTam(x.bytes)}</button>`).join("")}</div>` : ""}${edita && a.origen !== "area" ? `<button class="btn mini ico-solo" data-acc="${a.id}" title="Corregir el texto" aria-label="Corregir el texto">${ICO_LAPIZ}</button>` : ""}</li>`).join("")}</ul>` : `<p class="suave">Todavía no se registraron acciones.</p>`}
    <h3>Trazabilidad</h3>
    <ol class="asTraza">${t.eventos.map(e => `<li><b>${esc(e.tipo)}</b><span>${asFecha(e.fecha)} · ${esc(e.usuario)}</span><p>${esc(e.detalle)}</p></li>`).join("")}</ol>
    <div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`);
  if ($("#asEvi")) $("#asEvi").onclick = async () => {
    try { const r = await api(`/api/atencion/tickets/${t.id}/evidencia`, { crudo: true }); descargarBlob(await r.blob(), t.evidencia_nombre); } catch (e) { fallo(e); }
  };
  $$("[data-adj]").forEach(b => b.onclick = async () => {
    const x = [...t.adjuntos, ...t.acciones.flatMap(a => a.adjuntos)].find(y => y.id === +b.dataset.adj);
    try { const r = await api("/api/atencion/adjuntos/" + x.id, { crudo: true }); descargarBlob(await r.blob(), x.nombre); } catch (e) { fallo(e); }
  });
  if ($("#asReenviar")) $("#asReenviar").onclick = async e => {
    e.target.disabled = true;
    try { await api(`/api/atencion/tickets/${t.id}/reenviar`, { method: "POST" }); toast("Mail en camino: en unos segundos figura el resultado en la trazabilidad"); setTimeout(() => asDetalle(t.id), 4000); } catch (err) { fallo(err); e.target.disabled = false; }
  };
  if (!edita) return;
  $("#asMod").onclick = () => asFormTicket(t.tipo, t);
  $("#asDer").onclick = () => asFormDerivar(t);
  $("#asAcc").onclick = () => asFormAccion(t, null);
  $("#asFin").onclick = () => asFormCerrar(t);
  $$("[data-acc]").forEach(b => b.onclick = () => asFormAccion(t, t.acciones.find(a => a.id === +b.dataset.acc)));
}

function asFormDerivar(t) {
  const areas = AS.bases.areas;
  modal(`<h3>Derivar ${esc(t.numero)}</h3><p class="suave">Área referente de la categoría: ${esc(t.area)}. Se puede derivar a cualquier área.</p>
    <form id="fD"><div class="rejilla">
      <label>¿Precisa derivación?<select name="derivar"><option value="si">Sí, derivar</option><option value="no">No precisa derivación</option></select></label>
      <label>Área<select name="area">${asOpc(Object.keys(areas), t.deriv_area || t.area)}</select></label>
      <label>Persona (opcional)<select name="persona"></select></label>
    </div><p class="suave">Si elegís una persona, le llega un mail con los datos del ticket, con copia al jefe o coordinador de esa área. Desde ese mail puede responder y la respuesta queda en el ticket.</p>${AS_PIE("Guardar", true)}</form>`);
  const f = $("#fD");
  const personas = () => { f.persona.innerHTML = `<option value="">Toda el área</option>` + (areas[f.area.value] || []).map(p => `<option value="${esc(p.nombre)}" ${p.nombre === t.deriv_persona ? "selected" : ""}>${esc(p.nombre)}${p.cargo ? " · " + esc(p.cargo) : ""}</option>`).join(""); };
  const estado = () => { f.area.disabled = f.persona.disabled = f.derivar.value === "no"; };
  f.area.onchange = personas; f.derivar.onchange = estado; personas(); estado();
  $("#asVolver").onclick = () => asDetalle(t.id);
  asEnvio(f, async d => {
    const r = await api(`/api/atencion/tickets/${t.id}/derivar`, { json: { derivar: d.derivar === "si", area: d.area, persona: d.persona } });
    toast(d.derivar !== "si" ? "Sin derivación: el estatus no cambia" : `Derivado a ${r.area}` + (r.aviso === "enviado" ? ` · se avisa por mail a ${r.persona}` : r.aviso === "sin mail" ? ` · ${r.persona} no tiene mail cargado: avisale por otro medio` : "")
      + (r.tarea ? ` · le queda como tarea ${r.tarea} en su panel` : r.sin_usuario ? " · no tiene usuario en Seguimiento de tareas: no le aparece como tarea" : ""), r.aviso === "sin mail");
    asRecargar(); asDetalle(t.id);
  });
}

function asRevisarAdjuntos(arch) {
  if (arch.length > 3) throw new Error("Se pueden adjuntar hasta 3 archivos por vez.");
  arch.forEach(x => {
    if (!/\.(pdf|png|jpe?g|xlsx|docx)$/i.test(x.name)) throw new Error(`«${x.name}»: solo se aceptan archivos PDF, PNG, JPG, Excel (.xlsx) o Word (.docx).`);
    if (x.size > AS_MAX) throw new Error(`«${x.name}» supera los 5 MB.`);
  });
}
const asTam = b => b >= 1048576 ? (b / 1048576).toFixed(1).replace(".", ",") + " MB" : Math.max(1, Math.round(b / 1024)) + " KB";

function asFormAccion(t, a) {
  modal(`<h3>${a ? "Corregir acción" : "Registrar acción"} · ${esc(t.numero)}</h3>
    <p class="suave">${a ? "La fecha original no cambia y el texto anterior queda en la trazabilidad." : "La fecha y la hora las pone el sistema. Las acciones no se pueden eliminar."}</p>
    <form id="fA"><label>Detalle de la acción<textarea name="texto" rows="4" maxlength="1000" required>${esc(a ? a.texto : "")}</textarea></label>
      ${a ? "" : `<label class="asSep">Archivos adjuntos (opcional · hasta 3 · PDF, PNG, JPG, Excel o Word · 5 MB cada uno)<input type="file" name="archivos" multiple accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx"></label>`}
      ${AS_PIE("Guardar", true)}</form>`);
  $("#asVolver").onclick = () => asDetalle(t.id);
  asEnvio($("#fA"), async d => {
    if (d.texto.trim().length < 5) throw new Error("Detallá la acción (al menos 5 caracteres).");
    if (a) await api("/api/atencion/acciones/" + a.id, { method: "PUT", json: { texto: d.texto } });
    else {
      const arch = [...$("#fA").archivos.files];
      asRevisarAdjuntos(arch);
      const fd = new FormData();
      fd.append("texto", d.texto); arch.forEach(x => fd.append("archivos", x));
      await api(`/api/atencion/tickets/${t.id}/acciones`, { method: "POST", body: fd });
    }
    toast(a ? "Acción corregida" : "Acción registrada: el ticket queda En tratamiento");
    asRecargar(); asDetalle(t.id);
  });
}

function asFormCerrar(t) {
  const mail = !t.mail_ok ? `<div class="aviso">El profesional no tiene un mail válido en la base: se cierra igual, pero no recibirá el aviso ni la encuesta.</div>`
    : AS.bases.mail_configurado ? `<div class="aviso info">Al cerrar se envía un mail al profesional con la respuesta y la encuesta de satisfacción (1 a 5).</div>`
      : `<div class="aviso">El envío de mails todavía no está configurado en el servidor: el ticket se cierra y el mail queda anotado como no enviado.</div>`;
  const todos = [...t.adjuntos.map(x => ({ ...x, de: "cargado con " + (t.tipo === "Consulta" ? "la consulta" : "el reclamo") })),
    ...t.acciones.flatMap(a => a.adjuntos.map(x => ({ ...x, de: a.origen === "area" ? "respuesta de " + a.usuario : "acción de " + a.usuario })))];
  modal(`<h3>Finalizar ${esc(t.numero)}</h3>${mail}
    <form id="fC"><div class="rejilla">
      <label class="ancha">Respuesta dada al profesional<textarea name="respuesta" rows="4" maxlength="2000" required></textarea></label>
      <label class="ancha">Evidencia (${["Celular", "Presencial"].includes(t.origen) ? "opcional por ser " + (t.origen === "Celular" ? "por celular" : "presencial") + " · " : ""}PDF, PNG o JPG, hasta 5 MB)<input type="file" name="evidencia" accept=".pdf,.png,.jpg,.jpeg"></label>
    </div>
    ${t.mail_ok ? `<fieldset class="asEnv"><legend>Archivos para enviar al profesional junto con la respuesta (opcional)</legend>
      ${todos.map(x => `<label class="enLinea sinMargen"><input type="checkbox" name="enviar" value="${x.id}"> ${esc(x.nombre)} · ${asTam(x.bytes)} <span class="suave">· ${esc(x.de)}</span></label>`).join("")}
      <label class="enLinea sinMargen"><input type="checkbox" name="enviar_evidencia" value="si"> La evidencia que adjuntás arriba</label>
      <p class="suave">Solo viaja lo que marques. Revisá que no sean archivos de uso interno.</p></fieldset>` : ""}
    <label class="enLinea sinMargen"><input type="checkbox" name="confirmado" value="si"> El interesado confirmó que recibió la respuesta</label>
    ${AS_PIE("Finalizar ticket", true)}</form>`);
  $("#asVolver").onclick = () => asDetalle(t.id);
  const f = $("#fC");
  asEnvio(f, async () => {
    const arch = f.evidencia.files[0];
    if (f.respuesta.value.trim().length < 10) throw new Error("Detallá la respuesta dada al profesional (al menos 10 caracteres).");
    if (!arch && !["Celular", "Presencial"].includes(t.origen)) throw new Error("Adjuntá la evidencia.");
    if (arch && !/\.(pdf|png|jpe?g)$/i.test(arch.name)) throw new Error("La evidencia debe ser un archivo PDF, PNG o JPG.");
    if (arch && arch.size > AS_MAX) throw new Error("La evidencia supera los 5 MB.");
    if (!f.confirmado.checked) throw new Error("Marcá que el interesado confirmó la recepción.");
    const fd = new FormData();
    fd.append("respuesta", f.respuesta.value); fd.append("confirmado", "si"); if (arch) fd.append("evidencia", arch);
    const env = $$("[name=enviar]:checked", f).map(x => x.value), conEvi = !!(f.enviar_evidencia && f.enviar_evidencia.checked);
    if (env.length + conEvi > 5) throw new Error("Se pueden enviar al profesional hasta 5 archivos.");
    fd.append("enviar", env.join(",")); if (conEvi) fd.append("enviar_evidencia", "si");
    const r = await api(`/api/atencion/tickets/${t.id}/cerrar`, { method: "POST", body: fd });
    toast(`Ticket ${r.numero} cerrado` + (r.mail ? "" : " · sin mail al profesional"));
    asRecargar(); asDetalle(t.id);
  });
}

/* ───────────── Otras gestiones ───────────── */

// Notificación por mail: obligatoria para finalizar un aviso o cerrar una devolución.
const asNotif = x => !x.notif_fecha ? `<span class="et avi">Pendiente</span>` : x.notif_estado === "error" || x.notif_estado === "sin configurar"
  ? `<span class="et mal">No salió</span><small>${esc(x.notif_mail)}</small>` : `${asFecha(x.notif_fecha)}<small>${esc(x.notif_mail)}</small>`;
const asNotifOk = x => !!x.notif_fecha && x.notif_estado !== "error" && x.notif_estado !== "sin configurar";
function asFormNotif(clase, x, volver) {
  const p = x.cuenta && AS.bases.profesionales.find(q => q.cuenta === x.cuenta), padron = !!(p && p.mail_ok), que = clase === "aviso" ? "el aviso" : "la devolución";
  modal(`<h3>${x.notif_fecha ? "Volver a notificar" : "Notificar por mail"} · ${esc(x.numero)}</h3>
    <p class="suave">Se envía un mail con los datos de ${que}${x.profesional ? ` a ${esc(x.profesional)}` : ""}. Queda la constancia de cuándo, a qué mail y quién lo envió. Sin la notificación no se puede ${clase === "aviso" ? "finalizar" : "registrar el retiro"}.</p>
    ${x.notif_fecha ? `<p class="suave">Última notificación: ${asFecha(x.notif_fecha)} a ${esc(x.notif_mail)} · ${esc(x.notif_por)}</p>` : ""}
    <form id="fNot" novalidate><label>${padron ? "Mail (dejalo vacío para usar el del padrón)" : "Mail al que se notifica"}<input type="email" name="mail" maxlength="160" autocomplete="off" ${padron ? `placeholder="Mail del padrón"` : "required"}></label>
    ${padron ? "" : `<p class="suave">${x.cuenta ? "El profesional no tiene un mail válido en el padrón." : "Este aviso no tiene un profesional asociado."}</p>`}${AS_PIE("Enviar notificación", !!volver)}</form>`);
  if (volver) { $("#asVolver").textContent = "Volver"; $("#asVolver").onclick = volver; }
  asEnvio($("#fNot"), async d => {
    const m = d.mail.trim();
    if ((m || !padron) && !/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(m)) throw new Error("Indicá un mail válido para notificar.");
    const r = await api(`/api/atencion/${clase === "aviso" ? "avisos" : "devoluciones"}/${x.id}/notificar`, { json: { mail: m } });
    cerrarModal(); toast(`Notificación de ${r.numero} enviada a ${r.mail}`); asRecargar();
  });
}

VISTAS.as_otras = async () => {
  $("#subtitulo").textContent = "Avisos al profesional y devoluciones de facturación.";
  await asBases();
  const [av, dv] = await Promise.all([api("/api/atencion/avisos"), api("/api/atencion/devoluciones")]);
  const abiertas = dv.filas.filter(d => !d.retiro), hist = dv.filas.filter(d => d.retiro);
  const pest = [["avisos", `Avisos (${av.filas.filter(a => !a.fin).length} en curso)`], ["dev", `Devoluciones (${abiertas.length} en curso)`], ["hist", `Historial de devoluciones (${hist.length})`]];
  const colsDev = [{ k: "numero", t: "N.º" }, { k: "profesional", t: "Profesional", f: d => `${esc(d.cuenta)} · ${esc(d.profesional)}` }, { k: "os", t: "Obra social" }, { k: "periodo", t: "Período" },
    { k: "motivo", t: "Motivo" }, { k: "solicitud", t: "Solicitud", f: d => asFecha(d.solicitud) }, { k: "notif", t: "Notificado", f: x => asNotif(x) }, { k: "gest", t: "Gestiones", num: true, f: d => d.gestiones.length }];
  let cuerpo;
  if (AS.sub === "avisos") {
    cuerpo = `<div class="barra">${asPuede() ? `<button class="btn primario" id="asNA">+ Nuevo aviso</button>` : ""}</div>` + tabla([{ k: "numero", t: "N.º" }, { k: "tipo", t: "Aviso" },
      { k: "profesional", t: "Profesional", f: a => a.cuenta ? `${esc(a.cuenta)} · ${esc(a.profesional)}` : "—" }, { k: "os", t: "Obra social", f: a => esc(a.os || "—") },
      { k: "dato", t: "Dato", f: a => a.detalle ? `${a.asunto ? `<b>${esc(a.asunto)}</b> · ` : ""}<span title="${esc(a.detalle)}">${esc(a.detalle.length > 90 ? a.detalle.slice(0, 90) + "…" : a.detalle)}</span>` : esc(a.periodo ? "Período " + a.periodo : a.vence ? "Vence el " + asFecha(a.vence) : `${a.ref_fin} informa pago el ${asFecha(a.fecha_pago)}`) },
      { k: "inicio", t: "Inicio", f: a => asFecha(a.inicio) }, { k: "notif", t: "Notificado", f: x => asNotif(x) }, { k: "fin", t: "Fin", f: a => a.fin ? asFecha(a.fin) : `<span class="et info">En curso</span>` }], av.filas,
    { vacio: "Todavía no hay avisos.", acciones: a => !a.fin && asPuede() ? `<button class="btn mini" data-notav="${a.id}">${a.notif_fecha ? "Reenviar" : "Notificar"}</button> <button class="btn mini" data-finav="${a.id}" ${asNotifOk(a) ? "" : `disabled title="Primero hay que notificar por mail"`}>Finalizar</button>` : "" });
  } else if (AS.sub === "dev") {
    AS.devSel = new Set([...(AS.devSel || [])].filter(id => abiertas.some(d => d.id === id)));
    const selCol = asPuede() ? [{ k: "sel", t: "", f: d => `<input type="checkbox" data-devsel="${d.id}" aria-label="Tildar ${esc(d.numero)}" ${AS.devSel.has(d.id) ? "checked" : ""}>` }] : [];
    cuerpo = `<div class="barra">${asPuede() ? `<button class="btn primario" id="asND">+ Nueva devolución</button>
      ${abiertas.length ? `<label class="enLinea sinMargen"><input type="checkbox" id="devTodas"> Tildar todas</label><button class="btn ok" id="devRet" disabled>Registrar retiro</button>` : ""}` : ""}</div>` + tabla([...selCol, ...colsDev], abiertas,
      { vacio: "No hay devoluciones en curso.", acciones: d => `${asPuede() ? `<button class="btn mini" data-notdev="${d.id}">${d.notif_fecha ? "Reenviar" : "Notificar"}</button> ` : ""}<button class="btn mini" data-dev="${d.id}">Ver</button>` });
  } else {
    cuerpo = tabla([...colsDev.filter(c => c.k !== "motivo" && c.k !== "gest"), { k: "retiro", t: "Retiro", f: d => asFecha(d.retiro) }, { k: "retira_nombre", t: "Retiró", f: d => d.retira_nombre ? `${esc(d.retira_nombre)}<small>${esc(d.retira_mail)}</small>` : "—" }], hist, { vacio: "Todavía no hay devoluciones cerradas.", acciones: d => `<button class="btn mini" data-dev="${d.id}">Ver</button>` });
  }
  $("#vista").innerHTML = `${asSoloLectura()}${asSinBase()}<div class="asPest" role="tablist">${pest.map(([id, n]) => `<button role="tab" aria-selected="${id === AS.sub}" data-sub="${id}" class="${id === AS.sub ? "activo" : ""}">${esc(n)}</button>`).join("")}</div>${cuerpo}`;
  $$("[data-sub]").forEach(b => b.onclick = () => { AS.sub = b.dataset.sub; asRecargar(); });
  $$("[data-finav]").forEach(b => b.onclick = async () => {
    const a = av.filas.find(x => x.id === +b.dataset.finav);
    if (!await confirmar(a.tipo === AS.bases.tipos_aviso[2] ? `¿Finalizar el aviso ${a.numero}? Confirmás que la fecha de pago ya fue comunicada a Tesorería.` : `¿Finalizar el aviso ${a.numero}?`, "Finalizar")) return;
    try { await api(`/api/atencion/avisos/${a.id}/finalizar`, { method: "POST" }); toast("Aviso finalizado"); asRecargar(); } catch (e) { fallo(e); }
  });
  $$("[data-notav]").forEach(b => b.onclick = () => asFormNotif("aviso", av.filas.find(x => x.id === +b.dataset.notav)));
  $$("[data-notdev]").forEach(b => b.onclick = () => asFormNotif("devolucion", dv.filas.find(x => x.id === +b.dataset.notdev)));
  $$("[data-dev]").forEach(b => b.onclick = () => asVerDev(dv.filas.find(d => d.id === +b.dataset.dev)));
  if ($("#devRet")) {
    const pintar = () => { const n = AS.devSel.size; $("#devRet").disabled = !n; $("#devRet").textContent = n ? `Registrar retiro (${n})` : "Registrar retiro"; $("#devTodas").checked = n > 0 && n === abiertas.length; };
    $$("[data-devsel]").forEach(c => c.onchange = () => { c.checked ? AS.devSel.add(+c.dataset.devsel) : AS.devSel.delete(+c.dataset.devsel); pintar(); });
    $("#devTodas").onchange = e => { AS.devSel = new Set(e.target.checked ? abiertas.map(d => d.id) : []); $$("[data-devsel]").forEach(c => c.checked = e.target.checked); pintar(); };
    $("#devRet").onclick = () => {
      const sel = abiertas.filter(d => AS.devSel.has(d.id)), faltan = sel.filter(d => !asNotifOk(d));
      if (faltan.length) return toast(`Falta notificar por mail: ${faltan.map(d => d.numero).join(", ")}. Sin la notificación no se puede registrar el retiro.`, true);
      asFormRetiro(sel);
    };
    pintar();
  }
  $$("#vista tbody tr").forEach(tr => tr.ondblclick = () => { const d = AS.sub !== "avisos" && dv.filas.find(x => x.id === +tr.dataset.id); if (d) asVerDev(d); });
  if ($("#asNA")) $("#asNA").onclick = asFormAviso;
  if ($("#asND")) $("#asND").onclick = asFormDev;
};

function asFormAviso() {
  const B = AS.bases, T = B.tipos_aviso;
  modal(`<h3>Nuevo aviso</h3><p class="suave">La fecha de inicio la pone el sistema. Para finalizarlo, antes hay que notificarlo por mail.</p>
    <form id="fAv" novalidate><div class="rejilla">
      <label class="ancha">Tipo de aviso<select name="tipo">${asOpc(T)}</select></label>
      <label class="ancha" data-para="0 1 3 4"><span id="avProfRot">Profesional</span><input name="prof" list="asProfs" autocomplete="off" placeholder="Cuenta o apellido"></label>${asListaProf()}
      <label data-para="0 2 3 4"><span id="avOsRot">Obra social</span><select name="os">${asOpc(B.obras.map(x => x.nombre), "", "Elegí…")}</select></label>
      <label class="ancha" data-para="3 4"><span id="avAsuRot">Asunto</span><input name="asunto" maxlength="150"></label>
      <label class="ancha" data-para="3 4">Qué hay que comunicar<textarea name="detalle" rows="4" maxlength="2000"></textarea></label>
      <label data-para="0">Período (MM/AAAA)<input name="periodo" placeholder="11/2026" maxlength="7" inputmode="numeric"></label>
      <label data-para="1">Fecha de vencimiento de la matrícula<input type="date" name="vence"></label>
      <label data-para="2">Referente del financiador que informa<input name="ref_fin" maxlength="120"></label>
      <label data-para="2">Fecha de pago informada<input type="date" name="fecha_pago"></label>
    </div>${AS_PIE("Cargar aviso")}</form>`);
  const f = $("#fAv");
  const ver = () => { const i = String(T.indexOf(f.tipo.value)), libre = +i >= 3; $$("[data-para]", f).forEach(l => l.classList.toggle("oculto", !l.dataset.para.split(" ").includes(i)));
    $("#avProfRot").textContent = libre ? "Profesional (opcional)" : "Profesional"; $("#avOsRot").textContent = libre ? "Obra social (opcional)" : "Obra social"; $("#avAsuRot").textContent = i === "3" ? "Asunto (opcional)" : "Asunto"; };
  f.tipo.onchange = ver; ver();
  asEnvio(f, async d => {
    const i = T.indexOf(d.tipo), p = asProf(d.prof);
    if (i >= 3) {
      if (d.prof.trim() && !p) throw new Error("Elegí el profesional de la lista o dejá el campo vacío.");
      if (i === 4 && !d.asunto.trim()) throw new Error("Indicá el asunto del aviso.");
      if (d.detalle.trim().length < 10) throw new Error("Escribí lo que hay que comunicar (al menos 10 caracteres).");
    } else {
      if (i !== 2 && !p) throw new Error("Elegí un profesional de la lista.");
      if (i !== 1 && !d.os) throw new Error("Elegí la obra social.");
    }
    if (i === 0 && !/^(0[1-9]|1[0-2])\/20\d{2}$/.test(d.periodo)) throw new Error("El período debe tener el formato MM/AAAA.");
    const r = await api("/api/atencion/avisos", { json: { ...d, cuenta: p ? p.cuenta : "" } });
    cerrarModal(); toast(`Se cargó el aviso ${r.numero}`); AS.sub = "avisos"; asRecargar();
  });
}

function asFormDev() {
  const B = AS.bases;
  modal(`<h3>Nueva devolución de facturación</h3><p class="suave">La fecha de solicitud la pone el sistema. Se notifica por mail al profesional y se cierra al registrar el retiro.</p>
    <form id="fDv" novalidate><div class="rejilla">
      <label class="ancha">Profesional<input name="prof" list="asProfs" autocomplete="off" placeholder="Cuenta o apellido"></label>${asListaProf()}
      <label>Obra social<select name="os">${asOpc(B.obras.map(x => x.nombre), "", "Elegí…")}</select></label>
      <label>Período (MM/AAAA)<input name="periodo" placeholder="11/2026" maxlength="7" inputmode="numeric"></label>
      <label class="ancha">Motivo<textarea name="motivo" rows="3" maxlength="1000"></textarea></label>
    </div>${AS_PIE("Cargar devolución")}</form>`);
  asEnvio($("#fDv"), async d => {
    const p = asProf(d.prof);
    if (!p) throw new Error("Elegí un profesional de la lista.");
    if (!d.os) throw new Error("Elegí la obra social.");
    if (!/^(0[1-9]|1[0-2])\/20\d{2}$/.test(d.periodo)) throw new Error("El período debe tener el formato MM/AAAA.");
    if (d.motivo.trim().length < 5) throw new Error("Detallá el motivo de la devolución.");
    const r = await api("/api/atencion/devoluciones", { json: { cuenta: p.cuenta, os: d.os, periodo: d.periodo, motivo: d.motivo } });
    cerrarModal(); toast(`Se cargó la devolución ${r.numero}`); AS.sub = "dev"; asRecargar();
  });
}

// Cierra una o varias devoluciones: fecha de retiro + nombre y mail de quien retira (obligatorios, quedan como constancia).
function asFormRetiro(devs, volver) {
  const hoy = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10), min = devs.map(d => d.solicitud.slice(0, 10)).sort().pop();
  modal(`<h3>Registrar retiro${devs.length > 1 ? ` de ${devs.length} devoluciones` : ` · ${esc(devs[0].numero)}`}</h3>
    <p class="suave">Quedan cerradas y pasan al historial, con la constancia de cuándo y quién retiró.</p>
    <ul class="asRet">${devs.map(d => `<li><b>${esc(d.numero)}</b> ${esc(d.cuenta)} · ${esc(d.profesional)} <span class="suave">· ${esc(d.os)} · ${esc(d.periodo)}</span></li>`).join("")}</ul>
    <form id="fRet" novalidate><div class="rejilla">
      <label>Fecha de retiro<input type="date" name="fecha" value="${hoy}" max="${hoy}" min="${min}" required></label>
      <label>Nombre y apellido de quien retira<input name="nombre" maxlength="120" autocomplete="off" required></label>
      <label>Mail de quien retira<input type="email" name="mail" maxlength="160" autocomplete="off" required></label>
    </div>${AS_PIE("Registrar retiro", !!volver)}</form>`);
  if (volver) $("#asVolver").onclick = volver;
  asEnvio($("#fRet"), async x => {
    if (!x.fecha || x.fecha > hoy || x.fecha < min) throw new Error("La fecha de retiro no puede ser futura ni anterior a la solicitud.");
    if (x.nombre.trim().length < 3) throw new Error("Indicá el nombre y apellido de quien retira.");
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(x.mail.trim())) throw new Error("Indicá un mail válido de quien retira.");
    const r = await api("/api/atencion/devoluciones/retiro", { json: { ids: devs.map(d => d.id), fecha: x.fecha, nombre: x.nombre, mail: x.mail } });
    AS.devSel = new Set(); cerrarModal();
    toast(r.numeros.length > 1 ? `${r.numeros.length} devoluciones cerradas: pasan al historial` : "Devolución cerrada: pasa al historial"); asRecargar();
  });
}

function asVerDev(d) {
  const edita = asPuede() && !d.retiro, hoy = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const dato = (r, v) => `<div><dt>${esc(r)}</dt><dd>${esc(v || "—")}</dd></div>`;
  modal(`<div class="asCab"><h3>Devolución ${esc(d.numero)}</h3>${d.retiro ? `<span class="et ok">Retirada</span>` : `<span class="et info">En curso</span>`}</div>
    <dl class="detalleFila">${dato("Profesional", d.cuenta + " · " + d.profesional)}${dato("Obra social", d.os)}${dato("Período", d.periodo)}
      ${dato("Solicitud", asFecha(d.solicitud))}${dato("Retiro", asFecha(d.retiro))}${dato("Cargada por", d.creado_por)}
      ${dato("Notificada por mail", d.notif_fecha ? `${asFecha(d.notif_fecha)} · ${d.notif_mail} · ${d.notif_por}${asNotifOk(d) ? "" : " · el mail no salió"}` : "Pendiente")}
      ${d.retiro ? dato("Retiró", d.retira_nombre) + dato("Mail de quien retiró", d.retira_mail) + dato("Retiro registrado por", d.cerrado_por + (d.retiro_registrado ? " · " + asFecha(d.retiro_registrado) : "")) : ""}</dl>
    <p class="asTexto"><b>Motivo.</b> ${esc(d.motivo)}</p>
    <h3>Gestiones</h3>
    ${d.gestiones.length ? `<ul class="asLista">${d.gestiones.map(g => `<li><span>${asFecha(g.fecha)} · ${esc(g.usuario)}</span><p>${esc(g.texto)}</p></li>`).join("")}</ul>` : `<p class="suave">Sin gestiones registradas.</p>`}
    ${edita ? `<form id="fG" class="asEnLinea"><label>Nueva gestión (la fecha la pone el sistema)<textarea name="texto" rows="2" maxlength="1000" required></textarea></label><button class="btn primario">Agregar gestión</button></form>
      <p><button type="button" class="btn" id="devNot">${d.notif_fecha ? "Volver a notificar por mail…" : "Notificar por mail…"}</button>
        <button type="button" class="btn ok" id="devUno" ${asNotifOk(d) ? "" : "disabled"}>Registrar retiro…</button>
        <span class="suave">${asNotifOk(d) ? "Pide la fecha y el nombre y mail de quien retira." : "Para registrar el retiro, antes hay que notificar por mail."}</span></p>` : ""}
    <p id="asErr" class="error" role="alert"></p><div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`);
  if (!edita) return;
  const otra = async () => { await asRecargar(); const n = (await api("/api/atencion/devoluciones")).filas.find(x => x.id === d.id); if (n) asVerDev(n); };
  asEnvio($("#fG"), async x => { await api(`/api/atencion/devoluciones/${d.id}/gestiones`, { json: { texto: x.texto } }); toast("Gestión agregada"); await otra(); });
  $("#devUno").onclick = () => asFormRetiro([d], () => asVerDev(d));
  $("#devNot").onclick = () => asFormNotif("devolucion", d, () => asVerDev(d));
}

/* ───────────── Padrón de profesionales ───────────── */

VISTAS.as_padron = async () => {
  $("#subtitulo").textContent = "Base de profesionales de Atención al socio: de acá salen el mail del aviso de cierre y los datos de cada ticket.";
  const F = S.filtros;
  const d = await api("/api/atencion/profesionales?" + qs({ q: F.q }));
  const filas = F.sinMail ? d.filas.filter(p => !p.mail_ok) : d.filas;
  $("#vista").innerHTML = `${asSoloLectura()}
    <div id="asArca"></div>
    <div class="barra">
      <label>Buscar<input id="q" value="${esc(F.q || "")}" placeholder="Cuenta, nombre, CUIT, mail, especialidad…"></label>
      <label class="enLinea"><input type="checkbox" id="pSin" ${F.sinMail ? "checked" : ""}> Solo sin mail válido</label>
      <span class="suave">${miles(filas.length)} profesionales</span><span class="sep"></span>
      ${asPuede() ? `<button class="btn primario" id="pNuevo">+ Profesional</button>
        <button class="btn" id="pArca" ${d.arca ? "" : "disabled"} title="${d.arca ? "Consulta en ARCA, a través de Arcanum, a todos los profesionales con CUIT" : "La conexión con ARCA (Arcanum) no está configurada en el servidor"}">Actualizar datos fiscales (Arcanum)</button>` : ""}
      <a class="btn" href="/api/atencion/profesionales/exportar">Exportar Excel</a></div>
    ${tabla([{ k: "cuenta", t: "Cuenta" }, { k: "nombre", t: "Profesional" }, { k: "cuit", t: "CUIT" },
      { k: "resp_fiscal", t: "Resp. fiscal", f: p => esc(p.resp_fiscal || "") + (p.cat_monotributo ? ` <span class="et info">Cat. ${esc(p.cat_monotributo)}</span>` : "") },
      { k: "arca_estado", t: "Estado en ARCA", f: p => p.arca_estado ? `<span class="et ${p.arca_estado.toUpperCase() === "ACTIVO" ? "ok" : "avi"}">${esc(p.arca_estado)}</span>` : "" },
      { k: "arca_fecha", t: "Consultado", f: p => asFecha((p.arca_fecha || "").slice(0, 10)) },
      { k: "mail", t: "Mail", f: p => p.mail_ok ? esc(p.mail) : `<span class="et avi">${p.mail ? "No válido" : "Falta"}</span> ${esc(p.mail || "")}` },
      { k: "telefono", t: "Teléfono" }, { k: "especialidad", t: "Especialidad" }, { k: "arancel", t: "Arancel" }, { k: "perfil", t: "Perfil" }], filas,
    { vacio: F.q || F.sinMail ? "Ningún profesional coincide con la búsqueda." : "Todavía no hay profesionales: importá el Excel desde Configuración o agregalos de a uno.",
      acciones: p => asPuede() ? `<button class="btn mini ico-solo" data-prof="${p.id}" title="Modificar" aria-label="Modificar">${ICO_LAPIZ}</button>` : "" })}`;
  $("#q").oninput = conDemora(e => { F.q = e.target.value; VISTAS.as_padron().then(() => { const i = $("#q"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }).catch(fallo); });
  $("#pSin").onchange = e => { F.sinMail = e.target.checked; asRecargar(); };
  const form = p => {
    const c = (rot, k, extra = "") => `<label>${rot}<input name="${k}" value="${esc(p ? p[k] || "" : "")}" ${extra}></label>`;
    modal(`<h3>${p ? "Modificar profesional" : "Nuevo profesional"}</h3>
      <p class="suave">Cada cambio queda en la auditoría con el dato anterior y el nuevo.${p ? " Si cambiás cuenta, nombre o especialidad, se actualizan también sus tickets abiertos." : ""}</p>
      <form id="fPr" novalidate><div class="rejilla">
        ${c("Cuenta", "cuenta", `maxlength="20" required`)}<label class="ancha">Nombre<input name="nombre" maxlength="160" required value="${esc(p ? p.nombre : "")}"></label>
        ${c("CUIT (11 dígitos)", "cuit", `maxlength="13" inputmode="numeric"`)}
        <label>Responsabilidad fiscal<select name="resp_fiscal">${asOpc([...new Set(["Monotributo", "Responsable Inscripto", "Exento", p && p.resp_fiscal].filter(Boolean))], p ? p.resp_fiscal : "", "Sin dato")}</select></label>
        ${p && d.arca ? `<div class="asCampoBtn"><button type="button" class="btn" id="pArcaUno">Consultar en ARCA</button></div>` : ""}
        ${c("Mail", "mail", `type="email" maxlength="200"`)}${c("Teléfono", "telefono", `maxlength="60"`)}
        ${c("Especialidad", "especialidad", `maxlength="120"`)}${c("Arancel", "arancel", `maxlength="10"`)}${c("Perfil", "perfil", `maxlength="60"`)}
      </div><p id="pArcaRes" class="suave" role="status"></p>${AS_PIE("Guardar")}</form>`);
    const f = $("#fPr");
    if ($("#pArcaUno")) $("#pArcaUno").onclick = async e => {
      e.target.disabled = true; $("#pArcaRes").textContent = "Consultando en ARCA…";
      try {
        const r = await api(`/api/atencion/profesionales/${p.id}/arca`, { method: "POST" });
        if (r.resp_fiscal) { if (![...f.resp_fiscal.options].some(o => o.value === r.resp_fiscal)) f.resp_fiscal.add(new Option(r.resp_fiscal)); f.resp_fiscal.value = r.resp_fiscal; }
        $("#pArcaRes").textContent = `ARCA: ${r.razon_social || "sin nombre"} · ${r.resp_fiscal || "no informa condición frente al IVA"}${r.categoria_monotributo ? " · categoría " + r.categoria_monotributo : ""}${r.estado ? " · clave " + r.estado : ""}${r.observacion ? " · " + r.observacion : ""}. ${r.cambio ? "Se guardó la nueva responsabilidad fiscal." : "Datos fiscales guardados."}`;
        p.resp_fiscal = r.resp_fiscal || p.resp_fiscal;
        asRecargar();
      } catch (err) { $("#pArcaRes").textContent = err.message; }
      e.target.disabled = false;
    };
    asEnvio(f, async x => {
      await api(p ? "/api/atencion/profesionales/" + p.id : "/api/atencion/profesionales", { method: p ? "PUT" : "POST", json: x });
      cerrarModal(); toast(p ? "Profesional modificado" : "Profesional agregado"); AS.bases = null; asRecargar();
    });
  };
  if ($("#pNuevo")) $("#pNuevo").onclick = () => form(null);
  $$("[data-prof]").forEach(b => b.onclick = () => form(d.filas.find(p => p.id === +b.dataset.prof)));
  // Actualización masiva desde ARCA: corre en el servidor y acá se muestra el avance
  const lista = (tit, xs, f) => xs.length ? `<details><summary>${esc(tit)}</summary><ul>${xs.map(x => `<li>${f(x)}</li>`).join("")}</ul></details>` : "";
  const seguir = async () => {
    let job;
    try { job = (await api("/api/atencion/profesionales/arca")).job; } catch (e) { return; }
    const caja = $("#asArca");
    if (!job || !caja || S.sec !== "as_padron") return;
    if (job.estado === "corriendo") {
      caja.innerHTML = `<div class="aviso info" role="status"><span class="girando" aria-hidden="true"></span>Consultando en ARCA: ${miles(job.hechos)} de ${miles(job.total)} profesionales…<progress class="asProg" max="${job.total || 1}" value="${job.hechos}"></progress></div>`;
      if ($("#pArca")) $("#pArca").disabled = true;
      S.pollBot = setTimeout(seguir, 2000);
      return;
    }
    caja.innerHTML = `<div class="aviso ${job.estado === "error" ? "mal" : "ok"}">${job.estado === "error" ? "La actualización desde ARCA se interrumpió: " + esc(job.error) + ". " : "Actualización desde ARCA terminada. "}
      Consultados: ${miles(job.hechos)} de ${miles(job.total)} · responsabilidad fiscal modificada: ${miles(job.n_cambios)} · sin dato en ARCA: ${miles(job.n_sin_datos)} · con error: ${miles(job.n_errores)} · sin CUIT válido: ${miles(job.sin_cuit)}.
      ${lista("Ver los modificados", job.cambios, x => `${esc(x.cuenta)} · ${esc(x.profesional)}: ${esc(x.antes || "sin dato")} → ${esc(x.despues)}`)}
      ${lista("Ver los que ARCA no informa", job.sin_datos, x => `${esc(x.cuit)} · ${esc(x.profesional)}: ${esc(x.motivo)}`)}
      ${lista("Ver los errores", job.errores, x => `${esc(x.cuit)} · ${esc(x.profesional)}: ${esc(x.motivo)}`)}</div>`;
    if (seguir.corria) { seguir.corria = false; asRecargar(); }
  };
  if ($("#pArca")) $("#pArca").onclick = async () => {
    if (!await confirmar("¿Consultar en ARCA a todos los profesionales con CUIT? Actualiza responsabilidad fiscal, categoría de monotributo y estado de la clave. Antes se hace una copia de seguridad. Puede tardar varios minutos.", "Actualizar")) return;
    try { await api("/api/atencion/profesionales/arca", { method: "POST" }); seguir.corria = true; seguir(); } catch (err) { fallo(err); }
  };
  clearTimeout(S.pollBot);
  const { job } = await api("/api/atencion/profesionales/arca");
  if (job) { seguir.corria = job.estado === "corriendo"; seguir(); }
};

/* ───────────── Configuración (operador de Atención al socio y administrador) ───────────── */

VISTAS.as_config = async () => {
  $("#subtitulo").textContent = "Bases, áreas, personas, categorías, feriados y correo de Atención al socio.";
  const c = await api("/api/atencion/config");
  const areas = c.areas.map(a => a.nombre);
  let mails = null;
  if (S.me.rol === "admin") mails = (await api("/api/atencion/mails")).filas;
  $("#vista").innerHTML = `
    <div class="pasos">
      <div class="tarjeta"><h3>Base de profesionales</h3><p class="suave">${miles(c.profesionales)} profesionales cargados${c.sin_mail ? ` · ${miles(c.sin_mail)} sin mail válido (no reciben el aviso de cierre)` : ""}.
        Excel con cuenta, nombre, mail, especialidad. Actualiza por cuenta; no borra.</p>
        <div class="fila"><input type="file" id="aProf" accept=".xlsx"><button class="btn primario" data-imp="profesionales" data-de="aProf">Importar</button></div></div>
      <div class="tarjeta"><h3>Personas por área</h3><p class="suave">${miles(c.personas.length)} personas en ${areas.length} áreas. Excel con las columnas Persona, Cargo, Area y Mail (opcional).</p>
        <div class="fila"><input type="file" id="aPer" accept=".xlsx"><button class="btn primario" data-imp="personas" data-de="aPer">Importar</button></div></div>
      <div class="tarjeta"><h3>Correo y alertas</h3>
        <p class="suave">${c.mail_configurado ? `Los mails salen desde ${esc(c.mail_desde)}.` : "El envío de mails no está configurado: lo define el administrador del servidor (variables SMTP en Easypanel). Mientras tanto, cada mail queda anotado como no enviado."}</p>
        <form id="fJ" class="fila"><label>Mail de la jefatura (recibe las alertas de vencimiento)<input name="mail" type="email" value="${esc(c.jefatura_mail)}" placeholder="jefatura@…"></label><button class="btn primario">Guardar</button></form>
        ${c.mail_configurado ? `<form id="fMP" class="fila asSep"><label>Enviar un mail de prueba a<input name="para" type="email" required placeholder="tu@mail…"></label><button class="btn">Enviar prueba</button></form><p id="mpRes" class="suave" role="status"></p>` : ""}
        <p class="suave">Las obras sociales y sus referentes se toman del Portal de presentación.</p></div>
    </div>
    <div class="barra"><h3 class="sinMargen">Personas</h3><span class="sep"></span><button class="btn" id="cArea">+ Área</button><button class="btn primario" id="cPer">+ Persona</button></div>
    ${tabla([{ k: "area", t: "Área" }, { k: "nombre", t: "Persona" }, { k: "cargo", t: "Cargo" }, { k: "mail", t: "Mail", f: p => p.mail ? esc(p.mail) : `<span class="et avi">Falta</span>` },
      { k: "activo", t: "Estado", f: p => p.activo ? `<span class="et ok">Activa</span>` : `<span class="et mal">Inactiva</span>` }], c.personas,
    { vacio: "Todavía no hay personas cargadas: importá el Excel o agregalas una por una.", acciones: p => `<button class="btn mini ico-solo" data-per="${p.id}" title="Editar" aria-label="Editar">${ICO_LAPIZ}</button>` })}
    <div class="barra asSep"><h3 class="sinMargen">Categorías y área referente</h3><span class="sep"></span><button class="btn primario" id="cCat">+ Categoría</button></div>
    ${tabla([{ k: "nombre", t: "Categoría" }, { k: "area", t: "Área referente" }, { k: "activo", t: "Estado", f: p => p.activo ? `<span class="et ok">Activa</span>` : `<span class="et mal">Inactiva</span>` }], c.categorias,
    { acciones: p => `<button class="btn mini ico-solo" data-cat="${p.id}" title="Editar" aria-label="Editar">${ICO_LAPIZ}</button>` })}
    <div class="barra asSep"><h3 class="sinMargen">Feriados (no cuentan para los plazos)</h3><span class="sep"></span>
      <form id="fF" class="fila"><label>Fecha<input type="date" name="fecha" required></label><label>Nombre<input name="nombre" maxlength="80"></label><button class="btn primario">Agregar</button></form></div>
    ${tabla([{ k: "fecha", t: "Fecha", f: f => asFecha(f.fecha) }, { k: "nombre", t: "Feriado" }], c.feriados.map(f => ({ ...f, id: f.fecha })),
    { vacio: "Sin feriados cargados.", acciones: f => `<button class="btn mini ico-solo peligro" data-fer="${esc(f.fecha)}" title="Quitar" aria-label="Quitar">${ICO_TACHO}</button>` })}
    ${mails ? `<div class="barra asSep"><h3 class="sinMargen">Registro de mails</h3></div>${tabla([{ k: "fecha", t: "Fecha", f: m => asFecha(m.fecha) }, { k: "ref", t: "Ref." }, { k: "para", t: "Para" }, { k: "asunto", t: "Asunto" },
      { k: "estado", t: "Estado", f: m => `<span class="et ${m.estado === "enviado" ? "ok" : "avi"}">${esc(m.estado)}</span>` }, { k: "error", t: "Motivo del error" }], mails, { vacio: "Todavía no se generó ningún mail." })}` : ""}`;
  $$("#vista .tabla").forEach(t => t.classList.add("tablaCorta"));
  $$("[data-imp]").forEach(b => b.onclick = async () => {
    const arch = $("#" + b.dataset.de).files[0];
    if (!arch) return toast("Elegí el archivo Excel", true);
    b.disabled = true;
    try {
      const r = await subir("/api/atencion/importar/" + b.dataset.imp, {}, arch);
      toast(b.dataset.imp === "personas" ? `${r.personas} personas importadas` : `${miles(r.profesionales)} profesionales (${miles(r.nuevos)} nuevos)` + (r.repetidas.length ? ` · ${r.repetidas.length} cuentas repetidas: quedó una fila de cada una` : "") + (r.sin_mail_valido ? ` · ${r.sin_mail_valido} sin mail válido` : ""));
      asRecargar();
    } catch (e) { fallo(e); b.disabled = false; }
  });
  const guardar = async (que, d, msg) => { await api("/api/atencion/config/" + que, { json: d }); cerrarModal(); toast(msg); asRecargar(); };
  asEnvio($("#fJ"), d => guardar("jefatura", d, "Mail de la jefatura guardado"));
  asEnvio($("#fF"), d => guardar("feriado", d, "Feriado agregado"));
  if ($("#fMP")) $("#fMP").onsubmit = async e => {
    e.preventDefault();
    const b = e.target.querySelector("button"), res = $("#mpRes");
    b.disabled = true; res.className = "suave"; res.textContent = "Enviando…";
    try {
      const r = await api("/api/atencion/mail-prueba", { json: { para: e.target.para.value } });
      res.className = r.enviado ? "aviso ok" : "aviso mal";
      res.textContent = r.enviado ? `El servidor de correo aceptó el mail para ${r.para}. Revisá esa casilla (también el correo no deseado).` : r.error;
    } catch (err) { res.className = "aviso mal"; res.textContent = err.message; }
    b.disabled = false;
  };
  $$("[data-fer]").forEach(b => b.onclick = () => guardar("feriado", { fecha: b.dataset.fer, quitar: true }, "Feriado quitado").catch(fallo));
  const estado = x => x ? `<label>Estado<select name="activo"><option value="1">Activa</option><option value="" ${x.activo ? "" : "selected"}>Inactiva</option></select></label>` : "";
  const formPer = p => {
    modal(`<h3>${p ? "Editar persona" : "Nueva persona"}</h3><form id="fP"><div class="rejilla">
      <label>Área<select name="area">${asOpc(areas, p ? p.area : "")}</select></label><label>Nombre<input name="nombre" required maxlength="160" value="${esc(p ? p.nombre : "")}"></label>
      <label>Cargo<input name="cargo" maxlength="60" value="${esc(p ? p.cargo : "")}"></label><label>Mail (para las alertas)<input name="mail" type="email" value="${esc(p ? p.mail : "")}"></label>${estado(p)}
    </div>${AS_PIE("Guardar")}</form>`);
    asEnvio($("#fP"), d => guardar("persona", { ...d, id: p ? p.id : null, activo: p ? !!d.activo : true }, "Persona guardada"));
  };
  const formCat = k => {
    modal(`<h3>${k ? "Editar categoría" : "Nueva categoría"}</h3><form id="fK"><div class="rejilla">
      <label class="ancha">Categoría<input name="nombre" required maxlength="200" value="${esc(k ? k.nombre : "")}"></label><label>Área referente<select name="area">${asOpc(areas, k ? k.area : "")}</select></label>${estado(k)}
    </div><p class="suave">El cambio vale para los tickets nuevos; los ya cargados conservan su área.</p>${AS_PIE("Guardar")}</form>`);
    asEnvio($("#fK"), d => guardar("categoria", { ...d, id: k ? k.id : null, activo: k ? !!d.activo : true }, "Categoría guardada"));
  };
  $("#cPer").onclick = () => formPer(null);
  $("#cCat").onclick = () => formCat(null);
  $$("[data-per]").forEach(b => b.onclick = () => formPer(c.personas.find(p => p.id === +b.dataset.per)));
  $$("[data-cat]").forEach(b => b.onclick = () => formCat(c.categorias.find(p => p.id === +b.dataset.cat)));
  $("#cArea").onclick = () => {
    modal(`<h3>Nueva área</h3><form id="fAr"><label>Nombre del área<input name="nombre" required maxlength="80"></label>${AS_PIE("Guardar")}</form>`);
    asEnvio($("#fAr"), d => guardar("area", d, "Área agregada"));
  };
};

/* Auditoría de la sección (solo administrador): la auditoría general, filtrada por las gestiones de Atención al socio. */
VISTAS.as_auditoria = async () => {
  if (S.filtros.accion === undefined) S.filtros.accion = "atencion";
  await VISTAS.auditoria();
  $("#subtitulo").textContent = "Quién hizo cada cosa en Atención al socio. Los registros no se pueden modificar ni borrar.";
};
