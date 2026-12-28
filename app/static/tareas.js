"use strict";
/* Seguimiento de tareas: panel del equipo con ranking, tareas de cada colaboradora, gestión del jefe o coordinador
   y esquema mensual del proceso de facturación. */

const TA_SECCIONES = [["ta_panel", "Panel del equipo"], ["ta_mias", "Mis tareas"], ["ta_fin", "Finalizadas"], ["ta_gestion", "Gestión del equipo"],
  ["ta_esquema", "Esquema mensual"], ["ta_config", "Configuración"]];
const TA = { yo: null, area: null, garea: "", vuelve: null };
const taVisibles = () => TA_SECCIONES.filter(([id]) => id === "ta_config" ? S.me.rol === "admin" : id === "ta_gestion" || id === "ta_esquema" ? !!(TA.yo && TA.yo.es_jefe) : true);
const taYo = async () => { TA.yo = await api("/api/tareas/yo"); contadores(); return TA.yo; };
const taTile = (rot, val, pie, clase = "") => `<div class="asTile ${clase}"><span>${esc(rot)}</span><b>${val}</b><small>${esc(pie)}</small></div>`;
const taDia = f => f ? `${f.slice(8, 10)}/${f.slice(5, 7)}/${f.slice(0, 4)}` : "—";
const taEstr = n => `<span class="asEstr" data-v="${n || 0}" role="img" aria-label="${n ? String(n).replace(".", ",") + " de 5 estrellas" : "sin puntaje"}">${[1, 2, 3, 4, 5].map(i => `<i class="${n && i <= Math.round(n) ? "si" : ""}">★</i>`).join("")}</span>`;
const taSvg = (clase, rotulo, trazo) => `<svg class="taIco ${clase}" viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label="${rotulo}"><title>${rotulo}</title>${trazo}</svg>`;
const ICO_URGENTE = taSvg("urg", "Urgente", `<path d="M9 1.5 3.5 9H8l-1 5.5L12.5 7H8z"/>`);
const ICO_ALERTA = taSvg("alerta", "Próxima a vencer", `<path d="M8 2.2 14.3 13H1.7z"/><path d="M8 6.5v3.2M8 11.4v.1"/>`);
const ICO_ALARMA = taSvg("alarma", "Vencida", `<path d="M4 11.5V7.3a4 4 0 0 1 8 0v4.2l1.2 1.3H2.8z"/><path d="M6.6 14.3a1.5 1.5 0 0 0 2.8 0M2.3 4.2 3.8 2.6M13.7 4.2l-1.5-1.6"/>`);
const ICO_ALDIA = taSvg("aldia", "En plazo", `<circle cx="8" cy="8" r="6.2"/><path d="M8 4.6V8l2.3 1.5"/>`);
const taVence = t => !t.abierta ? "—" : `${t.vencida ? ICO_ALARMA : t.restan <= 2 ? ICO_ALERTA : ICO_ALDIA}<span class="et ${t.vencida || t.restan === 0 ? "mal" : t.restan <= 2 ? "info" : "gris"}" data-v="${t.restan}">${esc(t.vence_txt)}</span>`;
const taEstado = t => `<span class="et ${t.estado === "Finalizada" ? "ok" : t.estado === "Nueva" ? "info" : t.estado === "Anulada" ? "mal" : "gris"}">${esc(t.estado)}</span>`;
const taBarra = (pct, clase = "") => `<svg class="taBar ${clase}" viewBox="0 0 100 6" preserveAspectRatio="none" role="img" aria-label="${pct}%"><rect class="fondo" width="100" height="6"></rect><rect class="lleno" width="${Math.max(0, Math.min(100, pct))}" height="6"></rect></svg>`;
const taTitulo = t => `${t.urgente ? ICO_URGENTE : ""}<b>${esc(t.titulo)}</b>${t.solicitud ? `<small>${esc(t.solicitud)} solicitada · esperando respuesta</small>` : t.pasos ? `<small>Paso ${t.paso} de ${t.pasos}${t.paso_txt ? ": " + esc(t.paso_txt.toLowerCase()) : ""}</small>` : ""}`;
const taDesvio = t => t.desvio == null ? "—" : t.desvio < 0 ? `<span class="et ok">${-t.desvio} día${t.desvio === -1 ? "" : "s"} antes</span>` : t.desvio === 0 ? `<span class="et ok">En término</span>` : `<span class="et mal">${t.desvio} día${t.desvio === 1 ? "" : "s"} de demora</span>`;
const taDur = s => s == null ? "—" : (s / 86400 < 1 ? "Menos de 1 día hábil" : `${(s / 86400).toFixed(1).replace(".", ",").replace(",0", "")} días hábiles`);
const taSinEquipo = () => TA.yo && !TA.yo.miembro ? `<div class="aviso info">Tu usuario todavía no está vinculado a una persona del equipo${S.me.rol === "admin" ? ": hacelo en Configuración" : ": pedile al administrador que lo vincule"}. Hasta entonces no se te pueden asignar tareas${S.me.rol === "supervisor" ? " ni podés asignarlas" : ""}.</div>` : "";
const taClic = (sel, volver) => $$(sel).forEach(tr => { if (tr.dataset.id) { tr.classList.add("clic"); tr.onclick = e => { if (!e.target.closest("button")) taDetalle(+tr.dataset.id, volver); }; } });
const taHoy = () => asIso(new Date());

/* ───────────── Panel del equipo ───────────── */

