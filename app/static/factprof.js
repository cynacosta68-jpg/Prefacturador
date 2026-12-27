"use strict";
/* Facturación a profesionales. Usa los ayudantes de app.js y atencion.js; todo texto de datos pasa por esc(). */

const FP_SECCIONES = [["fp_panel", "Panel"], ["fp_relevar", "Relevar y seguimiento"], ["fp_present", "Presentaciones"], ["fp_nc", "Notas de crédito"], ["fp_config", "Configuración"]];
const FP = { sub: "MEDIFE", factura: null, sel: new Set(), cfg: null, poll: null, ncFactura: null, q: "", est: "", ord: null };
const FP_TIPOS = ["Factura de crédito electrónica (FCE)", "Factura electrónica"];
const fpEstado = i => `<span class="et ${{ Pendiente: "avi", Solicitada: "info", Confeccionada: "info", Completada: "ok" }[i.estado]}">${esc(i.estado)}</span>`
  + (i.vencida ? ` <span class="et mal">Sin respuesta</span>` : "") + (i.mail_estado === "error" || i.mail_estado === "sin configurar" ? ` <span class="et mal">Mail no salió</span>` : "");
const FP_RE_NUM = new RegExp("^[%$\\s-]*[\\d.]+(,\\d+)?$"), FP_RE_SIGNOS = new RegExp("[%$\\s.]", "g");
const fpAvance = n => `<span class="fpAv"><progress max="100" value="${n}"></progress><b>${n}%</b></span>`;
const fpCfg = async () => (FP.cfg = await api("/api/factprof/config"));

VISTAS.fp_panel = async () => {
  $("#subtitulo").textContent = "Estado de cada obra social y novedades recibidas.";
  FP.pan = FP.pan || { dias: 1, seccion: "" };
  const p = await api("/api/factprof/panel?" + qs(FP.pan)), ind = p.indicadores, E = ["Pendiente", "Solicitada", "Confeccionada", "Completada"];
  let visto = ""; try { visto = localStorage.getItem("fpPanelVisto") || ""; } catch (e) { /* sin almacenamiento */ }
  const tile = (rot, val, pie, clase = "") => `<div class="asTile ${clase}"><span>${esc(rot)}</span><b>${val}</b><small>${esc(pie)}</small></div>`;
  const chip = (attr, val, txt, activo) => `<button class="btn mini ${activo ? "primario" : ""}" ${attr}="${esc(val)}">${esc(txt)}</button>`;
  await fpCfg();
  const barra = o => { const t = E.reduce((a, e) => a + o.estados[e], 0); let x = 0;
    return `<svg class="fpSeg" viewBox="0 0 100 6" preserveAspectRatio="none" role="img" aria-label="${E.map(e => e + " " + o.estados[e]).join(", ")}">${t ? E.map((e, n) => { const w = o.estados[e] / t * 100, r = `<rect class="e${n}" x="${x.toFixed(2)}" y="0" width="${w.toFixed(2)}" height="6"></rect>`; x += w; return r; }).join("") : `<rect class="e0" x="0" y="0" width="100" height="6"></rect>`}</svg>
      <small>${E.map(e => o.estados[e]).join(" · ")}</small>`; };
  $("#vista").innerHTML = `<div class="asTiles">
      ${tile("Novedades de hoy", ind.novedades_hoy, "Comprobantes y facturas que entraron")}${tile("Listas para presentar", ind.para_presentar, "Con comprobante, sin presentar")}
      ${tile("Solicitudes sin respuesta", ind.sin_respuesta, "Hace más de 2 días hábiles", ind.sin_respuesta ? "mal" : "")}
      ${tile("Falta recibir", pesos(ind.falta), "De " + pesos(ind.total) + " a facturar")}${tile("Avance general", ind.avance + "%", "Comprobantes completados")}</div>
    <div class="tarjeta fpPanT"><h3>Estado por obra social</h3>
      <div class="fpLey">${E.map((e, n) => `<span><i class="e${n}"></i>${e}</span>`).join("")}</div>
      ${tabla([{ k: "nombre", t: "Obra social", f: o => `<b>${esc(o.nombre)}</b>` }, { k: "estados", t: "Estados", f: barra },
        { k: "total", t: "A facturar", num: true, f: o => pesos(o.total) }, { k: "falta", t: "Falta recibir", num: true, f: o => `<b>${pesos(o.falta)}</b>` },
        { k: "alertas", t: "Alertas", f: o => o.alertas.map(a => `<span class="et mal">${esc(a)}</span>`).join(" ") || "—" },
        { k: "relevamiento", t: "Último relevamiento", f: o => o.relevamiento.fecha ? `${asFecha(o.relevamiento.fecha)}${o.relevamiento.texto ? `<small>${esc(o.relevamiento.texto)}</small>` : ""}` : "—" },
        { k: "nov", t: "Novedades", num: true, f: o => p.novedades_por_os[o.seccion] ? `<span class="et ok">${p.novedades_por_os[o.seccion]}</span>` : "—" }],
      p.obras.map(o => ({ ...o, id: o.seccion })))}</div>
    <div class="tarjeta fpPanT" id="fpNov"><h3>Novedades recibidas</h3>
        <div class="barra">${chip("data-pos", "", "Todas", !FP.pan.seccion)}${p.obras.map(o => chip("data-pos", o.seccion, o.nombre.split(" ")[0], FP.pan.seccion === o.seccion)).join("")}
          <span class="fpSep"></span>${[[1, "Hoy"], [7, "7 días"], [31, "Mes"]].map(([d, t]) => chip("data-pdias", d, t, FP.pan.dias === d)).join("")}</div>
        ${tabla([{ k: "fecha", t: FP.pan.dias === 1 ? "Hora" : "Fecha", f: n => `${n.fecha > visto && visto ? `<span class="fpNuevo" title="Nuevo desde tu última visita"></span>` : ""}${FP.pan.dias === 1 ? esc(n.fecha.slice(11, 16)) : asFecha(n.fecha)}` }, { k: "seccion", t: "Obra social", f: n => `<b>${esc(FP.cfg.secciones[n.seccion].nombre)}</b>` },
          { k: "novedad", t: "Novedad", f: n => `${esc(n.novedad)}${n.detalle ? `<small>${esc(n.detalle)}</small>` : ""}` }, { k: "profesional", t: "Profesional", f: n => esc(n.profesional || "—") },
          { k: "factura", t: "Factura de origen", f: n => esc(n.factura || "—") }, { k: "periodo", t: "Período", f: n => esc(n.periodo || "—") }, { k: "importe", t: "Importe", num: true, f: n => pesos(n.importe) }],
        p.novedades.map((n, i) => ({ ...n, id: i })), { vacio: "No hubo novedades en el período elegido." })}</div>`;
  $$("#vista .fpPanT tbody tr").forEach(tr => { if (FP.cfg.secciones[tr.dataset.id]) { tr.classList.add("clic"); tr.onclick = () => { FP.sub = tr.dataset.id; FP.factura = null; abrir(null, "fp_relevar"); }; } });
  $$("[data-pos]").forEach(b => b.onclick = () => { FP.pan.seccion = b.dataset.pos; asRecargar(); });
  $$("[data-pdias]").forEach(b => b.onclick = () => { FP.pan.dias = +b.dataset.pdias; asRecargar(); });
  try { localStorage.setItem("fpPanelVisto", new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 19).replace("T", " ")); } catch (e) { /* sin almacenamiento */ }
};

