"use strict";
/* Atención al socio · Recepción de facturación mensual: períodos de entrega y registro de quién entrega, cuándo y de qué obras sociales. */

AS_SECCIONES.splice(3, 0, ["as_recepcion", "Recepción de facturación"]);
const REC = { periodo: null, filtro: "", q: "" };
const recDia = f => f ? `${f.slice(8, 10)}/${f.slice(5, 7)}/${f.slice(0, 4)}` : "—";
const recTile = (rot, val, pie) => `<div class="asTile"><span>${esc(rot)}</span><b>${val}</b><small>${esc(pie)}</small></div>`;

function recPeriodoForm(p) {
  const hoy = new Date(), mes = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, "0")}`;
  modal(`<h3>${p ? "Fecha límite de " + esc(p.nombre) : "Nueva entrega"}</h3>
    <p class="suave">${p ? "Lo recibido después de esta fecha figura «Fuera de término»." : "Abre un período de entrega. Después se registra en él cada recepción."}</p>
    <form id="fRecP" novalidate><div class="rejilla">
      ${p ? "" : `<label>Mes que se factura<input type="month" name="mes" value="${mes}"></label>`}
      <label>Fecha límite de entrega${p ? "" : " (opcional)"}<input type="date" name="limite" value="${esc(p && p.limite || "")}"></label>
    </div>${p ? "" : `<p class="suave">Con la fecha límite el sistema marca quién entrega fuera de término. Se puede cargar o cambiar después.</p>`}${AS_PIE(p ? "Guardar" : "Abrir período")}</form>`);
  asEnvio($("#fRecP"), async d => {
    if (p) { await api("/api/atencion/recepcion/periodos/" + p.id, { json: { limite: d.limite }, method: "PUT" }); cerrarModal(); toast("Fecha límite guardada."); }
    else { const r = await api("/api/atencion/recepcion/periodos", { json: d }); cerrarModal(); toast(`Período ${r.nombre} abierto.`); REC.periodo = r.id; REC.filtro = ""; REC.q = ""; }
    asRecargar();
  });
}

/* Un profesional con sus obras sociales para tildar */
function recBloque(n, obras) {
  return `<div class="recProf" data-bloque="${n}">
    <div class="recProfCab"><label>Profesional (cuenta o nombre)<input name="prof" list="asProfs" autocomplete="off" placeholder="Escribí la cuenta o el apellido y elegí de la lista"></label>
      <button type="button" class="btn mini" data-quitar>Quitar</button></div>
    <div class="recObrasCab"><span>Obras sociales que entrega <b data-cuenta>0</b></span><input type="search" data-filtrar placeholder="Buscar obra social" aria-label="Buscar obra social"></div>
    <div class="recObras">${obras.map(o => `<label><input type="checkbox" value="${esc(o)}"> ${esc(o)}</label>`).join("")}</div></div>`;
}

function recEntregaForm(p) {
  const obras = AS.bases.obras.map(o => o.nombre);
  let n = 0;
  modal(`<h3>Registrar recepción · ${esc(p.nombre)}</h3><p class="suave">La fecha y la hora las pone el sistema al guardar.</p>
    <form id="fRec" novalidate>
      <fieldset class="recPreg"><legend>¿Entrega una secretaria u otra persona distinta del titular?</legend>
        <label class="enLinea"><input type="radio" name="tercero" value="no" checked> No, entrega el titular</label>
        <label class="enLinea"><input type="radio" name="tercero" value="si"> Sí, entrega otra persona</label></fieldset>
      <div class="rejilla oculto" id="recQuien"><label class="ancha">Nombre y apellido de quien entrega (obligatorio)<input name="nombre" maxlength="120" autocomplete="off"></label></div>
      ${asListaProf()}<div id="recBloques"></div>
      <button type="button" class="btn oculto" id="recOtro">+ Agregar otro profesional</button>
      <div class="rejilla recObs"><label class="ancha">Observaciones (opcional)<textarea name="observaciones" rows="2" maxlength="1000"></textarea></label></div>
      ${AS_PIE("Registrar recepción")}</form>`);
  const f = $("#fRec"), cont = $("#recBloques");
  const tercero = () => f.tercero.value === "si";
  const estado = () => {
    $("#recQuien").classList.toggle("oculto", !tercero());
    $("#recOtro").classList.toggle("oculto", !tercero());
    if (!tercero()) $$(".recProf", cont).slice(1).forEach(b => b.remove());
    const varios = $$(".recProf", cont).length > 1;
    $$("[data-quitar]", cont).forEach(b => b.classList.toggle("oculto", !varios));
  };
  const agregar = () => {
    cont.insertAdjacentHTML("beforeend", recBloque(++n, obras));
    const b = cont.lastElementChild;
    $("[data-quitar]", b).onclick = () => { b.remove(); estado(); };
    $("[data-filtrar]", b).oninput = e => { const q = norm(e.target.value); $$(".recObras label", b).forEach(l => l.classList.toggle("oculto", !!q && !norm(l.textContent).includes(q))); };
    $(".recObras", b).onchange = () => { $("[data-cuenta]", b).textContent = $$(".recObras input:checked", b).length; };
    estado();
    return b;
  };
  agregar();
  $$("[name=tercero]", f).forEach(r => r.onchange = estado);
  $("#recOtro").onclick = () => $("[name=prof]", agregar()).focus();
  asEnvio(f, async () => {
    if (tercero() && f.nombre.value.trim().length < 3) throw new Error("Escribí el nombre de la persona que entrega.");
    const items = $$(".recProf", cont).map(b => {
      const pr = asProf($("[name=prof]", b).value);
      if (!pr) throw new Error("Elegí cada profesional de la lista.");
      const os = $$(".recObras input:checked", b).map(i => i.value);
      if (!os.length) throw new Error(`Tildá las obras sociales que se entregan de ${pr.nombre}.`);
      return { cuenta: pr.cuenta, obras: os };
    });
    const r = await api(`/api/atencion/recepcion/periodos/${p.id}/entregas`, { json: { por_tercero: tercero(), tercero: f.nombre.value, items, observaciones: f.observaciones.value } });
    cerrarModal();
    toast(`Recepción registrada: ${r.profesionales} profesional${r.profesionales === 1 ? "" : "es"}, ${r.obras} obra${r.obras === 1 ? "" : "s"} social${r.obras === 1 ? "" : "es"}${r.fuera_de_termino ? " · fuera de término" : ""}.`);
    asRecargar();
  });
}

function recDetalle(p, e, filas) {
  const juntos = e.tercero ? filas.filter(x => x.visita === e.visita && x.id !== e.id && !x.anulada) : [];
  modal(`<h3>Recepción de ${esc(e.profesional)}</h3>
    <div class="taDatos"><div><span>Fecha y hora</span><b>${asFecha(e.fecha)}</b></div><div><span>Período</span><b>${esc(p.nombre)}</b></div>
      <div><span>Entregó</span><b>${e.tercero ? esc(e.tercero) : "El titular"}</b></div><div><span>Recibió</span><b>${esc(e.recibio)}</b></div>
      ${e.condicion ? `<div><span>Condición</span><b>${esc(e.condicion)}${e.dias_tarde ? ` · ${e.dias_tarde} día${e.dias_tarde === 1 ? "" : "s"}` : ""}</b></div>` : ""}
      <div><span>Cuenta · especialidad</span><b>${esc(e.cuenta)}${e.especialidad ? " · " + esc(e.especialidad) : ""}</b></div></div>
    <h3>Obras sociales entregadas (${e.obras.length})</h3><p class="recLista">${e.obras.map(o => `<span class="et">${esc(o)}</span>`).join(" ")}</p>
    ${e.observaciones ? `<h3>Observaciones</h3><p class="recTxt">${esc(e.observaciones)}</p>` : ""}
    ${juntos.length ? `<h3>En la misma entrega</h3><p class="recTxt">${esc(e.tercero)} también entregó por ${juntos.map(x => esc(x.profesional)).join(", ")}.</p>` : ""}
    ${e.anulada ? `<div class="aviso mal">Anulada el ${asFecha(e.anulada)}: ${esc(e.anulada_motivo)}</div>` : ""}
    <div class="pie">${!e.anulada && asPuede() ? `<button class="btn peligro" id="recAnular">Anular recepción</button><span class="sep"></span>` : ""}<button class="btn" data-cerrar>Cerrar</button></div>`);
  if ($("#recAnular")) $("#recAnular").onclick = () => {
    modal(`<h3>Anular la recepción de ${esc(e.profesional)}</h3><p class="suave">No se borra: queda en la lista marcada como anulada y deja de contar.</p>
      <form id="fRecA" novalidate><div class="rejilla"><label class="ancha">Motivo<textarea name="motivo" rows="2" maxlength="300"></textarea></label></div>${AS_PIE("Anular")}</form>`);
    asEnvio($("#fRecA"), async d => { await api(`/api/atencion/recepcion/entregas/${e.id}/anular`, { json: d }); cerrarModal(); toast("Recepción anulada."); asRecargar(); });
  };
}

async function recVerPeriodo() {
  if (!AS.bases) await asBases();
  const d = await api("/api/atencion/recepcion/periodos/" + REC.periodo), p = d.periodo, q = norm(REC.q);
  $("#subtitulo").textContent = `${p.nombre} · ${p.limite ? "fecha límite " + recDia(p.limite) : "sin fecha límite"}${p.cerrado ? " · cerrado" : ""}`;
  const filas = d.filas.filter(e => (REC.filtro === "anuladas" ? e.anulada : !e.anulada)
    && (REC.filtro !== "tarde" || e.dias_tarde) && (REC.filtro !== "terceros" || e.tercero)
    && (!q || norm([e.profesional, e.cuenta, e.tercero, e.obras.join(" "), e.observaciones].join(" ")).includes(q)));
  const hayAnuladas = d.filas.some(e => e.anulada);
  $("#vista").innerHTML = `<div class="asCab"><button class="btn" id="recVolver">← Períodos</button><span class="sep"></span>
      ${asPuede() ? `<button class="btn" id="recLim">${p.limite ? "Cambiar fecha límite" : "Cargar fecha límite"}</button><button class="btn" id="recCerrar">${p.cerrado ? "Reabrir período" : "Cerrar período"}</button>
      ${p.cerrado ? "" : `<button class="btn primario" id="recAlta">+ Registrar recepción</button>`}` : ""}</div>
    <div class="asTiles taTiles">${recTile("Profesionales que entregaron", miles(p.profesionales), `${miles(p.visitas)} entrega${p.visitas === 1 ? "" : "s"} recibida${p.visitas === 1 ? "" : "s"}`)}
      ${recTile("En término", p.limite ? miles(p.en_termino) : "—", p.limite ? "hasta el " + recDia(p.limite) : "falta la fecha límite")}
      ${recTile("Fuera de término", p.limite ? miles(p.tarde) : "—", p.limite ? "después del " + recDia(p.limite) : "falta la fecha límite")}
      ${recTile("Entregó otra persona", miles(p.por_terceros), "secretaria u otra persona")}</div>
    <div class="asCab"><div class="ayChips recFiltros">${[["", "Todas"], ["tarde", "Fuera de término"], ["terceros", "Entregó otra persona"], ...(hayAnuladas ? [["anuladas", "Anuladas"]] : [])]
      .map(([id, t]) => `<button data-f="${id}" class="${REC.filtro === id ? "activo" : ""}">${t}</button>`).join("")}</div>
      <span class="sep"></span><input type="search" id="recQ" placeholder="Buscar profesional u obra social" aria-label="Buscar" value="${esc(REC.q)}"></div>
    ${tabla([{ k: "fecha", t: "Recibido", f: e => asFecha(e.fecha) }, { k: "profesional", t: "Profesional", f: e => `<b>${esc(e.profesional)}</b>` },
      { k: "obras", t: "Obras sociales", f: e => `<span title="${esc(e.obras.join(", "))}">${e.obras.length === 1 ? esc(e.obras[0]) : e.obras.length + " obras sociales"}</span>` },
      { k: "tercero", t: "Entregó", f: e => e.tercero ? esc(e.tercero) : `<span class="suave">Titular</span>` },
      { k: "condicion", t: "Condición", f: e => e.anulada ? `<span class="et">Anulada</span>` : !e.condicion ? "—" : e.dias_tarde ? `<span class="et mal">Fuera de término · ${e.dias_tarde} d</span>` : `<span class="et ok">En término</span>` },
      { k: "x", t: "", f: e => `<button class="btn mini" data-ver="${e.id}">Ver</button>` }],
      filas, { vacio: d.filas.length ? "No hay recepciones con ese filtro." : "Todavía no se registró ninguna recepción en este período." })}`;
  $("#recVolver").onclick = () => { REC.periodo = null; asRecargar(); };
  $$("[data-f]").forEach(b => b.onclick = () => { REC.filtro = b.dataset.f; asRecargar(); });
  let espera;
  $("#recQ").oninput = e => { clearTimeout(espera); espera = setTimeout(async () => { REC.q = e.target.value; await asRecargar(); const i = $("#recQ"); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 250); };
  $$("[data-ver]").forEach(b => b.onclick = () => recDetalle(p, d.filas.find(e => e.id === +b.dataset.ver), d.filas));
  if (!asPuede()) return;
  $("#recLim").onclick = () => recPeriodoForm(p);
  $("#recCerrar").onclick = async () => {
    if (!p.cerrado && !await confirmar(`¿Cerrar ${p.nombre}? No se van a poder registrar más recepciones hasta reabrirlo.`, "Cerrar período")) return;
    try { await api("/api/atencion/recepcion/periodos/" + p.id, { json: { cerrado: !p.cerrado }, method: "PUT" }); toast(p.cerrado ? "Período reabierto." : "Período cerrado."); asRecargar(); } catch (e) { fallo(e); }
  };
  if ($("#recAlta")) $("#recAlta").onclick = () => recEntregaForm(p);
}

VISTAS.as_recepcion = async () => {
  if (REC.periodo) return recVerPeriodo();
  const d = await api("/api/atencion/recepcion");
  $("#subtitulo").textContent = "Quién entrega su facturación, cuándo y de qué obras sociales.";
  $("#vista").innerHTML = `<div class="asCab"><span class="sep"></span>${asPuede() ? `<button class="btn primario" id="recNuevo">+ Nueva entrega</button>` : ""}</div>
    ${tabla([{ k: "nombre", t: "Período de entrega", f: p => `<b>${esc(p.nombre)}</b>` }, { k: "limite", t: "Fecha límite", f: p => p.limite ? recDia(p.limite) : `<span class="suave">sin cargar</span>` },
      { k: "profesionales", t: "Profesionales", num: true }, { k: "visitas", t: "Entregas", num: true },
      { k: "en_termino", t: "En término", num: true, f: p => p.limite ? miles(p.en_termino) : "—" }, { k: "tarde", t: "Fuera de término", num: true, f: p => p.limite ? miles(p.tarde) : "—" },
      { k: "cerrado", t: "Estado", f: p => p.cerrado ? `<span class="et">Cerrado</span>` : `<span class="et ok">Abierto</span>` },
      { k: "x", t: "", f: p => `<button class="btn mini primario" data-abrir="${p.id}">Abrir</button>` }],
      d.periodos, { vacio: "Todavía no hay períodos de entrega. Empezá con «+ Nueva entrega»." })}`;
  $$("[data-abrir]").forEach(b => b.onclick = () => { REC.periodo = +b.dataset.abrir; REC.filtro = ""; REC.q = ""; asRecargar(); });
  if ($("#recNuevo")) $("#recNuevo").onclick = () => recPeriodoForm();
};