VISTAS.ta_panel = async () => {
  $("#subtitulo").textContent = "Lo ve todo el equipo. Los plazos corren en días hábiles.";
  await taYo();
  const p = await api("/api/tareas/panel?" + qs({ area: TA.area === null ? "" : TA.area || "*" })), i = p.indicadores;
  const chip = (val, txt, activo) => `<button class="btn mini ${activo ? "primario" : ""}" data-tarea="${esc(val)}">${esc(txt)}</button>`;
  const rk = p.ranking.filter(r => r.finalizadas).concat(p.ranking.filter(r => !r.finalizadas));
  const nombreT = t => (t.urgente ? ICO_URGENTE : "") + (t.oculta ? `<span class="suave">Tarea reservada</span>` : `<b>${esc(t.titulo)}</b>`);
  $("#vista").innerHTML = `${taSinEquipo()}
    ${p.areas.length > 1 ? `<div class="barra">${chip("*", "Todas las áreas", !p.area)}${p.areas.map(a => chip(a, a, p.area === a)).join("")}</div>` : ""}
    <div class="asTiles taTiles">${taTile("En curso", i.en_curso, i.nuevas ? `${i.nuevas} nueva${i.nuevas === 1 ? "" : "s"} sin abrir` : "Ninguna sin abrir")}
      ${taTile("Vencen esta semana", i.semana, "Próximos 5 días hábiles")}${taTile("Vencidas", i.vencidas, "Pasaron el tope", i.vencidas ? "mal" : "")}
      ${taTile("En término", i.pct == null ? "—" : i.pct + "%", i.finalizadas ? `${i.en_termino} de ${i.finalizadas} finalizadas este mes` : "Sin finalizadas este mes")}</div>
    <div class="asDos"><div class="tarjeta fpPanT"><h3>Ranking del mes</h3>
      ${tabla([{ k: "puesto", t: "", f: r => r.puesto ? `<span class="taPos p${Math.min(r.puesto, 4)}">${r.puesto}</span>` : "" }, { k: "nombre", t: "Colaboradora", f: r => `<b>${esc(r.nombre)}</b>` },
        { k: "finalizadas", t: "Finalizadas", num: true }, { k: "demoradas", t: "Con demora", num: true, f: r => r.demoradas ? `<span class="et mal">${r.demoradas}</span>` : "—" },
        { k: "puntaje", t: "Puntaje", f: r => r.puntaje == null ? `<span class="suave">—</span>` : taEstr(r.puntaje) }],
      rk.map(r => ({ ...r, id: "" })), { vacio: "Todavía no hay personas vinculadas al equipo." })}
      <details class="taAyuda"><summary>Cómo se puntúa</summary>Cada tarea finalizada suma estrellas: 5 antes del tope, 4 el día del tope, 3 hasta un día hábil de demora, 2 hasta tres y 1 con más de tres. El puntaje es el promedio del mes.</details></div>
    <div class="tarjeta fpPanT" id="taProx"><h3>Próximas a vencer</h3>
      ${tabla([{ k: "titulo", t: "Tarea", f: nombreT }, { k: "asignado_nombre", t: "Colaboradora" }, { k: "vence", t: "Vence", f: taVence }],
      p.proximas.map(t => ({ ...t, id: t.id || "" })), { vacio: "No hay tareas en curso." })}</div></div>
    <div class="tarjeta fpPanT" id="taNuevas"><h3>Tareas nuevas por colaboradora</h3><p class="suave">De la más nueva a la más vieja. Un clic en el encabezado de una columna la ordena; otro clic invierte el orden.</p>
      ${tabla([{ k: "asignado_nombre", t: "Colaboradora", f: t => `<b>${esc(t.asignado_nombre)}</b>` }, { k: "titulo", t: "Tarea", f: t => t.oculta ? `<span class="suave">Tarea reservada</span>` : esc(t.titulo) },
        { k: "creada", t: "Asignada", f: t => `<span data-v="${esc(t.creada)}">${asFecha(t.creada)}</span>` }, { k: "tope", t: "Tope", f: t => taDia(t.tope) }, { k: "estado", t: "Estado", f: taEstado }],
      p.nuevas.map(t => ({ ...t, id: t.id || "" })), { vacio: "No se asignaron tareas en los últimos días." })}</div>`;
  $$("[data-tarea]").forEach(b => b.onclick = () => { TA.area = b.dataset.tarea === "*" ? "" : b.dataset.tarea; asRecargar(); });
  taClic("#taProx tbody tr, #taNuevas tbody tr");
};

/* ───────────── Mis tareas y finalizadas ───────────── */

const taColsPend = quien => [{ k: "titulo", t: "Tarea", f: t => `${taTitulo(t)}` }, ...(quien ? [{ k: "asignado_nombre", t: "Colaboradora" }] : []),
  { k: "tope", t: "Tope", f: t => taDia(t.tope) }, { k: "vence", t: "Vence", f: taVence }];
const taColsFin = [{ k: "titulo", t: "Tarea", f: t => `<b>${esc(t.titulo)}</b>` }, { k: "finalizada", t: "Cerrada", f: t => taDia(t.finalizada) },
  { k: "desvio", t: "Resultado", f: t => t.estado === "Finalizada" ? taDesvio(t) : taEstado(t) }, { k: "estrellas", t: "Estrellas", f: t => t.estado === "Finalizada" ? taEstr(t.estrellas) : "—" }];

VISTAS.ta_mias = async () => {
  $("#subtitulo").textContent = "Tus tareas pendientes. Un clic en la fila abre la tarea para gestionarla.";
  const y = await taYo(), r = await api("/api/tareas/mias"), fs = r.filas;
  const sem = fs.filter(t => !t.vencida && t.restan <= 5).length;
  $("#vista").innerHTML = `${taSinEquipo()}<div class="asTiles taTiles">${taTile("Pendientes", fs.length, y.nuevas ? `${y.nuevas} nueva${y.nuevas === 1 ? "" : "s"} sin abrir` : "Ninguna sin abrir")}
      ${taTile("Vencen esta semana", sem, "Próximos 5 días hábiles")}${taTile("Vencidas", y.vencidas, "Pasaron el tope", y.vencidas ? "mal" : "")}
      <div class="asTile"><span>Mi puntaje del mes</span><b>${taEstr(r.puntaje.estrellas)}</b><small>${r.puntaje.finalizadas ? `${r.puntaje.finalizadas} finalizada${r.puntaje.finalizadas === 1 ? "" : "s"} este mes` : "Sin finalizadas este mes"}</small></div></div>
    ${r.orden ? `<p class="suave">Están en el orden de prioridad que fijó ${esc(r.orden.por)} el ${asFecha(r.orden.fecha)}: empezá por la primera.</p>` : ""}
    ${tabla([{ k: "pos", t: "Prioridad", f: t => `<span class="taPos">${t.pos}</span>` }, ...taColsPend(false)], fs.map((t, n) => ({ ...t, pos: n + 1 })), { vacio: "No tenés tareas pendientes.", acciones: () => `<button class="btn mini">Gestionar</button>` })}`;
  taClic("#vista tbody tr"); $$("#vista tbody .btn").forEach(b => b.onclick = () => taDetalle(+b.closest("tr").dataset.id));
};