VISTAS.fp_relevar = async () => {
  $("#subtitulo").textContent = "Facturas individuales de los profesionales que cada obra social exige para pagar.";
  await fpCfg();
  if (FP.factura) return fpComposicion();
  const S_ = FP.cfg.secciones, sec = S_[FP.sub], r = await api("/api/factprof/facturas?seccion=" + FP.sub);
  const faltan = !(sec.cuit && sec.cond_fiscal && sec.razon_social);
  $("#vista").innerHTML = `<div class="asPest" role="tablist">${Object.entries(S_).map(([k, s]) => `<button role="tab" aria-selected="${k === FP.sub}" data-fsub="${k}" class="${k === FP.sub ? "activo" : ""}">${esc(s.nombre)}</button>`).join("")}</div>
    ${faltan ? `<div class="aviso">Faltan los datos fiscales de ${esc(sec.nombre)} (CUIT, condición fiscal y razón social). Cargalos en Configuración: van en el mail de solicitud de factura.</div>` : ""}
    ${FP.cfg.mail_configurado ? "" : `<div class="aviso">El envío de mails no está configurado: no se van a poder solicitar facturas ni enviar presentaciones.</div>`}
    <div class="barra"><button class="btn primario" id="fpRel">Iniciar relevamiento</button>${FP.sub === "SEROS" ? ` <a class="btn" href="${esc(sec.portal)}" target="_blank" rel="noopener noreferrer">Abrir la extranet de SEROS</a>` : ""}
      <button class="btn" id="fpMan">Cargar ${FP.sub === "SEROS" ? "relevamiento" : "factura"} a mano</button>
      ${S.me.rol === "admin" && r.filas.length ? `<button class="btn peligro" id="fpVaciar">Eliminar todo lo relevado</button>` : ""}
      <span class="suave">${FP.sub === "SEROS" ? "Extranet del ISSyS · prestadores que no están de baja · pagos sin comprobante presentado (columna Bruto)" : `EVWEB · obra social ${esc(sec.codigo)} · facturas emitidas en el mes · no duplica las ya cargadas`}</span></div>
    ${fpAuto(FP.cfg, FP.sub)}
    <div id="fpJob"></div>
    ${tabla([{ k: "numero", t: FP.sub === "SEROS" ? "Relevamiento" : "Factura" }, { k: "os_nombre", t: "Obra social" }, { k: "presentacion", t: "Presentación", f: f => asFecha(f.presentacion) },
      { k: "emision", t: "Emisión", f: f => asFecha(f.emision) }, { k: "vencimiento", t: "Vencimiento", f: f => asFecha(f.vencimiento) },
      { k: "total_cobrar", t: "Total a cobrar", num: true, f: f => pesos(f.total_cobrar) + (f.cuadra ? "" : ` <span class="et mal" title="La suma de la composición es ${pesos(f.suma)}">No cuadra</span>`) },
      { k: "filas", t: "Profesionales", num: true }, { k: "est", t: "Pend. · Solic. · Conf. · Compl.", f: f => `${f.estados.Pendiente} · ${f.estados.Solicitada} · ${f.estados.Confeccionada} · ${f.estados.Completada}` + (f.vencidas ? ` <span class="et mal">${f.vencidas} sin respuesta</span>` : "") },
      { k: "avance", t: "Avance", f: f => fpAvance(f.avance) }], r.filas,
    { vacio: FP.sub === "SEROS" ? "Todavía no hay relevamientos de SEROS." : "Todavía no hay facturas relevadas. Usá «Iniciar relevamiento» o cargá una a mano.", acciones: f => `<button class="btn mini" data-fac="${f.id}">Ver composición</button>${f.estados.Pendiente === f.filas ? ` <button class="btn mini peligro" data-fdel="${f.id}" data-num="${esc(f.numero)}">Eliminar</button>` : ""}` })}
    ${(FP.cfg.descartadas[FP.sub] || []).length ? `<p class="suave">Eliminadas, el relevamiento no las vuelve a traer: ${esc(FP.cfg.descartadas[FP.sub].join(", "))}. <button class="btn mini" id="fpRest">Permitir que vuelvan a traerse</button></p>` : ""}`;
  $$("[data-fdel]").forEach(b => b.onclick = async e => {
    e.stopPropagation();
    if (!await confirmar(`¿Eliminar la factura ${b.dataset.num}? El relevamiento no la va a volver a traer.`, "Eliminar", "peligro")) return;
    try { await api("/api/factprof/facturas/" + b.dataset.fdel, { method: "DELETE" }); toast("Factura eliminada"); asRecargar(); } catch (err) { fallo(err); }
  });
  if ($("#fpVaciar")) $("#fpVaciar").onclick = () => {
    modal(`<h3>Eliminar todo lo relevado de ${esc(sec.nombre)}</h3>
      <p>Se borran las <b>${r.filas.length}</b> ${FP.sub === "SEROS" ? "relevamientos" : "facturas"} de ${esc(sec.nombre)} con todo lo que tienen: filas de profesionales, solicitudes enviadas, comprobantes adjuntos, presentaciones y notas de crédito. Las demás obras sociales no se tocan.</p>
      <p class="error">No se puede deshacer. Los enlaces ya enviados a profesionales y obras sociales dejan de funcionar.</p>
      <form id="fVac" novalidate><label>Para confirmar, escribí ELIMINAR<input name="confirmacion" autocomplete="off"></label><p id="vacErr" class="error" role="alert"></p>
      <div class="pie"><button class="btn" type="button" data-cerrar>Cancelar</button><button class="btn peligro">Eliminar todo</button></div></form>`);
    $("#fVac").onsubmit = async ev => { ev.preventDefault();
      try { const x = await api("/api/factprof/vaciar", { json: { seccion: FP.sub, confirmacion: ev.target.confirmacion.value } }); cerrarModal(); toast(`Eliminado: ${x.facturas} facturas, ${x.filas} filas, ${x.archivos} archivos`); asRecargar(); }
      catch (x) { $("#vacErr").textContent = x.message; } };
  };
  if ($("#fpRest")) $("#fpRest").onclick = async () => { await api("/api/factprof/descartadas/restaurar", { json: { seccion: FP.sub } }); toast("En el próximo relevamiento se vuelven a traer"); asRecargar(); };
  $$("[data-fsub]").forEach(b => b.onclick = () => { clearInterval(S.pollBot); FP.sub = b.dataset.fsub; asRecargar(); });
  $$("[data-fac]").forEach(b => b.onclick = () => { FP.factura = +b.dataset.fac; FP.sel = new Set(); asRecargar(); });
  $$("#vista tbody tr").forEach(tr => tr.ondblclick = () => { FP.factura = +tr.dataset.id; FP.sel = new Set(); asRecargar(); });
  if ($("#fpRel")) $("#fpRel").onclick = fpFormRelevar;
  api("/api/factprof/job").then(({ job }) => {      // el relevamiento sigue en el servidor: al volver, se retoma su avance
    if (!job || !$("#fpJob")) return;
    if (job.seccion === FP.sub) fpSeguir(job.id);
    else $("#fpJob").innerHTML = `<div class="aviso info">Hay un relevamiento de ${esc((S_[job.seccion] || {}).nombre || job.seccion)} en curso. Sigue corriendo aunque trabajes en otra parte de la aplicación.</div>`;
  }).catch(() => {});
  $("#fpMan").onclick = fpFormManual;
};

function fpAuto(c, k) {
  const a = c.auto[k] || {}, ult = a.fecha ? `Última actualización ${esc(a.modo)}: ${asFecha(a.fecha.slice(0, 10))} ${esc(a.fecha.slice(11, 16))} · ${esc(a.texto)}` : "Todavía no se actualizó.";
  const acc = k === "SEROS" ? c.seros : c.evweb;
  const det = (a.avisos || []).length || a.diag ? `<details class="suave"><summary>Detalle de la última actualización</summary>${(a.avisos || []).map(x => `<div>${esc(x)}</div>`).join("")}
    ${a.diag ? `<div>Se guardó la pantalla que vio el relevamiento${S.me.rol === "admin" ? `: <a href="/api/factprof/diagnostico/${esc(a.diag)}">descargar diagnóstico</a>` : " (la descarga el administrador)"}.</div>` : ""}</details>` : "";
  if (acc.pausa) return `<div class="aviso">La actualización diaria está en pausa: ${esc(acc.pausa)}</div><p class="suave">${ult}</p>${det}`;
  return `<p class="suave">${acc.usuario ? (k === "SEROS" ? "El relevamiento de SEROS es manual: se hace con «Iniciar relevamiento»." : "Se actualiza sola todos los días con las facturas emitidas en el mes.") : k === "SEROS" ? "El relevamiento de SEROS es manual: se hace con «Iniciar relevamiento»." : "La actualización diaria no está activa: el administrador la activa en Configuración."} ${ult}</p>${det}`;
}

function fpFormRelevar() {
  const sec = FP.cfg.secciones[FP.sub], seros = FP.sub === "SEROS", acc = seros ? FP.cfg.seros : FP.cfg.evweb, guardado = acc.usuario && !acc.pausa, sis = seros ? "la extranet de SEROS" : "EVWEB", hoy = new Date(), mesHoy = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, "0")}`;
  modal(`<h3>Iniciar relevamiento · ${esc(sec.nombre)}</h3>
    <p class="suave">${seros ? "El sistema entra a la extranet del ISSyS, recorre uno por uno los prestadores de la asociación que no están de baja y toma los pagos que todavía no tienen el comprobante presentado por el total, con su importe Bruto. Puede tardar varios minutos."
      : `El sistema entra a EVWEB, busca en «Seguimiento de Facturas» las de la obra social ${esc(sec.codigo)} y trae la composición por profesional de las que todavía no estén cargadas.`} ${guardado ? "" : "El usuario y la contraseña se usan solo para este relevamiento: no se guardan."}</p>
    <form id="fRel" novalidate><div class="rejilla"><label>${seros ? "Pagos con orden de egreso desde el mes" : "Facturas emitidas en el mes"}<input type="month" name="mes" value="${mesHoy}" max="${mesHoy}" required></label>
      ${guardado ? `<p class="suave ancha">Se usa el usuario de ${sis} guardado en Configuración (${esc(acc.usuario)}).</p>` : `<label>Usuario de ${sis}<input name="usuario" autocomplete="off" required></label>
      <label>Contraseña de ${sis}<input type="password" name="clave" autocomplete="off" required></label>`}</div>${AS_PIE("Iniciar relevamiento")}</form>`);
  asEnvio($("#fRel"), async d => {
    if (!guardado && (!d.usuario.trim() || !d.clave)) throw new Error("Ingresá usuario y contraseña de " + sis + ".");
    const r = await api("/api/factprof/relevar", { json: { seccion: FP.sub, mes: d.mes, usuario: (d.usuario || "").trim(), clave: d.clave || "" } });
    cerrarModal(); fpSeguir(r.job);
  });
}

function fpSeguir(jid) {
  clearInterval(S.pollBot);
  const pintar = async () => {
    const caja = $("#fpJob"); if (!caja) return clearInterval(S.pollBot);
    const { job } = await api("/api/factprof/job?id=" + jid); if (!job) return clearInterval(S.pollBot);
    if (job.seccion !== FP.sub) return clearInterval(S.pollBot);      // se cambió de obra social: esta barra no corresponde acá
    const fin = job.estado !== "corriendo", res = job.resultado || {};
    caja.innerHTML = `<div class="aviso ${job.estado === "error" ? "" : fin ? "ok" : "info"}" role="status">
      ${fin ? "" : `<progress max="1" value="${job.progreso[1]}"></progress> <button class="btn mini peligro" id="fpDet" ${job.deteniendo ? "disabled" : ""}>${job.deteniendo ? "Deteniendo…" : "Detener"}</button> `}<b>${esc(job.estado === "error" ? "El relevamiento no terminó: " + job.error : job.progreso[0])}</b>
      ${fin && res.nuevas ? `<br>${FP.sub === "SEROS" ? "Relevamientos actualizados" : "Facturas nuevas"}: ${res.nuevas.length ? esc(res.nuevas.join(", ")) : "ninguna"}.` : ""}
      ${fin ? "" : `<br><span class="suave">Sigue corriendo aunque salgas de esta pantalla.</span>`}
      ${job.avisos.map(a => `<br>${esc(a)}`).join("")}
      ${fin && res.diagnostico ? `<br>Se guardó la pantalla que vio el relevamiento${S.me.rol === "admin" ? `: <a href="/api/factprof/diagnostico/${esc(res.diagnostico)}">descargar diagnóstico</a>` : " (lo descarga el administrador)"}. ` : ""}</div>`;
    if ($("#fpDet")) $("#fpDet").onclick = async () => { try { await api("/api/factprof/job/detener", { json: { id: jid } }); toast("Se detiene al terminar el paso en curso"); } catch (e) { fallo(e); } };
    if (!fin && FP.sub === "SEROS" && !FP.factura && (fpSeguir.n = (fpSeguir.n || 0) + 1) % 8 === 0) {      // SEROS va guardando: se refresca la lista cada tanto
      const r = await api("/api/factprof/facturas?seccion=SEROS"); const cuerpo = $("#vista tbody");
      if (r.filas.length && (!cuerpo || cuerpo.querySelectorAll("tr[data-id]").length !== r.filas.length)) return asRecargar();
    }
    if (fin) { clearInterval(S.pollBot); if (res.nuevas && res.nuevas.length) { const h = caja.innerHTML; await asRecargar(); if ($("#fpJob")) $("#fpJob").innerHTML = h; } }
  };
  pintar().catch(fallo); S.pollBot = setInterval(() => pintar().catch(() => {}), 2500);
}

function fpFormManual() {
  const seros = FP.sub === "SEROS";
  modal(`<h3>Cargar ${seros ? "relevamiento de SEROS" : "factura"} a mano</h3>
    <p class="suave">${seros ? "Poné un nombre al relevamiento (por ejemplo «SEROS 11/2026»)." : "Datos de la factura global, como figuran en «Seguimiento de Facturas» de EVWEB."} El período sale del mes de la presentación; lo podés cambiar.</p>
    <form id="fMan" novalidate><div class="rejilla">
      <label>${seros ? "Nombre del relevamiento" : "Factura (0000-00000000)"}<input name="numero" maxlength="40" autocomplete="off" required ${seros ? "" : `placeholder="0088-00000375"`}></label>
      <label>Presentación<input type="date" name="presentacion"></label><label>Emisión<input type="date" name="emision"></label><label>Vencimiento<input type="date" name="vencimiento"></label>
      <label>Total a cobrar<input name="total_cobrar" inputmode="decimal" autocomplete="off" placeholder="265.805.610,33" ${seros ? "" : "required"}></label>
      <label>Período desde<input type="date" name="periodo_desde"></label><label>Período hasta<input type="date" name="periodo_hasta"></label>
      <label class="ancha">Composición por profesional
        <textarea name="composicion" rows="8" required placeholder="Pegá acá las filas copiadas de «Detalles de importes facturado por profesional»"></textarea></label>
    </div><p class="suave">Columnas, en este orden: Profesional, Matrícula, Responsabilidad fiscal, Exento, Gravado, IVA, Debitado, Total a cobrar. Se pegan tal como se copian de la pantalla o de Excel${seros ? "; para SEROS poné el Bruto en «Total a cobrar» y cero en las demás" : ""}. No pegues «Intervenciones involucradas en la facturación».</p>
    ${AS_PIE("Cargar")}</form>`);
  asEnvio($("#fMan"), async d => {
    const r = await api("/api/factprof/facturas", { json: { ...d, seccion: FP.sub } });
    cerrarModal(); toast(r.cuadra ? `Se cargó ${r.numero} con ${r.filas} profesionales` : `Se cargó ${r.numero}, pero la suma de la composición (${pesos(r.suma)}) no coincide con el total a cobrar`, !r.cuadra);
    FP.factura = r.id; FP.sel = new Set(); asRecargar();
  });
}

async function fpComposicion() {
  const d = await api("/api/factprof/facturas/" + FP.factura), f = d.factura, sec = d.seccion, its = d.items, portal = sec.presentacion === "portal";
  FP.sel = new Set([...FP.sel].filter(id => its.some(i => i.id === id)));
  const dato = (r, v) => `<div><dt>${esc(r)}</dt><dd>${esc(v || "—")}</dd></div>`;
  const COLS_COMP = [{ k: "sel", t: "", f: i => (i.estado === "Completada" && f.seccion !== "MEDIFE") || i.total <= 0 ? "" : `<input type="checkbox" data-fsel="${i.id}" aria-label="Tildar ${esc(i.profesional)}" ${FP.sel.has(i.id) ? "checked" : ""}>` },
      { k: "profesional", t: "Profesional", f: i => esc(i.profesional) + (i.en_padron ? (i.mail_padron ? "" : `<small class="rojo">Sin mail en el padrón</small>`) : `<small class="rojo">No está en el padrón</small>`) },
      { k: "matricula", t: "Matrícula" }, { k: "resp_fiscal", t: "Resp. fiscal" }, { k: "exento", t: "Exento", num: true, f: i => pesos(i.exento) }, { k: "gravado", t: "Gravado", num: true, f: i => pesos(i.gravado) },
      { k: "iva", t: "IVA", num: true, f: i => pesos(i.iva) }, { k: "debitado", t: "Debitado", num: true, f: i => pesos(i.debitado) }, { k: "total", t: "Total a cobrar", num: true, f: i => `<b>${pesos(i.total)}</b>` },
      { k: "tipo", t: "Comprobante", f: i => esc((i.tipo_comp || i.tipo_auto).replace("Factura de crédito electrónica (FCE)", "FCE")) },
      { k: "estado", t: "Estado", f: i => i.total <= 0 ? `<span class="suave">Sin importe a facturar</span>` : fpEstado(i) + (i.nc ? ` <span class="et info">NC: ${esc(i.nc)}</span>` : "") + (i.estado === "Solicitada" ? `<small>${asFecha(i.solicitada)}${i.solicitudes > 1 ? " · " + i.solicitudes + " solicitudes" : ""}</small>` : i.presentacion ? `<small>${esc(i.presentacion)}${i.lote ? " · lote " + esc(i.lote) : ""}</small>` : "") }];
  // Columnas en el orden que eligió el usuario (la de tildar queda siempre primera), filtro y orden de las filas.
  const base = f.seccion === "SEROS" ? fpColsSeros() : COLS_COMP, claveCols = "fp_comp_" + (f.seccion === "SEROS" ? "seros" : "os");
  const valor = (i, k) => k === "estado" ? i.estado : k === "tipo" ? (i.tipo_comp || i.tipo_auto || "") : k === "profesional" || k === "beneficiario" ? i.profesional
    : (i.detalle && i.detalle[k] !== undefined && f.seccion === "SEROS") ? i.detalle[k] : k === "bruto" ? i.total : i[k];
  const num = v => typeof v === "number" ? v : FP_RE_NUM.test(String(v || "").trim()) ? parseFloat(String(v).replace(FP_RE_SIGNOS, "").replace(",", ".")) : null;
  const q = FP.q.trim().toLowerCase();
  let vis = its.filter(i => (!q || (i.profesional + " " + (i.matricula || "")).toLowerCase().includes(q)) && (!FP.est || i.estado === FP.est));
  if (FP.ord) { const { k, dir } = FP.ord; vis = [...vis].sort((a, b) => { const x = valor(a, k), y = valor(b, k), nx = num(x), ny = num(y);
    return dir * (nx !== null && ny !== null ? nx - ny : String(x ?? "").localeCompare(String(y ?? ""), "es", { numeric: true })); }); }
  const cols = [base[0], ...ordenarCols(base.slice(1), claveCols)].map(c => FP.ord && FP.ord.k === c.k ? { ...c, t: c.t + (FP.ord.dir < 0 ? " ▼" : " ▲") } : c);
  $("#vista").innerHTML = `<div class="barra"><button class="btn" id="fpVolver">← Volver a ${esc(sec.nombre)}</button>
      ${its.every(i => i.estado === "Pendiente") ? `<button class="btn peligro" id="fpBorrar">Eliminar esta factura</button>` : ""}</div>
    <div class="tarjeta"><div class="asCab"><h3>${f.seccion === "SEROS" ? esc(f.numero) : "Factura " + esc(f.numero)}</h3>${f.cuadra ? `<span class="et ok">La composición cuadra</span>` : `<span class="et mal">No cuadra</span>`}</div>
      <dl class="detalleFila">${dato("Obra social", f.os_nombre)}${dato("Presentación", asFecha(f.presentacion))}${dato("Emisión", asFecha(f.emision))}${dato("Vencimiento", asFecha(f.vencimiento))}
        ${dato("Período a facturar", asFecha(f.periodo_desde) + " al " + asFecha(f.periodo_hasta))}${dato("Total a cobrar", pesos(f.total_cobrar))}${dato("Suma de la composición", pesos(f.suma))}${dato("Origen", f.origen === "bot" ? "Relevamiento automático" : "Carga manual · " + (f.creado_por || ""))}</dl>
      ${f.cuadra ? "" : `<div class="aviso">La suma de «Total a cobrar» de la composición no coincide con el total de la factura: diferencia de ${pesos(f.suma - f.total_cobrar)}. Revisala antes de solicitar.</div>`}</div>
    <div class="barra fpAcc"><label class="enLinea sinMargen"><input type="checkbox" id="fpTodas"> Tildar todas</label>
      <button class="btn primario" id="fpSol" disabled>Solicitar factura individual</button>
      ${portal ? `<a class="btn" href="${esc(sec.portal)}" target="_blank" rel="noopener noreferrer">Subir al portal de ${esc(sec.nombre)}</a><button class="btn ok" id="fpLote" disabled>Cargar N.º de lote</button>`
        : `<button class="btn" id="fpZip" disabled>Descargar ZIP</button><button class="btn ok" id="fpEnv" disabled>Enviar a la obra social</button>`}
      ${f.seccion === "MEDIFE" ? `<button class="btn" id="fpNc" disabled>Analizar débitos</button>` : ""}
      <span class="suave" id="fpCuenta"></span></div>
    <div class="filtros fpFiltros"><label>Buscar profesional o matrícula<input id="fpQ" type="search" value="${esc(FP.q)}" placeholder="Apellido, nombre o matrícula" autocomplete="off"></label>
      <label>Estado<select id="fpEst"><option value="">Todos</option>${["Pendiente", "Solicitada", "Confeccionada", "Completada"].map(e => `<option ${FP.est === e ? "selected" : ""}>${e}</option>`).join("")}</select></label>
      <span class="suave">${vis.length === its.length ? `${its.length} filas` : `${vis.length} de ${its.length} filas`} · clic en un encabezado para ordenar · arrastralo para mover la columna</span>
      <button class="btn mini" id="colsReset" type="button">Restablecer columnas</button></div>
    ${tabla(cols,
    vis, { mover: true, vacio: "Ninguna fila coincide con la búsqueda.", acciones: i => `${i.estado !== "Completada" ? `<button class="btn mini" data-adj="${i.id}">${i.archivos.length ? "Otro archivo" : "Adjuntar factura"}</button> ` : ""}<button class="btn mini" data-traza="${i.id}">Ver</button>` })}`;
  $("#fpVolver").onclick = () => { FP.factura = null; FP.q = ""; FP.est = ""; FP.ord = null; asRecargar(); };
  enlazarColumnas(claveCols, base.slice(1), fpComposicion);
  $$("#vista th[data-k]").forEach(th => { if (th.dataset.k === "sel") { th.draggable = false; th.classList.remove("movible"); th.title = ""; return; }
    th.onclick = () => { const k = th.dataset.k; FP.ord = !FP.ord || FP.ord.k !== k ? { k, dir: -1 } : FP.ord.dir < 0 ? { k, dir: 1 } : null; fpComposicion(); }; });   // mayor a menor, menor a mayor, sin orden
  $("#fpEst").onchange = e => { FP.est = e.target.value; fpComposicion(); };
  $("#fpQ").oninput = e => { FP.q = e.target.value; clearTimeout(FP.tq); FP.tq = setTimeout(async () => { await fpComposicion(); const c = $("#fpQ"); if (c) { c.focus(); c.setSelectionRange(c.value.length, c.value.length); } }, 300); };
  if ($("#fpBorrar")) $("#fpBorrar").onclick = async () => {
    if (!await confirmar(`¿Eliminar la factura ${f.numero}? El relevamiento no la va a volver a traer. Solo se puede mientras ninguna fila tenga solicitudes ni comprobantes.`, "Eliminar", "peligro")) return;
    try { await api("/api/factprof/facturas/" + f.id, { method: "DELETE" }); toast("Carga eliminada"); FP.factura = null; asRecargar(); } catch (e) { fallo(e); }
  };
  const sel = () => its.filter(i => FP.sel.has(i.id)), tildables = vis.filter(i => i.estado !== "Completada" && i.total > 0);
  const pintar = () => {
    const s = sel(), pide = s.filter(i => i.estado === "Pendiente" || i.estado === "Solicitada"), conf = s.filter(i => i.estado === "Confeccionada");
    $("#fpSol").disabled = !pide.length || pide.length !== s.length;
    if ($("#fpNc")) { const nuevas = s.filter(i => !i.nc); $("#fpNc").disabled = !nuevas.length; $("#fpNc").textContent = nuevas.length ? `Analizar débitos (${nuevas.length})` : "Analizar débitos"; }
    $("#fpSol").textContent = !s.length ? "Solicitar factura individual" : pide.every(i => i.estado === "Solicitada") && pide.length ? `Re-solicitar (${pide.length})` : `Solicitar factura individual (${pide.length})`;
    ["#fpLote", "#fpZip", "#fpEnv"].forEach(id => { if ($(id)) $(id).disabled = !conf.length || conf.length !== s.length; });
    $("#fpCuenta").textContent = s.length ? `${s.length} tildadas · ${pesos(s.reduce((a, i) => a + i.total, 0))}` : "Tildá filas para solicitar o presentar.";
    $("#fpTodas").checked = s.length > 0 && s.length === tildables.length;
  };
  $$("[data-fsel]").forEach(c => c.onchange = () => { c.checked ? FP.sel.add(+c.dataset.fsel) : FP.sel.delete(+c.dataset.fsel); pintar(); });
  $("#fpTodas").onchange = e => { FP.sel = new Set(e.target.checked ? tildables.map(i => i.id) : []); $$("[data-fsel]").forEach(c => c.checked = e.target.checked); pintar(); };
  $("#fpSol").onclick = () => fpFormSolicitar(sel(), f, sec, d.tope_fce);
  if ($("#fpLote")) $("#fpLote").onclick = () => fpFormLote(sel(), sec);
  if ($("#fpNc")) $("#fpNc").onclick = async () => {
    try { const r = await api("/api/factprof/nc", { json: { ids: sel().filter(i => !i.nc).map(i => i.id) } }); FP.sel = new Set(); toast(`${r.nuevas} partida(s) pasaron al análisis de notas de crédito`); asRecargar(); } catch (e) { fallo(e); }
  };
  if ($("#fpEnv")) $("#fpEnv").onclick = () => fpFormEnviar(sel(), sec);
  if ($("#fpZip")) $("#fpZip").onclick = async () => {
    try {
      const r = await fetch("/api/factprof/zip", { method: "POST", headers: { "X-Requested-With": "app", "Content-Type": "application/json" }, body: JSON.stringify({ ids: sel().map(i => i.id) }) });
      if (!r.ok) throw new Error((await r.json()).detail || "No se pudo armar el ZIP.");
      const a = document.createElement("a"); a.href = URL.createObjectURL(await r.blob()); a.download = `comprobantes_${f.seccion}.zip`; a.click(); URL.revokeObjectURL(a.href);
    } catch (e) { fallo(e); }
  };
  $$("[data-adj]").forEach(b => b.onclick = () => fpFormAdjuntar(its.find(i => i.id === +b.dataset.adj)));
  $$("[data-traza]").forEach(b => b.onclick = () => fpTraza(+b.dataset.traza));
  $$("#vista tbody tr").forEach(tr => tr.ondblclick = () => fpTraza(+tr.dataset.id));
  pintar();
}

function fpFormSolicitar(items, f, sec, tope) {
  const sinMail = items.filter(i => !i.mail_padron), otra = items.every(i => i.estado === "Solicitada");
  modal(`<h3>${otra ? "Re-solicitar" : "Solicitar"} factura individual · ${items.length} ${items.length === 1 ? "profesional" : "profesionales"}</h3>
    <p class="suave">A cada profesional le llega un mail con el comprobante a emitir en ARCA (destinatario ${esc(sec.razon_social || sec.nombre)}, CUIT ${esc(sec.cuit || "—")}), sus importes, el concepto y el botón «Responder y adjuntar factura». Tiene 2 días hábiles.</p>
    ${sinMail.length ? `<div class="aviso">${sinMail.length} no ${sinMail.length === 1 ? "tiene" : "tienen"} mail válido en el Padrón de profesionales y no se ${sinMail.length === 1 ? "va" : "van"} a solicitar: ${esc(sinMail.map(i => i.profesional).slice(0, 6).join("; "))}${sinMail.length > 6 ? "…" : ""}. Cargales el mail en Atención al socio → Padrón, o adjuntá vos la factura.</div>` : ""}
    <form id="fSol" novalidate><label>Tipo de comprobante<select name="tipo"><option value="">Automático: ${sec.fce ? `FCE si el total llega a ${pesos(tope)}; si no, factura electrónica` : "factura electrónica"}</option>${FP_TIPOS.map(t => `<option>${esc(t)}</option>`).join("")}</select></label>
    ${AS_PIE(otra ? "Re-solicitar" : "Enviar solicitudes")}</form>`);
  asEnvio($("#fSol"), async d => {
    const r = await api("/api/factprof/solicitar", { json: { ids: items.map(i => i.id), tipo: d.tipo } });
    cerrarModal(); FP.sel = new Set();
    toast(`${r.solicitadas} ${r.solicitadas === 1 ? "solicitud enviada" : "solicitudes enviadas"}${r.sin_mail.length ? ` · ${r.sin_mail.length} sin mail en el padrón` : ""}`, !r.solicitadas); asRecargar();
  });
}

function fpFormAdjuntar(i) {
  const FCE = "Factura de crédito electrónica (FCE)", FVE = "Factura electrónica", tipo = i.tipo_comp || i.tipo_auto || FVE;
  modal(`<h3>Adjuntar factura · ${esc(i.profesional)}</h3>
    <p class="suave">Para cuando la factura llega por otra vía (mail externo, en mano). La fila pasa a Confeccionada. PDF, PNG o JPG de hasta 5 MB.</p>
    <form id="fAdj" novalidate><label>Comprobante<input type="file" name="archivo" accept=".pdf,.png,.jpg,.jpeg" required></label>
      <p class="suave" id="adjLeido">Al elegir un PDF se leen sus datos; revisalos antes de adjuntar. Todos son obligatorios.</p>
      <div class="rejilla"><label>Punto de venta (4 dígitos)<input name="pto_venta" inputmode="numeric" maxlength="5" placeholder="0003" required></label>
        <label>N.º de comprobante (8 dígitos)<input name="nro_comp" inputmode="numeric" maxlength="8" placeholder="00000848" required></label>
        <label>Letra<select name="letra" required><option value="">Elegir…</option>${["A", "B", "C", "M"].map(l => `<option>${l}</option>`).join("")}</select></label>
        <label>Tipo de comprobante<select name="tipo" required>${[FVE, FCE].map(t => `<option ${t === tipo ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></label>
        <label id="adjVto">Vencimiento de la FCE<input type="date" name="vto" value="${esc(i.vto_sugerido || "")}"><small class="suave">${i.vto_sugerido ? "Según el cronograma. Corregilo si la factura dice otra fecha." : "El cronograma no tiene esta fecha: cargala a mano."}</small></label></div>
      ${AS_PIE("Adjuntar")}</form>`);
  const f = $("#fAdj"), malo = a => !a ? "Elegí el archivo de la factura." : !/\.(pdf|png|jpe?g)$/i.test(a.name) ? "El comprobante debe ser un archivo PDF, PNG o JPG." : a.size > 5 * 1024 * 1024 ? "El archivo supera los 5 MB." : "";
  const verVto = () => $("#adjVto").classList.toggle("oculto", !i.pide_vto || f.tipo.value !== FCE);
  f.tipo.onchange = verVto; verVto();
  f.archivo.onchange = async () => {
    const a = f.archivo.files[0]; $("#asErr").textContent = malo(a); if (malo(a)) return;
    $("#adjLeido").textContent = "Leyendo los datos del comprobante…";
    try {
      const fd = new FormData(); fd.append("archivo", a); const r = await api("/api/factprof/comprobante/leer", { method: "POST", body: fd });
      if (r.pto_venta) f.pto_venta.value = r.pto_venta; if (r.nro_comp) f.nro_comp.value = r.nro_comp; if (r.letra) f.letra.value = r.letra;
      if (/cr[eé]dito electr/i.test(r.tipo || "")) f.tipo.value = FCE; else if (/^factura/i.test(r.tipo || "")) f.tipo.value = FVE;
      verVto();
      $("#adjLeido").textContent = r.nro_comp ? `Datos leídos del PDF${r.concepto ? " · " + r.concepto : ""}. Revisalos antes de adjuntar.` : `${r.motivo || "No se pudieron leer los datos."} Completalos a mano.`;
    } catch (e) { $("#adjLeido").textContent = "No se pudieron leer los datos: completalos a mano."; }
  };
  f.onsubmit = async e => {
    e.preventDefault(); const a = f.archivo.files[0], pv = f.pto_venta.value.replace(/\D/g, ""), nro = f.nro_comp.value.replace(/\D/g, "");
    const err = malo(a) || (!pv || +pv === 0 || pv.length > 5 ? "Completá el punto de venta (cuatro dígitos)." : !nro || +nro === 0 ? "Completá el número de comprobante (ocho dígitos)." : !f.letra.value ? "Elegí la letra del comprobante." : i.pide_vto && f.tipo.value === FCE && !f.vto.value ? "Cargá el vencimiento de la factura de crédito electrónica." : "");
    if (err) return void ($("#asErr").textContent = err);
    const fd = new FormData(f);
    try { await api(`/api/factprof/items/${i.id}/comprobante`, { method: "POST", body: fd }); cerrarModal(); toast("Factura adjuntada: la fila quedó Confeccionada"); asRecargar(); } catch (x) { $("#asErr").textContent = x.message; }
  };
}