VISTAS.ta_fin = async () => {
  $("#subtitulo").textContent = "Tus tareas cerradas. Un clic en la fila muestra el detalle y la trazabilidad.";
  await taYo();
  const r = await api("/api/tareas/mias?estado=finalizadas");
  $("#vista").innerHTML = tabla(taColsFin, r.filas, { vacio: "Todavía no finalizaste tareas." });
  taClic("#vista tbody tr");
};

/* ───────────── La tarea ───────────── */

async function taDetalle(id, volver) {
  TA.vuelve = volver || null;
  const d = await api("/api/tareas/tarea/" + id), t = d.tarea, pend = d.solicitudes.find(s => s.estado === "Pendiente");
  const dato = (r, v) => `<div><span>${esc(r)}</span><b>${v}</b></div>`;
  const sig = t.paso + 1;
  modal(`<div class="asCab"><h3>${esc(t.titulo)}</h3>${taEstado(t)}${t.urgente && t.abierta ? `<span class="et mal">${ICO_URGENTE}Urgente</span>` : ""}<span class="suave">${esc(t.numero)}</span></div>
    <div class="taDatos">${dato("Asignada a", esc(t.asignado_nombre))}${dato("Asignó", esc(t.asignado_por_nombre))}${dato("Asignada", t.asignado_por === "sistema" ? taDia(t.creada) : asFecha(t.creada))}
      ${dato("Tope", taDia(t.tope) + (t.tope !== t.tope_original ? ` <small>(original ${taDia(t.tope_original)})</small>` : ""))}
      ${t.abierta ? dato("Vence", taVence(t)) : t.estado === "Finalizada" ? dato("Resultado", taDesvio(t) + " " + taEstr(t.estrellas)) : dato("Cerrada", taDia(t.finalizada))}
      ${t.estado === "Finalizada" ? dato("Tiempo total", taDur(t.duracion)) : ""}${t.abierta ? dato("Tiempo usado", taBarra(t.usado, t.vencida ? "mal" : t.usado >= 75 ? "medio" : "")) : ""}
      ${dato("Tipo", t.tipo === "Mensual" ? "Mensual de facturación" : t.tipo === "Derivación" ? "Derivación de Atención al socio" : "Puntual")}${dato("Quién la ve", t.reservada ? "Solo quien la tiene asignada" : "Todo el equipo")}</div>
    ${t.detalle ? `<p class="aviso info">${esc(t.detalle)}</p>` : ""}${t.cierre ? `<p class="suave"><b>${t.estado === "Finalizada" ? "Nota de cierre" : "Motivo"}:</b> ${esc(t.cierre)}</p>` : ""}
    ${pend ? `<div class="aviso">${esc(pend.tipo)} solicitada el ${asFecha(pend.fecha)}${pend.tope_pedido ? ` · pide tope ${taDia(pend.tope_pedido)}` : ""}: esperando la respuesta del jefe o coordinador.<br>${esc(pend.motivo)}</div>` : ""}
    ${d.pasos.length ? `<h3>Avance del proceso</h3><ul class="taPasos">${d.pasos.map((p, n) => `<li class="${n < t.paso ? "hecho" : ""}"><span>${n + 1} · ${esc(p)}</span><span class="et ${n < t.paso ? "ok" : "gris"}">${n < t.paso ? "Hecho" : "Pendiente"}</span></li>`).join("")}</ul>` : ""}
    ${t.abierta && (d.mia || d.conduce) ? `<div class="barra taAcc">
      ${d.pasos.length ? `<button class="btn ${sig === d.pasos.length ? "ok" : "primario"}" id="taPaso">${sig === d.pasos.length ? "Finalizar: presentada en el portal" : "Marcar: " + esc(d.pasos[t.paso].toLowerCase())}</button>` : `<button class="btn ok" id="taFin">Finalizar tarea</button>`}
      <button class="btn" id="taNota">Registrar avance</button>
      ${d.mia && !pend ? `<button class="btn" id="taPro">Solicitar prórroga</button><button class="btn" id="taRea">Solicitar reasignación</button>` : ""}
      ${d.conduce ? `<span class="fpSep"></span><button class="btn" id="taTope">Cambiar tope</button><button class="btn" id="taPasar">Reasignar</button><button class="btn" id="taUrg">${t.urgente ? "Quitar urgencia" : "Marcar urgente"}</button><button class="btn" id="taPri">Prioridades</button><button class="btn" id="taVis">${t.reservada ? "Compartir con el equipo" : "Reservar"}</button><button class="btn peligro" id="taAnu">Anular</button>` : ""}</div>` : ""}
    <h3>Trazabilidad</h3><ul class="asTraza">${d.eventos.map(e => `<li><b>${esc(e.tipo)}</b><span>${asFecha(e.fecha)} · ${esc(e.usuario_nombre)}${e.anterior ? ` · en ${esc(e.numero)}, antes de la reasignación` : ""}</span>${e.detalle ? `<p>${esc(e.detalle)}</p>` : ""}</li>`).join("")}</ul>
    <div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`);
  $$("#modalCaja [data-cerrar]").forEach(b => b.addEventListener("click", () => { taYo(); TA.vuelve ? TA.vuelve() : asRecargar(); }));
  const hecho = async (msg, cerrar) => { toast(msg); if (cerrar) { cerrarModal(); await taYo(); TA.vuelve ? TA.vuelve() : asRecargar(); } else taDetalle(id, volver); };
  const form = (titulo, campos, boton, fn) => {
    modal(`<h3>${esc(titulo)}</h3><p class="suave">${esc(t.titulo)} · tope ${taDia(t.tope)}</p><form id="fTa"><div class="rejilla">${campos}</div>
      <p id="asErr" class="error" role="alert"></p><div class="pie"><button type="button" class="btn" id="taVolver">Volver a la tarea</button><button class="btn primario">${esc(boton)}</button></div></form>`);
    $("#taVolver").onclick = () => taDetalle(id, volver);
    asEnvio($("#fTa"), fn);
  };
  const on = (sel, fn) => { const b = $(sel); if (b) b.onclick = fn; };
  on("#taPaso", () => form(sig === d.pasos.length ? "Finalizar: presentada en el portal de la obra social" : "Marcar: " + d.pasos[t.paso].toLowerCase(),
    `<label class="ancha">Nota (opcional)<textarea name="texto" rows="3" maxlength="1000"></textarea></label>`, sig === d.pasos.length ? "Finalizar tarea" : "Marcar como hecho",
    async v => { const r = await api(`/api/tareas/tarea/${id}/avance`, { json: { paso: sig, texto: v.texto } }); r.finalizada ? hecho(`Tarea finalizada: ${r.estrellas} estrella${r.estrellas === 1 ? "" : "s"}.`, true) : hecho("Avance registrado."); }));
  on("#taFin", () => form(t.tipo === "Derivación" ? "Responder y finalizar" : "Finalizar tarea", `<label class="ancha">${t.tipo === "Derivación" ? "Respuesta para Atención al socio (queda registrada en el ticket)" : "Qué se hizo (opcional)"}<textarea name="nota" rows="${t.tipo === "Derivación" ? 5 : 3}" maxlength="1000"></textarea></label>`, "Finalizar tarea",
    async v => { const r = await api(`/api/tareas/tarea/${id}/finalizar`, { json: v }); hecho(`Tarea finalizada: ${r.estrellas} estrella${r.estrellas === 1 ? "" : "s"}.${r.ticket ? ` La respuesta quedó en el ticket ${r.ticket}.` : ""}`, true); }));
  on("#taNota", () => form("Registrar avance", `<label class="ancha">Avance<textarea name="texto" rows="3" maxlength="1000" required></textarea></label>`, "Guardar",
    async v => { await api(`/api/tareas/tarea/${id}/avance`, { json: v }); hecho("Avance registrado."); }));
  on("#taPro", () => form("Solicitar prórroga", `<label>Nuevo tope<input type="date" name="tope" min="${esc(t.tope)}" required></label><label class="ancha">Motivo<textarea name="motivo" rows="3" maxlength="1000" required></textarea></label>`, "Enviar solicitud",
    async v => { await api(`/api/tareas/tarea/${id}/solicitar`, { json: { ...v, tipo: "Prórroga" } }); hecho("Solicitud enviada al jefe o coordinador."); }));
  on("#taRea", () => form("Solicitar reasignación", `<label class="ancha">Motivo<textarea name="motivo" rows="3" maxlength="1000" required></textarea></label>`, "Enviar solicitud",
    async v => { await api(`/api/tareas/tarea/${id}/solicitar`, { json: { ...v, tipo: "Reasignación" } }); hecho("Solicitud enviada al jefe o coordinador."); }));
  on("#taTope", () => form("Cambiar tope", `<label>Nuevo tope<input type="date" name="tope" value="${esc(t.tope)}" required></label><label class="ancha">Motivo (opcional)<textarea name="motivo" rows="2" maxlength="1000"></textarea></label>`, "Guardar",
    async v => { await api(`/api/tareas/tarea/${id}/jefe`, { json: { ...v, accion: "tope" } }); hecho("Tope modificado."); }));
  on("#taPasar", async () => { const g = await api("/api/tareas/gestion");
    form("Reasignar", `<label>Pasa a<select name="nuevo" required><option value="">Elegí</option>${g.equipo.filter(m => m.usuario !== t.asignado).map(m => `<option value="${esc(m.usuario)}">${esc(m.persona)}</option>`).join("")}</select></label>
      <label>Tope<input type="date" name="tope" value="${esc(t.tope)}" required></label><label class="ancha">Motivo (opcional)<textarea name="motivo" rows="2" maxlength="1000"></textarea></label>`, "Reasignar",
    async v => { const r = await api(`/api/tareas/tarea/${id}/jefe`, { json: { ...v, accion: "reasignar" } }); hecho(`Reasignada: es la tarea nueva ${r.nueva}.`, true); }); });
  on("#taVis", async () => { try { await api(`/api/tareas/tarea/${id}/jefe`, { json: { accion: "visibilidad", reservada: !t.reservada } }); hecho(t.reservada ? "Ahora la ve todo el equipo." : "Ahora solo la ve quien la tiene asignada."); } catch (e) { fallo(e); } });
  on("#taUrg", async () => { try { await api(`/api/tareas/tarea/${id}/jefe`, { json: { accion: "urgencia", urgente: !t.urgente } }); hecho(t.urgente ? "Ya no es urgente." : "Marcada como urgente."); } catch (e) { fallo(e); } });
  on("#taPri", () => taOrdenar(t.asignado, t.asignado_nombre, () => taDetalle(id, volver)));
  on("#taAnu", () => form("Anular tarea", `<label class="ancha">Motivo<textarea name="motivo" rows="2" maxlength="1000" required></textarea></label>`, "Anular",
    async v => { await api(`/api/tareas/tarea/${id}/jefe`, { json: { ...v, accion: "anular" } }); hecho("Tarea anulada.", true); }));
}