function fpFormLote(items, sec) {
  modal(`<h3>Cargar N.º de lote · ${items.length} ${items.length === 1 ? "comprobante" : "comprobantes"}</h3>
    <p class="suave">Después de subir los comprobantes al portal de ${esc(sec.nombre)}, cargá el número de lote que te dio. Recién ahí las filas quedan Completadas (100%).</p>
    <form id="fLote" novalidate><label>Número de lote de ${esc(sec.nombre)}<input name="lote" maxlength="40" autocomplete="off" required></label>${AS_PIE("Completar")}</form>`);
  asEnvio($("#fLote"), async d => {
    if (d.lote.trim().length < 2) throw new Error("Cargá el número de lote.");
    const r = await api("/api/factprof/presentar/lote", { json: { ids: items.map(i => i.id), lote: d.lote.trim() } });
    cerrarModal(); FP.sel = new Set(); toast(`Presentación ${r.codigo}: ${r.cantidad} completadas con el lote ${r.lote}`); asRecargar();
  });
}

function fpFormEnviar(items, sec) {
  const mails = sec.mails ? sec.mails.split(",").map(m => m.trim()).filter(Boolean) : [];
  modal(`<h3>Enviar a la obra social · ${items.length} ${items.length === 1 ? "comprobante" : "comprobantes"}</h3>
    <p class="suave">Se envía a los mails que elijas un enlace con los comprobantes tildados (${pesos(items.reduce((a, i) => a + i.total, 0))}) para que los descarguen uno a uno, y se genera el código de presentación. Las filas quedan Completadas (100%).</p>
    ${mails.length ? `<form id="fEnv" novalidate><fieldset class="asEnv"><legend>Enviar a</legend>${mails.map(m => `<label class="enLinea"><input type="checkbox" name="d" value="${esc(m)}"> ${esc(m)}</label>`).join("")}</fieldset>${AS_PIE("Enviar presentación")}</form>`
      : `<div class="aviso">No hay mails de destino cargados para ${esc(sec.nombre)}. Cargalos en Configuración.</div><div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`}`);
  if (!mails.length) return;
  asEnvio($("#fEnv"), async () => {
    const destinos = $$("#fEnv [name=d]:checked").map(c => c.value);
    if (!destinos.length) throw new Error("Elegí al menos un mail de destino.");
    const r = await api("/api/factprof/presentar/mail", { json: { ids: items.map(i => i.id), destinos } });
    cerrarModal(); FP.sel = new Set(); toast(`Presentación ${r.codigo} enviada: ${r.cantidad} completadas`); asRecargar();
  });
}

async function fpTraza(id) {
  const d = await api("/api/factprof/items/" + id), i = d.item;
  const dato = (r, v) => `<div><dt>${esc(r)}</dt><dd>${esc(v || "—")}</dd></div>`;
  modal(`<div class="asCab"><h3>${esc(i.profesional)}</h3>${fpEstado(i)}</div>
    <dl class="detalleFila">${dato("Matrícula", i.matricula)}${dato(i.seccion === "SEROS" ? "Relevamiento" : "Factura global", i.numero)}${dato("Total a cobrar", pesos(i.total))}${dato("Comprobante pedido", i.tipo_comp)}
      ${dato("Mail de la solicitud", i.mail)}${dato("Solicitada", asFecha(i.solicitada) + (i.solicitudes > 1 ? ` · ${i.solicitudes} veces` : ""))}${dato("Confeccionada", asFecha(i.confeccionada) + (i.origen_comp ? (i.origen_comp === "mail" ? " · por el profesional" : " · por el analista") : ""))}${dato("Completada", asFecha(i.completada) + (i.lote ? " · lote " + i.lote : ""))}</dl>
    <h3>Comprobantes</h3>${d.archivos.length ? `<ul class="fpArch">${d.archivos.map(a => `<li><a href="/api/factprof/archivos/${a.id}" download>${ICO_CLIP}${esc(a.nombre)}</a> <span class="suave">${asTam(a.bytes)} · ${asFecha(a.fecha)} · ${a.origen === "mail" ? "enviado por el profesional" : "cargado por el analista"}</span>
      <dl class="detalleFila fpComp">${dato("Tipo", a.tipo)}${dato("Letra", a.letra)}${dato("Punto de venta", a.pto_venta)}${dato("N.º de comprobante", a.nro_comp)}${a.vto ? dato("Vencimiento FCE", asFecha(a.vto)) : ""}${dato("Concepto", a.concepto)}</dl>
      <span class="suave">${a.lectura === "confirmado" ? "Datos confirmados por el analista al adjuntar." : a.lectura === "leido" ? "Datos leídos del PDF." : a.lectura === "manual" ? "Datos cargados a mano." : "No se pudieron leer los datos (imagen o PDF escaneado): cargalos a mano."}</span>
      <button class="btn mini" data-compd="${a.id}">${a.lectura === "sin_leer" ? "Cargar datos" : "Corregir datos"}</button></li>`).join("")}</ul>` : `<p class="suave">Todavía no hay comprobantes.</p>`}
    <h3>Trazabilidad</h3><ul class="asLista">${d.eventos.map(e => `<li><span>${asFecha(e.fecha)} · ${esc(e.usuario)}</span><p><b>${esc(e.tipo)}</b>${e.detalle ? " · " + esc(e.detalle) : ""}</p></li>`).join("")}</ul>
    <div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`);
  $$("[data-compd]").forEach(b => b.onclick = () => fpDatosComp(id, d.archivos.find(a => a.id === +b.dataset.compd)));
}