/* ───────────── Gestión del equipo (jefe o coordinador) ───────────── */

VISTAS.ta_gestion = async () => {
  $("#subtitulo").textContent = "Solo jefe o coordinador: asignar, seguir y responder solicitudes.";
  await taYo();
  const g = await api("/api/tareas/gestion?" + qs({ area: TA.garea })), i = g.indicadores;
  const nombre = u => (g.equipo.find(m => m.usuario === u) || {}).persona || u;
  $("#vista").innerHTML = `<div class="barra"><button class="btn primario" id="taNueva">Asignar tarea</button>
      ${g.areas.length > 1 ? `<span class="fpSep"></span><button class="btn mini ${g.area ? "" : "primario"}" data-garea="">${g.todas ? "Todas las áreas" : "Mis áreas"}</button>${g.areas.map(a => `<button class="btn mini ${g.area === a ? "primario" : ""}" data-garea="${esc(a)}">${esc(a)}</button>`).join("")}` : ""}</div>
    ${g.equipo.length ? "" : `<div class="aviso">Todavía no hay personas vinculadas al equipo: ${S.me.rol === "admin" ? "vinculá cada usuario con su persona en Configuración" : "pedile al administrador que vincule cada usuario con su persona"}.</div>`}
    <div class="asTiles taTiles">${taTile("Solicitudes por responder", i.solicitudes, i.solicitudes ? `${i.prorrogas} de prórroga · ${i.solicitudes - i.prorrogas} de reasignación` : "Ninguna pendiente")}
      ${taTile("En curso", i.en_curso, `${i.personas} persona${i.personas === 1 ? "" : "s"}`)}${taTile("Vencidas", i.vencidas, "Requieren atención", i.vencidas ? "mal" : "")}
      ${taTile("En término", i.pct == null ? "—" : i.pct + "%", i.finalizadas ? `De ${i.finalizadas} finalizadas este mes` : "Sin finalizadas este mes")}</div>
    ${g.solicitudes.length ? `<div class="tarjeta" id="taSols"><h3>Solicitudes por responder</h3>
      ${g.solicitudes.map(s => `<div class="taSol" data-sol="${s.id}"><div><b>${esc(s.tipo)}</b> · ${esc(s.pide_nombre)} · ${esc(s.titulo)}
        <small>${s.tope_pedido ? `Tope ${taDia(s.tope)} → pide ${taDia(s.tope_pedido)} · ` : `Tope ${taDia(s.tope)} · `}${esc(s.motivo)}</small></div>
        <div class="barra"><button class="btn ok mini" data-acepta="${s.id}">Aceptar</button><button class="btn peligro mini" data-rechaza="${s.id}">Rechazar</button><button class="btn mini" data-ver="${s.tarea_id}">Ver tarea</button></div></div>`).join("")}</div>` : ""}
    <div class="tarjeta fpPanT" id="taCarga"><h3>Equipo</h3>
      ${tabla([{ k: "nombre", t: "Colaboradora", f: r => `<b>${esc(r.nombre)}</b>` }, { k: "en_curso", t: "En curso", num: true },
        { k: "vencidas", t: "Vencidas", num: true, f: r => r.vencidas ? `<span class="et mal">${r.vencidas}</span>` : "—" }, { k: "finalizadas", t: "Finalizadas del mes", num: true },
        { k: "puntaje", t: "Puntaje", f: r => r.puntaje == null ? `<span class="suave">—</span>` : taEstr(r.puntaje) }],
      g.carga.map(r => ({ ...r, id: r.usuario })), { vacio: "Sin personas en el equipo.", acciones: r => r.en_curso ? `<button class="btn mini" data-pri="${esc(r.usuario)}">Prioridades</button>` : "" })}</div>
    <div class="tarjeta fpPanT" id="taTodas"><h3>Tareas en curso</h3>${tabla(taColsPend(true), g.tareas, { vacio: "No hay tareas en curso." })}</div>`;
  const volver = () => abrir(null, "ta_gestion");
  taClic("#taTodas tbody tr", volver);
  $$("[data-garea]").forEach(b => b.onclick = () => { TA.garea = b.dataset.garea; asRecargar(); });
  $$("[data-ver]").forEach(b => b.onclick = () => taDetalle(+b.dataset.ver, volver));
  $$("#taCarga tbody tr").forEach(tr => { tr.classList.add("clic"); tr.onclick = e => { if (!e.target.closest("button")) taDePersona(tr.dataset.id, nombre(tr.dataset.id), volver); }; });
  $$("[data-pri]").forEach(b => b.onclick = () => taOrdenar(b.dataset.pri, nombre(b.dataset.pri), volver));
  $("#taNueva").onclick = () => taFormNueva(g);
  const sol = id => g.solicitudes.find(s => s.id === +id);
  $$("[data-rechaza]").forEach(b => b.onclick = () => { const s = sol(b.dataset.rechaza);
    modal(`<h3>Rechazar ${esc(s.tipo.toLowerCase())}</h3><p class="suave">${esc(s.titulo)} · ${esc(s.pide_nombre)}</p><form id="fTa"><div class="rejilla"><label class="ancha">Motivo del rechazo<textarea name="respuesta" rows="3" maxlength="1000" required></textarea></label></div>${AS_PIE("Rechazar")}</form>`);
    asEnvio($("#fTa"), async v => { await api(`/api/tareas/solicitud/${s.id}/resolver`, { json: { ...v, aceptar: false } }); cerrarModal(); toast("Solicitud rechazada."); await taYo(); asRecargar(); }); });
  $$("[data-acepta]").forEach(b => b.onclick = () => { const s = sol(b.dataset.acepta), pro = s.tipo === "Prórroga";
    modal(`<h3>Aceptar ${esc(s.tipo.toLowerCase())}</h3><p class="suave">${esc(s.titulo)} · ${esc(s.pide_nombre)} · tope actual ${taDia(s.tope)}</p><form id="fTa"><div class="rejilla">
      ${pro ? `<label>Nuevo tope<input type="date" name="tope" value="${esc(s.tope_pedido)}" min="${esc(s.tope)}" required></label>`
        : `<label>Pasa a<select name="nuevo" required><option value="">Elegí</option>${g.equipo.filter(m => m.usuario !== s.asignado).map(m => `<option value="${esc(m.usuario)}" ${m.usuario === s.suplente ? "selected" : ""}>${esc(m.persona)}${m.usuario === s.suplente ? " · suplente" : ""}</option>`).join("")}</select></label>
           <label>Tope para la persona nueva<input type="date" name="tope" value="${esc(s.tope)}" required></label>`}
      <label class="ancha">Comentario (opcional)<textarea name="respuesta" rows="2" maxlength="1000"></textarea></label></div>
      <p class="suave">${pro ? "Se actualiza el tope y las demoras se cuentan desde la fecha nueva. Podés aceptar con otra fecha." : "La tarea se cierra para quien la tenía y pasa como tarea nueva a la persona elegida, con la trazabilidad anterior."}</p>${AS_PIE("Aceptar")}</form>`);
    asEnvio($("#fTa"), async v => { await api(`/api/tareas/solicitud/${s.id}/resolver`, { json: { ...v, aceptar: true } }); cerrarModal(); toast("Solicitud aceptada."); await taYo(); asRecargar(); }); });
};