function fpDatosComp(itemId, a) {
  modal(`<h3>Datos del comprobante · ${esc(a.nombre)}</h3>
    <form id="fCompD" novalidate><div class="rejilla"><label>Tipo<input name="tipo" maxlength="60" value="${esc(a.tipo || "")}" placeholder="Factura A"></label>
      <label>Letra<select name="letra"><option value="">—</option>${["A", "B", "C", "M"].map(l => `<option ${a.letra === l ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label>Punto de venta<input name="pto_venta" inputmode="numeric" maxlength="5" value="${esc(a.pto_venta || "")}"></label>
      <label>N.º de comprobante<input name="nro_comp" inputmode="numeric" maxlength="8" value="${esc(a.nro_comp || "")}"></label>
      <label>Vencimiento (solo FCE de MEDIFE)<input type="date" name="vto" value="${esc(a.vto || "")}"></label>
      </div><label>Concepto<textarea name="concepto" maxlength="300" rows="3">${esc(a.concepto || "")}</textarea></label>
      <div class="pie"><button type="button" class="btn" id="fCompV">Volver</button><button class="btn primario">Guardar</button></div></form>`);
  $("#fCompV").onclick = () => fpTraza(itemId);
  $("#fCompD").onsubmit = async ev => { ev.preventDefault();
    try { await api("/api/factprof/archivos/" + a.id + "/datos", { method: "PUT", json: Object.fromEntries(new FormData(ev.target)) }); toast("Datos guardados"); fpTraza(itemId); } catch (e) { fallo(e); } };
}

VISTAS.fp_present = async () => {
  $("#subtitulo").textContent = "Cada envío a una obra social, con su código interno.";
  await fpCfg();
  const r = await api("/api/factprof/presentaciones");
  $("#vista").innerHTML = tabla([{ k: "codigo", t: "Código" }, { k: "seccion", t: "Obra social", f: p => esc(FP.cfg.secciones[p.seccion].nombre) }, { k: "fecha", t: "Fecha", f: p => asFecha(p.fecha) }, { k: "usuario", t: "Presentó" },
    { k: "facturas", t: "Factura de origen", f: p => esc(p.facturas.join(", ") || "—") },
    { k: "comprobantes", t: "Comprobante del profesional", f: p => p.comprobantes.length ? `<ul class="presDet">${p.comprobantes.slice(0, 4).map(x => `<li>${esc(x.comprobante || "Sin datos del comprobante")} · ${esc(x.profesional)}</li>`).join("")}</ul>${p.comprobantes.length > 4 ? `<button class="btn mini" data-pres="${p.id}">Ver los ${p.comprobantes.length}</button>` : ""}` : "—" },
    { k: "cantidad", t: "Comprobantes", num: true }, { k: "total", t: "Total", num: true, f: p => pesos(p.total) }, { k: "lote", t: "Lote", f: p => esc(p.lote || "—") }, { k: "destino", t: "Destino", f: p => esc(p.lote ? "Portal" : p.destino) },
    { k: "mail_estado", t: "Mail", f: p => p.lote ? "—" : p.mail_estado === "enviado" ? `<span class="et ok">Enviado</span>` : p.mail_estado === "enviando" ? `<span class="et info">Enviando</span>` : `<span class="et mal">No salió</span>` }],
  r.filas, { vacio: "Todavía no hay presentaciones." });
  $$("[data-pres]").forEach(b => b.onclick = () => { const p = r.filas.find(x => x.id === +b.dataset.pres);
    modal(`<h3>Presentación ${esc(p.codigo)} · ${p.comprobantes.length} comprobantes</h3>${tabla([{ k: "factura", t: "Factura de origen" }, { k: "profesional", t: "Profesional" }, { k: "matricula", t: "Matrícula" },
      { k: "comprobante", t: "Comprobante", f: x => esc(x.comprobante || "Sin datos") }, { k: "total", t: "Importe", num: true, f: x => pesos(x.total) }], p.comprobantes)}<div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`); });
};

VISTAS.fp_config = async () => {
  $("#subtitulo").textContent = "Datos que van en el mail de solicitud y destinos de las presentaciones.";
  const c = await fpCfg();
  const adm = S.me.rol === "admin", dg = adm ? (await api("/api/factprof/diagnosticos")).filas : [];
  const acceso = (k, titulo, texto, nombre, secs) => { const x = c[k]; return `<div class="tarjeta"><h3>${titulo}</h3><p class="suave">${texto} La contraseña se guarda cifrada y no se muestra a nadie.</p>
      ${x.pausa ? `<div class="aviso">En pausa: ${esc(x.pausa)}</div>` : ""}
      <p>${x.usuario ? `<span class="et ok">Activa</span> Usuario guardado: <b>${esc(x.usuario)}</b>` : `<span class="et avi">No activa</span> No hay usuario guardado.`}</p>
      ${secs.map(s_ => { const a = c.auto[s_] || {}; return `<p class="suave"><b>${esc(c.secciones[s_].nombre)}:</b> ${a.fecha ? `${asFecha(a.fecha.slice(0, 10))} ${esc(a.fecha.slice(11, 16))} (${esc(a.modo)}) · ${esc(a.texto)}` : "todavía no se actualizó"}</p>`; }).join("")}
      ${adm ? `<form class="asEnLinea fAcc" data-sis="${k}" novalidate><label>Usuario de ${nombre}<input name="usuario" autocomplete="off" maxlength="80" value="${esc(x.usuario)}" required></label>
        <label>Contraseña de ${nombre}<input type="password" name="clave" autocomplete="new-password" maxlength="200" required></label><button class="btn primario">Guardar y activar</button>
        ${x.usuario ? `<button type="button" class="btn peligro" data-accb="${k}">Desactivar y borrar</button>` : ""}<p class="error" role="alert"></p></form>` : `<p class="suave">La activa o desactiva el administrador.</p>`}</div>`; };
  $("#vista").innerHTML = `<div class="tarjeta"><h3>Casilla de salida de los mails</h3>
      <p>${c.mail_configurado ? `Las solicitudes de factura y las presentaciones salen desde <b>${esc(c.mail_desde)}</b>${c.mail_propio ? "" : " (la misma casilla de Atención al socio)"}.` : `<span class="et mal">Sin configurar</span> No hay casilla de salida: no se pueden solicitar facturas ni enviar presentaciones.`}</p>
      <p class="suave">Se cambia en Easypanel, en las variables del servicio: FP_SMTP_USER, FP_SMTP_PASSWORD y, si hace falta, FP_SMTP_FROM, FP_SMTP_HOST y FP_SMTP_PORT. Por seguridad, la contraseña de la casilla no se carga desde la app.</p></div>` + acceso("evweb", "Actualización diaria desde EVWEB", "Con un usuario de EVWEB guardado, todos los días el sistema busca las facturas emitidas en el mes de MEDIFE, SWISS MEDICAL y OSDE y agrega las nuevas con su composición.", "EVWEB", ["MEDIFE", "SWISS", "OSDE"])
    + acceso("seros", "Usuario de la extranet de SEROS", "El relevamiento de SEROS no se hace solo: se inicia a mano desde «Relevar y seguimiento». Con el usuario de la extranet del ISSyS guardado acá no hace falta escribirlo cada vez.", "la extranet", ["SEROS"]) + `
    ${adm ? `<div class="tarjeta"><h3>Pantallas guardadas por los relevamientos</h3>
      <p class="suave">Cuando un relevamiento no puede leer bien una pantalla de EVWEB o de la extranet, guarda lo que vio. Sirven para ajustar el relevamiento; traen datos reales, así que las descarga solo el administrador.</p>
      ${dg.length ? dg.map(x => `<div><a href="/api/factprof/diagnostico/${esc(x.nombre)}">${esc(x.nombre)}</a> <span class="suave">· ${asFecha(x.fecha.slice(0, 10))} ${esc(x.fecha.slice(11))} · ${x.kb} KB</span></div>`).join("") : `<p class="suave">No hay ninguna guardada.</p>`}</div>` : ""}
    <div class="tarjeta"><h3>Factura de crédito electrónica (FCE)</h3>
      <p class="suave">Para MEDIFE, SWISS MEDICAL y OSDE se pide FCE cuando el total a emitir llega a este monto; por debajo, factura electrónica. SEROS siempre pide factura electrónica. El monto se actualiza en abril de cada año.</p>
      <form id="fTope" class="asEnLinea"><label>Monto a partir del cual corresponde FCE<input name="tope_fce" inputmode="decimal" value="${esc(Number(c.tope_fce).toLocaleString("es-AR", { minimumFractionDigits: 2 }))}" required></label><button class="btn primario">Guardar</button></form></div>
    ${Object.entries(c.secciones).map(([k, s]) => `<div class="tarjeta"><h3>${esc(s.nombre)}</h3>
      <p class="suave">${s.codigo ? `Código en EVWEB: ${esc(s.codigo)} · ` : ""}Se presenta ${s.presentacion === "portal" ? "por el portal, con número de lote" : "enviando el ZIP por mail"}.</p>
      <form data-sec="${k}" class="fpSec" novalidate><div class="rejilla">
        <label>CUIT<input name="cuit" maxlength="13" inputmode="numeric" value="${esc(s.cuit)}"></label><label>Condición fiscal<input name="cond_fiscal" maxlength="80" value="${esc(s.cond_fiscal)}" placeholder="Responsable inscripto"></label>
        <label class="ancha">Razón social<input name="razon_social" maxlength="160" value="${esc(s.razon_social)}"></label>
        ${s.presentacion === "mail" ? `<label class="ancha">Mails de destino de las presentaciones (separados por coma)<input name="mails" maxlength="600" value="${esc(s.mails)}"></label>` : ""}
      </div><p class="error" role="alert"></p><button class="btn primario">Guardar ${esc(s.nombre)}</button></form></div>`).join("")}`;
  $$("form.fAcc").forEach(f => f.onsubmit = async e => {
    e.preventDefault(); const d = Object.fromEntries(new FormData(f));
    try { await api("/api/factprof/evweb", { method: "PUT", json: { ...d, sistema: f.dataset.sis } }); toast("Actualización diaria activada"); asRecargar(); } catch (err) { f.querySelector(".error").textContent = err.message; }
  });
  $$("[data-accb]").forEach(b => b.onclick = async () => { await api("/api/factprof/evweb?sistema=" + b.dataset.accb, { method: "DELETE" }); toast("Usuario borrado"); asRecargar(); });
  asEnvio($("#fTope"), async d => { await api("/api/factprof/config", { method: "PUT", json: { tope_fce: d.tope_fce } }); toast("Monto de FCE guardado"); asRecargar(); });
  $$("form.fpSec").forEach(f => f.onsubmit = async e => {
    e.preventDefault(); const d = Object.fromEntries(new FormData(f));
    try { await api("/api/factprof/config", { method: "PUT", json: { ...d, seccion: f.dataset.sec } }); toast("Datos guardados"); asRecargar(); } catch (err) { f.querySelector(".error").textContent = err.message; }
  });
};

/* ───────────── Análisis de notas de crédito (MEDIFE) ───────────── */
const ncEstado = n => `<span class="et ${{ Solicitado: "avi", Analizado: "info", Reclamado: "info", "NC solicitada": "info", "NC recibida": "info", Finalizada: "ok" }[n.estado] || "info"}">${esc(n.estado)}</span>`
  + (n.nc_mail_estado === "error" || n.nc_mail_estado === "sin configurar" || n.reclamo_mail === "error" || n.reclamo_mail === "sin configurar" ? ` <span class="et mal">Mail no salió</span>` : "");
const ncCorr = n => n.corresponde === "si" ? "Sí corresponde" : n.corresponde === "no" ? "No corresponde" : "—";

VISTAS.fp_nc = async () => {
  $("#subtitulo").textContent = "Débitos de MEDIFE sobre las facturas de los profesionales: análisis, reclamo y nota de crédito.";
  if (FP.ncFactura) return ncPartidas();
  const r = await api("/api/factprof/nc");
  $("#vista").innerHTML = `<p class="suave">Las partidas se traen desde la composición de una factura de MEDIFE: tildá las filas y usá «Analizar débitos».</p>` + tabla([
    { k: "numero", t: "Factura" }, { k: "os_nombre", t: "Obra social" }, { k: "emision", t: "Emisión", f: f => asFecha(f.emision) }, { k: "total_cobrar", t: "Total a cobrar", num: true, f: f => pesos(f.total_cobrar) },
    { k: "partidas", t: "Partidas", num: true }, { k: "importe", t: "Débitos", num: true, f: f => pesos(f.importe) },
    { k: "estados", t: "Solic. · Analiz. · Reclam. · NC sol. · NC rec. · Final.", f: f => r.estados.map(e => f.estados[e]).join(" · ") }],
  r.filas, { vacio: "Todavía no hay partidas en análisis.", acciones: f => `<button class="btn mini" data-ncf="${f.id}">Ver partidas</button>` });
  $$("[data-ncf]").forEach(b => b.onclick = () => { FP.ncFactura = +b.dataset.ncf; asRecargar(); });
  $$("#vista tbody tr").forEach(tr => tr.ondblclick = () => { if (tr.dataset.id) { FP.ncFactura = +tr.dataset.id; asRecargar(); } });
};

async function ncPartidas() {
  const d = await api("/api/factprof/nc/factura/" + FP.ncFactura), f = d.factura;
  const dato = (r, v) => `<div><dt>${esc(r)}</dt><dd>${esc(v || "—")}</dd></div>`;
  $("#vista").innerHTML = `<div class="barra"><button class="btn" id="ncVolver">← Volver a las facturas</button></div>
    <div class="tarjeta"><div class="asCab"><h3>Factura ${esc(f.numero)}</h3></div>
      <dl class="detalleFila">${dato("Obra social", f.os_nombre)}${dato("Presentación", asFecha(f.presentacion))}${dato("Emisión", asFecha(f.emision))}${dato("Vencimiento", asFecha(f.vencimiento))}
        ${dato("Período", asFecha(f.periodo_desde) + " al " + asFecha(f.periodo_hasta))}${dato("Total a cobrar", pesos(f.total_cobrar))}${dato("Partidas en análisis", String(d.partidas.length))}
        ${dato("Débitos", pesos(d.partidas.reduce((a, n) => a + (n.importe || 0), 0)))}</dl></div>
    ${tabla([{ k: "profesional", t: "Profesional" }, { k: "matricula", t: "Matrícula" }, { k: "total", t: "Total a cobrar", num: true, f: n => pesos(n.total) },
      { k: "importe", t: "Débito", num: true, f: n => n.importe ? `<b>${pesos(n.importe)}</b>` : "—" }, { k: "motivo_debito", t: "Motivo del débito", f: n => esc(n.motivo_debito || "—") },
      { k: "corresponde", t: "¿Corresponde?", f: ncCorr }, { k: "archivos", t: "Archivos", num: true }, { k: "estado", t: "Estado", f: ncEstado }],
    d.partidas, { vacio: "Sin partidas.", acciones: n => `<button class="btn mini" data-ncg="${n.id}">Gestionar</button>` })}`;
  $("#ncVolver").onclick = () => { FP.ncFactura = null; asRecargar(); };
  $$("[data-ncg]").forEach(b => b.onclick = () => ncGestion(+b.dataset.ncg));
  $$("#vista tbody tr").forEach(tr => tr.ondblclick = () => { if (tr.dataset.id) ncGestion(+tr.dataset.id); });
}

async function ncGestion(id) {
  const d = await api("/api/factprof/nc/" + id), n = d.nc, e = n.estado;
  const dato = (r, v) => `<div><dt>${esc(r)}</dt><dd>${esc(v || "—")}</dd></div>`;
  const edita = e === "Solicitado" || e === "Analizado", si = n.corresponde === "si";
  const fc = d.factura_prof[0];
  const acc = [];
  if (e === "Solicitado") acc.push(`<button class="btn peligro" id="ncQuitar">Quitar del análisis</button>`);
  if ((e === "Analizado" && n.corresponde === "no") || e === "Reclamado") acc.push(`<div class="ncPaso"><h3>Reclamo a MEDIFE</h3>
      <p class="suave">Se envía un mail a MEDIFE con el motivo del reclamo. Si adjuntaste la solicitud de débito o documentación, van en el mail; los adjuntos son opcionales.${n.reclamado ? ` Último envío: ${asFecha(n.reclamado)} a ${esc(n.reclamo_destino || "")}.` : ""}</p>
      <label>Mails de MEDIFE para el reclamo (separados por coma)<input id="ncDest" value="${esc(n.reclamo_destino || d.reclamo_mails)}" maxlength="400"></label>
      <div class="barra"><button class="btn primario" id="ncReclamar">${e === "Reclamado" ? "Reenviar reclamo" : "Reclamar"}</button>
      ${e === "Reclamado" ? `<button class="btn ok" data-ncres="aceptado">MEDIFE aceptó el reclamo</button><button class="btn" data-ncres="rechazado">MEDIFE lo rechazó</button>` : ""}</div></div>`);
  if ((e === "Analizado" && si) || e === "NC solicitada") acc.push(`<div class="ncPaso"><h3>Solicitud de la nota de crédito</h3>
      <p class="suave">Mail al profesional (${esc(d.mail_profesional || "sin mail en el Padrón")}) con el botón para responder y adjuntarla.${n.nc_solicitada ? ` Última solicitud: ${asFecha(n.nc_solicitada)}${n.nc_solicitudes > 1 ? " · " + n.nc_solicitudes + " veces" : ""}.` : ""}
      Si llega por otra vía, adjuntala abajo como «Nota de crédito».</p>
      <label>Tipo de comprobante<select id="ncTipo">${d.tipos_nc.map(t => `<option ${(n.nc_tipo || (n.tipo_comp && n.tipo_comp.includes("FCE") ? d.tipos_nc[1] : d.tipos_nc[0])) === t ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></label>
      <div class="barra"><button class="btn primario" id="ncSolicitar">${e === "NC solicitada" ? "Re-solicitar NC" : "Solicitar NC"}</button></div></div>`);
  if (e === "NC recibida") acc.push(`<div class="ncPaso"><h3>Presentación en MEDIFE</h3><p class="suave">Subí la nota de crédito al portal y, cuando esté presentada, tildá «Enviada» para finalizar la gestión.</p>
      <div class="barra"><a class="btn" href="${esc(d.portal)}" target="_blank" rel="noopener noreferrer">Ir al portal de MEDIFE</a><button class="btn ok" id="ncEnviada">Enviada</button></div></div>`);
  const clases = Object.entries(d.clases).filter(([k]) => k !== "nc" || (si && ["Analizado", "NC solicitada", "NC recibida"].includes(e)));
  modal(`<div class="asCab"><h3>${esc(n.profesional)}</h3>${ncEstado(n)}</div>
    <dl class="detalleFila">${dato("Matrícula", n.matricula)}${dato("Factura global", n.numero)}${dato("Total a cobrar", pesos(n.total))}${dato("Factura del profesional", fc ? `${fc.tipo || "Factura"} ${fc.pto_venta}-${fc.nro_comp}` : "")}
      ${dato("Débito", n.importe ? pesos(n.importe) : "")}${n.importe ? dato("Neto gravado", pesos(n.gravado)) + dato("IVA", pesos(n.iva)) + dato("Exento", pesos(n.exento)) : ""}${dato("¿Corresponde?", ncCorr(n))}${dato("Analizado", asFecha(n.analizado))}${dato("Finalizada", asFecha(n.finalizada))}</dl>
    <h3>Análisis del débito</h3>
    ${edita ? `<form id="fNcA" novalidate><div class="rejilla">${[["gravado", "Neto gravado"], ["iva", "IVA"], ["exento", "Exento"]].map(([k, t]) => `<label>${t}<input name="${k}" inputmode="decimal" value="${n.importe ? Number(n[k] || 0).toFixed(2).replace(".", ",") : ""}" placeholder="0,00"></label>`).join("")}
        <label>Total del débito<input name="total" readonly tabindex="-1" class="soloLectura" value="${n.importe ? pesos(n.importe) : pesos(0)}"></label></div><div class="rejilla">
        <label>¿Corresponde el débito?<select name="corresponde"><option value="">Elegir…</option><option value="si" ${si ? "selected" : ""}>Sí corresponde</option><option value="no" ${n.corresponde === "no" ? "selected" : ""}>No corresponde</option></select></label></div>
        <label>Motivo del débito<textarea name="motivo_debito" rows="2" maxlength="600">${esc(n.motivo_debito || "")}</textarea></label>
        <label id="ncMotNo">Por qué no corresponde<textarea name="motivo_no" rows="2" maxlength="600">${esc(n.motivo_no || "")}</textarea></label>
        <p id="ncErrA" class="error" role="alert"></p><div class="barra"><button class="btn primario">Guardar análisis</button></div></form>`
      : `<dl class="detalleFila">${dato("Motivo del débito", n.motivo_debito)}${n.motivo_no ? dato("Por qué no corresponde", n.motivo_no) : ""}${n.reclamo_resultado ? dato("Resultado del reclamo", n.reclamo_resultado) : ""}</dl>`}
    <h3>Archivos</h3>${d.archivos.length ? `<ul class="fpArch">${d.archivos.map(a => `<li><a href="/api/factprof/nc/archivos/${a.id}" download>${ICO_CLIP}${esc(a.nombre)}</a>
        <span class="suave">${esc(d.clases[a.clase])} · ${asTam(a.bytes)} · ${asFecha(a.fecha)} · ${a.origen === "mail" ? "enviada por el profesional" : "cargada por el analista"}</span>
        ${a.clase === "nc" ? `<dl class="detalleFila fpComp">${dato("Tipo", a.tipo)}${dato("Punto de venta", a.pto_venta)}${dato("N.º de comprobante", a.nro_comp)}${dato("Concepto", a.concepto)}</dl>` : ""}</li>`).join("")}</ul>` : `<p class="suave">Todavía no hay archivos.</p>`}
    ${e === "Finalizada" ? "" : `<form id="fNcF" novalidate><div class="rejilla"><label>Tipo de archivo<select name="clase">${clases.map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></label>
        <label>Archivo (PDF, PNG o JPG · hasta 5 MB)<input type="file" name="archivo" accept=".pdf,.png,.jpg,.jpeg"></label></div><p class="suave">Elegí primero el tipo: el archivo se adjunta apenas lo seleccionás.</p><p id="ncErrF" class="error" role="alert"></p></form>`}
    ${acc.join("")}<p id="ncErr" class="error" role="alert"></p>
    <h3>Trazabilidad</h3><ul class="asLista">${d.eventos.map(v => `<li><span>${asFecha(v.fecha)} · ${esc(v.usuario)}</span><p><b>${esc(v.tipo)}</b>${v.detalle ? " · " + esc(v.detalle) : ""}</p></li>`).join("")}</ul>
    <div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`);
  const hecho = async (texto, cerrar) => { toast(texto); await asRecargar(); if (cerrar) cerrarModal(); else ncGestion(id); };
  const err = (m, donde = "#ncErr") => { if ($(donde)) $(donde).textContent = m; };
  if ($("#fNcA")) {
    const f = $("#fNcA"), verNo = () => $("#ncMotNo").classList.toggle("oculto", f.corresponde.value !== "no");
    f.corresponde.onchange = verNo; verNo();
    const aNum = v => { const t = String(v || "").trim().replace(/\s|\$/g, ""); return parseFloat(t.includes(",") ? t.replace(/\./g, "").replace(",", ".") : t) || 0; };
    const sumar = () => { f.total.value = pesos(aNum(f.gravado.value) + aNum(f.iva.value) + aNum(f.exento.value)); };
    [f.gravado, f.iva, f.exento].forEach(c => c.oninput = sumar); sumar();
    f.onsubmit = async ev => { ev.preventDefault();
      try { await api(`/api/factprof/nc/${id}/analisis`, { method: "PUT", json: Object.fromEntries(new FormData(f)) }); hecho("Análisis guardado"); } catch (x) { err(x.message, "#ncErrA"); } };
  }
  // Sube el archivo elegido. Devuelve false si había uno y no se pudo subir.
  const subir = async obligatorio => { const f = $("#fNcF"), a = f && f.archivo.files[0];
    if (!a) { if (obligatorio) err("Elegí el archivo.", "#ncErrF"); return !obligatorio; }
    if (!/\.(pdf|png|jpe?g)$/i.test(a.name)) return err("El archivo debe ser PDF, PNG o JPG.", "#ncErrF"), false;
    if (a.size > 5 * 1024 * 1024) return err("El archivo supera los 5 MB.", "#ncErrF"), false;
    const fd = new FormData(); fd.append("archivo", a);
    try { await api(`/api/factprof/nc/${id}/archivo?clase=${encodeURIComponent(f.clase.value)}`, { method: "POST", body: fd }); f.archivo.value = ""; return true; } catch (x) { err(x.message, "#ncErrF"); return false; } };
  if ($("#fNcF")) { $("#fNcF").onsubmit = async ev => { ev.preventDefault(); if (await subir(true)) hecho("Archivo adjuntado"); };
    $("#fNcF").archivo.onchange = async () => { err("", "#ncErrF"); if ($("#fNcF").archivo.files[0] && await subir(true)) hecho("Archivo adjuntado"); }; }
  if ($("#ncQuitar")) $("#ncQuitar").onclick = async () => { try { await api("/api/factprof/nc/" + id, { method: "DELETE" }); hecho("Partida quitada del análisis", true); } catch (x) { err(x.message); } };
  if ($("#ncReclamar")) $("#ncReclamar").onclick = async () => { if (!await subir(false)) return; try { await api(`/api/factprof/nc/${id}/reclamar`, { json: { destinos: $("#ncDest").value } }); hecho("Reclamo enviado a MEDIFE"); } catch (x) { err(x.message); } };
  $$("[data-ncres]").forEach(b => b.onclick = async () => { try { await api(`/api/factprof/nc/${id}/reclamo`, { json: { resultado: b.dataset.ncres } }); hecho(b.dataset.ncres === "aceptado" ? "Gestión finalizada" : "El débito queda firme: solicitá la NC"); } catch (x) { err(x.message); } });
  if ($("#ncSolicitar")) $("#ncSolicitar").onclick = async () => { if (!await subir(false)) return; try { await api(`/api/factprof/nc/${id}/solicitar`, { json: { tipo: $("#ncTipo").value } }); hecho("Nota de crédito solicitada al profesional"); } catch (x) { err(x.message); } };
  if ($("#ncEnviada")) $("#ncEnviada").onclick = async () => { try { await api(`/api/factprof/nc/${id}/enviada`, { json: {} }); hecho("Gestión finalizada"); } catch (x) { err(x.message); } };
}

/* SEROS: las columnas del detalle son las de «Resumen de Pagos Realizados» de la extranet, en el mismo orden. */
function fpColsSeros() {
  const d = (k, t, num) => ({ k, t, num, f: i => esc((i.detalle || {})[k] || (k === "beneficiario" ? i.profesional : k === "bruto" ? pesos(i.total).replace("$ ", "") : "—")) });
  return [{ k: "sel", t: "", f: i => i.estado === "Completada" || i.total <= 0 ? "" : `<input type="checkbox" data-fsel="${i.id}" aria-label="Tildar ${esc(i.profesional)}" ${FP.sel.has(i.id) ? "checked" : ""}>` },
    { k: "beneficiario", t: "Beneficiario", f: i => esc((i.detalle || {}).beneficiario || i.profesional) + (i.en_padron ? (i.mail_padron ? "" : `<small class="rojo">Sin mail en el padrón</small>`) : `<small class="rojo">No está en el padrón</small>`) },
    d("pedido", "Nro pedido actuación"), d("oe_nro", "Orden egreso · Nro"), d("oe_fecha", "Orden egreso · Fecha"), d("fecha_gasto", "Orden egreso · Fecha gasto"), d("expediente", "Expediente"), d("concepto", "Concepto"),
    d("bruto", "Bruto ($)", true), d("honorarios", "Honorarios ($)", true), d("gastos", "Gastos ($)", true), d("adelanto", "Adelanto On Line ($)", true),
    d("pagado_total", "Pagado · Total ($)", true), d("fecha_pago", "Fecha pago"), d("issys", "ISSyS ($)", true), d("ganancias", "Ganancias ($)", true), d("ibrutos", "I. brutos ($)", true),
    d("embargos", "Embargos y cesiones ($)", true), d("adelanto_pagado", "Adelanto On Line ($)", true), d("neto", "Neto ($)", true), d("porcentaje", "Porcentaje pago", true),
    { k: "presento", t: "Presentó comprobantes por total", f: () => `<span class="rojo" title="No presentó">✕</span>` },
    { k: "estado", t: "Estado", f: i => fpEstado(i) + (i.estado === "Solicitada" ? `<small>${asFecha(i.solicitada)}${i.solicitudes > 1 ? " · " + i.solicitudes + " solicitudes" : ""}</small>` : i.presentacion ? `<small>${esc(i.presentacion)}</small>` : "") }];
}