function taFormNueva(g) {
  modal(`<h3>Asignar tarea</h3><form id="fTa"><div class="rejilla">
      <label class="ancha">Tarea<input name="titulo" maxlength="160" required></label>
      <label>Asignar a<select name="asignado" required><option value="">Elegí</option>${g.equipo.map(m => `<option value="${esc(m.usuario)}">${esc(m.persona)}${g.areas.length > 1 ? " · " + esc(m.area) : ""}</option>`).join("")}</select></label>
      <label>Tope<input type="date" name="tope" min="${taHoy()}" required></label>
      <label class="ancha">Quién la ve<select name="reservada"><option value="">Todo el equipo</option><option value="1">Solo quien la tiene asignada (el resto ve que tiene una tarea, no cuál)</option></select></label>
      <label class="ancha">Detalle (opcional)<textarea name="detalle" rows="3" maxlength="2000"></textarea></label></div>
    <div class="taTildes"><label><input type="checkbox" name="urgente" value="1"> Es urgente</label>
      <label><input type="checkbox" name="ordenar" value="1"> Establecer la prioridad frente a sus otras tareas al asignar</label></div>
    <p class="suave">El tiempo empieza a correr ahora y termina cuando la finaliza. Las demoras se cuentan en días hábiles desde el tope.</p>${AS_PIE("Asignar")}</form>`);
  asEnvio($("#fTa"), async v => { const r = await api("/api/tareas/tarea", { json: { ...v, reservada: !!v.reservada, urgente: !!v.urgente } }); toast(`Tarea ${r.numero} asignada.`);
    if (v.ordenar) return taOrdenar(r.asignado, (g.equipo.find(m => m.usuario === r.asignado) || {}).persona || r.asignado, () => abrir(null, "ta_gestion"), r.id);
    cerrarModal(); asRecargar(); });
}

/* Orden de prioridad de los pendientes de una colaboradora: se arrastra o se mueve con las flechas */
async function taOrdenar(usuario, nombre, volver, nueva) {
  const p = await api("/api/tareas/persona?" + qs({ usuario }));
  modal(`<h3>Prioridades de ${esc(nombre)}</h3><p class="suave">Arrastrá las tareas o usá las flechas: la primera es la que tiene que hacer antes. Si cambia el orden, le llega un aviso por mail.</p>
    ${p.filas.length ? `<ol class="taOrden">${p.filas.map(t => `<li draggable="true" data-id="${t.id}" class="${t.id === nueva ? "nueva" : ""}"><span class="asa" aria-hidden="true">⋮⋮</span>
      <span class="que">${t.urgente ? ICO_URGENTE : ""}<b>${esc(t.titulo)}</b>${t.id === nueva ? ` <span class="et info">Recién asignada</span>` : ""}<small>Tope ${taDia(t.tope)}</small></span>${taVence(t)}
      <span class="mov"><button type="button" class="btn mini" data-sube aria-label="Subir ${esc(t.titulo)}">↑</button><button type="button" class="btn mini" data-baja aria-label="Bajar ${esc(t.titulo)}">↓</button></span></li>`).join("")}</ol>` : `<p class="suave">No tiene tareas pendientes.</p>`}
    <p id="asErr" class="error" role="alert"></p><div class="pie"><button class="btn" id="taOrdNo">Cancelar</button>${p.filas.length ? `<button class="btn primario" id="taOrdSi">Guardar orden</button>` : ""}</div>`);
  const ol = $(".taOrden"), salir = () => { cerrarModal(); volver ? volver() : asRecargar(); };
  $("#taOrdNo").onclick = salir;
  if (!ol) return;
  let arrastra = null;
  $$("li", ol).forEach(li => {
    li.ondragstart = e => { arrastra = li; li.classList.add("mueve"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", li.dataset.id); };
    li.ondragend = () => { li.classList.remove("mueve"); arrastra = null; };
    li.ondragover = e => { if (!arrastra || arrastra === li) return; e.preventDefault(); const r = li.getBoundingClientRect(); ol.insertBefore(arrastra, e.clientY < r.top + r.height / 2 ? li : li.nextSibling); };
    li.querySelector("[data-sube]").onclick = () => { if (li.previousElementSibling) ol.insertBefore(li, li.previousElementSibling); li.querySelector("[data-sube]").focus(); };
    li.querySelector("[data-baja]").onclick = () => { if (li.nextElementSibling) ol.insertBefore(li.nextElementSibling, li); li.querySelector("[data-baja]").focus(); };
  });
  ol.ondrop = e => e.preventDefault();
  $("#taOrdSi").onclick = async () => {
    try { const r = await api("/api/tareas/prioridades", { json: { usuario, orden: $$("li", ol).map(li => +li.dataset.id) } }); toast(r.cambio ? "Orden guardado." : "El orden no cambió."); salir(); }
    catch (e) { $("#asErr").textContent = e.message; }
  };
}

async function taDePersona(usuario, nombre, volver) {
  const [p, f] = await Promise.all([api("/api/tareas/persona?" + qs({ usuario })), api("/api/tareas/persona?" + qs({ usuario, estado: "finalizadas" }))]);
  modal(`<h3>Tareas de ${esc(nombre)}</h3><h3>Pendientes</h3>${tabla(taColsPend(false), p.filas, { vacio: "Sin tareas pendientes." })}
    <h3>Cerradas</h3>${tabla(taColsFin, f.filas.slice(0, 40), { vacio: "Todavía no finalizó tareas." })}<div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`);
  taClic("#modalCaja tbody tr", volver);
}

/* ───────────── Esquema mensual de facturación ───────────── */

VISTAS.ta_esquema = async () => {
  $("#subtitulo").textContent = "Las tareas de facturación se asignan solas todos los meses, con el inicio y el tope de cada obra social.";
  await taYo();
  const e = await api("/api/tareas/esquema"), sinU = e.filas.filter(f => f.activa && !f.responsable).length, sinR = e.filas.filter(f => f.activa && !f.regla).length;
  $("#vista").innerHTML = `<div class="aviso info">Proceso vigente: empezó el ${taDia(e.inicio)} (período ${esc(e.periodo)}) y ya tiene ${e.generadas} tarea${e.generadas === 1 ? "" : "s"} asignada${e.generadas === 1 ? "" : "s"}. El próximo empieza el ${taDia(e.proximo)}.
      Las obras sociales cuyo período abarca el mes completo (OSDE, SEROS) empiezan a correr el primer día hábil del mes siguiente: la tarea se asigna ese día.
      La tarea se finaliza al presentar en el portal de la obra social. Si el tope cae en fin de semana o feriado, se adelanta al día hábil anterior.</div>
    ${sinU ? `<div class="aviso">${sinU} obra${sinU === 1 ? "" : "s"} social${sinU === 1 ? "" : "es"} activa${sinU === 1 ? "" : "s"} sin responsable con usuario: no se le${sinU === 1 ? "" : "s"} genera tarea hasta vincular al referente en Configuración o elegir un responsable acá.</div>` : ""}
    ${sinR ? `<div class="aviso">${sinR} sin tope reconocible: cargalo con «Modificar».</div>` : ""}
    ${tabla([{ k: "nombre", t: "Obra social", f: f => `<b>${esc(f.nombre)}</b>` },
      { k: "responsable_nombre", t: "Responsable", f: f => f.responsable ? esc(f.responsable_nombre) + (f.fijado ? `<small>Elegido a mano</small>` : "") : `<span class="et mal">Sin usuario</span><small>${esc(f.referente || "Sin referente")}</small>` },
      { k: "suplente", t: "Suplente", f: f => esc(f.suplente || "—") }, { k: "empieza", t: "Empieza", f: f => `${taDia(f.empieza)}<small>${esc(f.empieza_txt)}</small>` },
      { k: "tope", t: "Tope de este proceso", f: f => f.regla ? `${taDia(f.tope)}<small>${esc(f.regla_txt)}</small>` : `<span class="et mal">Sin tope</span>` },
      { k: "activa", t: "Genera tarea", f: f => `<span class="et ${f.activa ? "ok" : "gris"}">${f.activa ? "Sí" : "No"}</span>` }],
    e.filas, { vacio: "No hay obras sociales en el Portal de presentación: importá ahí la base de referentes.", acciones: () => `<button class="btn mini">Modificar</button>` })}`;
  $$("#vista tbody .btn").forEach(b => b.onclick = () => { const f = e.filas.find(x => x.id === +b.closest("tr").dataset.id), [k, n] = (f.regla || "dia:10").split(":");
    modal(`<h3>${esc(f.nombre)}</h3><p class="suave">Referente: ${esc(f.referente || "—")} · suplente: ${esc(f.suplente || "—")} · plazo del portal: ${esc(f.plazo || "—")}</p><form id="fTa"><div class="rejilla">
      <label>Genera tarea todos los meses<select name="activa"><option value="1" ${f.activa ? "selected" : ""}>Sí</option><option value="" ${f.activa ? "" : "selected"}>No (inactiva)</option></select></label>
      <label>Responsable<select name="responsable"><option value="">El referente principal de la base</option>${e.equipo.map(m => `<option value="${esc(m.usuario)}" ${f.fijado && m.usuario === f.responsable ? "selected" : ""}>${esc(m.persona)}</option>`).join("")}</select></label>
      <label>Empieza a correr<select name="inicio"><option value="25" ${f.inicio === "25" ? "selected" : ""}>El día 25</option><option value="habil1" ${f.inicio === "habil1" ? "selected" : ""}>El primer día hábil del mes siguiente (período de mes completo)</option></select></label>
      <label>Tope<select name="clase"><option value="dia" ${k === "dia" ? "selected" : ""}>Hasta un día fijo</option><option value="habil" ${k === "habil" ? "selected" : ""}>Un día hábil del mes siguiente</option>
        <option value="ultimo" ${k === "ultimo" ? "selected" : ""}>Último día del mes en que empieza</option><option value="ultimo_sig" ${k === "ultimo_sig" ? "selected" : ""}>Último día del mes siguiente</option></select></label>
      <label id="taNum">Día<input type="number" name="n" min="1" max="31" value="${esc(n || 10)}"></label></div>
      <p class="suave">Un día fijo del 1 al 25 es del mes siguiente al 25 en que empieza; del 26 al 31, del mismo mes. El cambio también corrige la tarea del proceso vigente, salvo que ya tenga una prórroga o un tope cambiado a mano.</p>${AS_PIE("Guardar")}</form>`);
    const fm = $("#fTa"), ver = () => $("#taNum").classList.toggle("oculto", fm.clase.value.startsWith("ultimo")); fm.clase.onchange = ver; ver();
    asEnvio(fm, async v => { const regla = v.clase.startsWith("ultimo") ? v.clase : `${v.clase}:${parseInt(v.n, 10) || 0}`;
      const r = await api("/api/tareas/esquema/" + f.id, { json: { activa: !!v.activa, responsable: v.responsable, regla, inicio: v.inicio } });
      cerrarModal(); toast(r.creadas ? `Guardado. Se asignaron ${r.creadas} tarea${r.creadas === 1 ? "" : "s"} del proceso vigente.` : "Guardado."); asRecargar(); }); });
};

/* ───────────── Configuración: quién es quién ───────────── */

VISTAS.ta_config = async () => {
  $("#subtitulo").textContent = "Vinculá cada usuario con su persona de la base de áreas y personas, y definí quién asigna tareas.";
  await taYo();
  const c = await api("/api/tareas/config");
  $("#vista").innerHTML = `${c.personas.length ? "" : `<div class="aviso">La base de áreas y personas está vacía: importala en Atención al socio, Configuración.</div>`}
    <div class="aviso info">Las tareas se asignan a usuarios. El jefe o coordinador asigna y responde solicitudes de su área; si conduce más de una, se le agregan en «Otras áreas a cargo» (no hace falta otro usuario); el nivel «todas las áreas» ve y asigna en todas. El administrador siempre ve todo.
      Al vincular a una referente de obras sociales se le asignan solas sus tareas mensuales del proceso vigente.
      Los avisos por mail (tarea nueva y tareas por vencer) van al mail que cada usuario tiene cargado en Usuarios.</div>
    ${tabla([{ k: "usuario", t: "Usuario", f: x => `<b>${esc(x.usuario)}</b>${x.activo ? "" : ` <span class="et mal">Inactivo</span>`}` }, { k: "nombre", t: "Nombre" },
      { k: "persona", t: "Persona del equipo", f: x => `<select data-per="${esc(x.usuario)}" aria-label="Persona de ${esc(x.usuario)}"><option value="">Sin vincular</option>${c.personas.map(p => `<option value="${p.id}" ${p.id === (x.persona_id || x.sugerida) ? "selected" : ""}>${esc(p.nombre)} · ${esc(p.area)}${p.cargo ? " · " + esc(p.cargo) : ""}</option>`).join("")}</select>${!x.persona && x.sugerida ? `<small>Sugerida por el nombre: falta guardar</small>` : ""}` },
      { k: "nivel", t: "Nivel", f: x => `<select data-niv="${esc(x.usuario)}" aria-label="Nivel de ${esc(x.usuario)}"><option value="">Según el cargo</option>${Object.entries(c.niveles).map(([k, t]) => `<option value="${k}" ${k === x.nivel ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>` },
      { k: "areas_extra", t: "Otras áreas a cargo", f: x => x.nivel === "jefe" ? `${x.areas_extra.length ? esc(x.areas_extra.join(" · ")) : `<span class="suave">Ninguna</span>`} <button class="btn mini" data-areas="${esc(x.usuario)}">Cambiar</button>` : `<span class="suave">—</span>` }],
    c.usuarios.map(x => ({ ...x, id: x.usuario })), { acciones: () => `<button class="btn mini primario" data-guardar>Guardar</button>` })}`;
  $$("[data-areas]").forEach(b => b.onclick = () => { const x = c.usuarios.find(y => y.usuario === b.dataset.areas);
    modal(`<h3>Áreas a cargo de ${esc(x.persona || x.usuario)}</h3><p class="suave">Su área es ${esc(x.area)}. Tildá las otras áreas que también conduce: va a asignar, ver y responder solicitudes en todas con un solo usuario.</p>
      <form id="fAreas" novalidate><div class="taTildes col">${c.areas.filter(a => a !== x.area).map(a => `<label><input type="checkbox" name="a" value="${esc(a)}" ${x.areas_extra.includes(a) ? "checked" : ""}> ${esc(a)}</label>`).join("")}</div>${AS_PIE("Guardar")}</form>`);
    asEnvio($("#fAreas"), async () => { await api("/api/tareas/config/miembro", { json: { usuario: x.usuario, persona_id: x.persona_id, nivel: x.nivel, areas_extra: $$("#fAreas [name=a]:checked").map(i => i.value) } });
      cerrarModal(); toast("Áreas guardadas."); asRecargar(); }); });
  $$("#vista tbody [data-guardar]").forEach(b => b.onclick = async () => { const u = b.closest("tr").dataset.id;
    try { const r = await api("/api/tareas/config/miembro", { json: { usuario: u, persona_id: +$(`[data-per="${CSS.escape(u)}"]`).value || null, nivel: $(`[data-niv="${CSS.escape(u)}"]`).value } });
      toast(r.quitado ? "Quitado del equipo." : `${r.persona}: ${c.niveles[r.nivel].toLowerCase()}${r.areas_extra.length ? ", también a cargo de " + r.areas_extra.join(" y ") : ""}.`); asRecargar(); } catch (e) { fallo(e); } });
};

/* ───────────── Ordenar cualquier tabla del módulo con un clic en el encabezado ───────────── */

function taOrdenables(raiz) {
  $$("table", raiz).forEach(tb => {
    const cuerpo = tb.tBodies[0];
    if (!cuerpo || cuerpo.rows.length < 2) return;
    const valor = (tr, i) => { const td = tr.cells[i]; if (!td) return ""; const d = td.querySelector("[data-v]"), x = (d ? d.dataset.v : td.textContent).trim();
      const f = x.match(/^(\d{2})\/(\d{2})\/(\d{4})(.*)$/); return f ? `${f[3]}-${f[2]}-${f[1]}${f[4]}` : x; };
    $$("thead th", tb).forEach((th, i) => {
      if (!th.textContent.trim() || th.querySelector("input")) return;
      th.classList.add("taOrd"); th.tabIndex = 0; th.setAttribute("role", "button"); th.title = "Ordenar por " + th.textContent.trim().toLowerCase();
      const ordenar = () => {
        const asc = th.dataset.dir !== "asc";
        $$("thead th", tb).forEach(x => { delete x.dataset.dir; x.removeAttribute("aria-sort"); });
        th.dataset.dir = asc ? "asc" : "desc"; th.setAttribute("aria-sort", asc ? "ascending" : "descending");
        const filas = [...cuerpo.rows].map(tr => ({ tr, v: valor(tr, i) }));
        const num = filas.every(f => f.v === "" || f.v === "—" || /^-?[\d.,]+( ?[d%])?$/.test(f.v));
        filas.sort((a, b) => { const va = a.v === "—" ? "" : a.v, vb = b.v === "—" ? "" : b.v;
          if (va === "" || vb === "") return (va === "") - (vb === "");                       // los vacíos, siempre al final
          const c = num ? parseFloat(va.replace(",", ".")) - parseFloat(vb.replace(",", ".")) : va.localeCompare(vb, "es", { numeric: true, sensitivity: "base" });
          return asc ? c : -c; });
        filas.forEach(f => cuerpo.appendChild(f.tr));
      };
      th.onclick = ordenar; th.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); ordenar(); } };
    });
  });
}
["ta_panel", "ta_mias", "ta_fin", "ta_gestion", "ta_esquema"].forEach(id => { const ver = VISTAS[id]; VISTAS[id] = async () => { await ver(); taOrdenables($("#vista")); }; });
