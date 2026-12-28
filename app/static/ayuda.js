"use strict";
/* Ayuda: tutoriales en video y preguntas frecuentes de cada sección, consultas al administrador y su administración. */

const AY_SECCIONES = [["ay_inicio", "Tutoriales y preguntas"], ["ay_consultas", "Mis consultas"], ["ay_admin", "Administrar ayuda"]];
const AY = { d: null, sec: null, tema: "", busca: "", abierta: null, solapa: "consultas", fsec: "" };
const ayVisibles = () => AY_SECCIONES.filter(([id]) => id !== "ay_admin" || S.me.rol === "admin");
const ayNombre = id => (AY.d.secciones.find(s => s.id === id) || {}).nombre || id;
const ayDur = s => s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "";
const AY_PLAY = `<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M5 3.2v9.6L13 8z" fill="#1e3a8a"/></svg>`;

/* Texto de una respuesta: renglones; «1. » arma lista numerada, «- » lista simple y **así** va la negrita */
function ayTexto(t) {
  const fmt = s => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  let html = "", lista = "";
  const cerrar = () => { if (lista) { html += `</${lista}>`; lista = ""; } };
  String(t || "").split(/\n+/).map(r => r.trim()).filter(Boolean).forEach(r => {
    const n = /^\d+[.)]\s+(.*)$/.exec(r), g = /^[-•]\s+(.*)$/.exec(r);
    const quiero = n ? "ol" : g ? "ul" : "";
    if (quiero !== lista) { cerrar(); if (quiero) { html += `<${quiero}>`; lista = quiero; } }
    html += quiero ? `<li>${fmt((n || g)[1])}</li>` : `<p>${fmt(r)}</p>`;
  });
  cerrar();
  return html;
}

async function ayCargar() { AY.d = await api("/api/ayuda/todo"); return AY.d; }

function ayVerVideo(id) {
  const v = AY.d.videos.find(x => x.id === id);
  if (!v) return;
  modal(`<div class="asCab"><h3>${esc(v.titulo)}</h3></div>${v.descripcion ? `<p class="suave">${esc(v.descripcion)}</p>` : ""}
    <video class="ayVideo" controls autoplay preload="metadata" src="/api/ayuda/video/${v.id}"></video>
    <div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`);
  $("#modalCaja").classList.add("ancha");
  // Al cerrarse el diálogo (botón, Escape o clic afuera) el video se detiene
  const ojo = new MutationObserver(() => { if (!$("#modal").classList.contains("oculto")) return;
    ojo.disconnect(); const x = $("#modalCaja video"); if (x) { x.pause(); x.removeAttribute("src"); x.load(); } $("#modalCaja").classList.remove("ancha"); });
  ojo.observe($("#modal"), { attributes: true, attributeFilter: ["class"] });
  $("#modalCaja video").onerror = () => { $("#modalCaja video").outerHTML = `<div class="aviso mal">El video no se pudo reproducir. Avisale al administrador.</div>`; };
}

function ayConsultar(seccion) {
  modal(`<h3>Enviar una consulta</h3><p class="suave">Si no encontraste la respuesta, escribinos. La consulta le llega al administrador; la respuesta la ves en «Mis consultas» y te llega por mail.</p>
    <form id="fAyCon" novalidate><div class="rejilla">
      <label>Sección<select name="seccion">${AY.d.secciones.map(s => `<option value="${s.id}" ${s.id === seccion ? "selected" : ""}>${esc(s.nombre)}</option>`).join("")}</select></label>
      <label class="ancha">Tu consulta<textarea name="texto" rows="5" maxlength="2000" placeholder="Contanos qué estabas haciendo y qué pasó. Si hay un mensaje en pantalla, copialo tal cual."></textarea></label>
    </div>${AS_PIE("Enviar consulta")}</form>`);
  asEnvio($("#fAyCon"), async d => { await api("/api/ayuda/consulta", { json: d }); cerrarModal(); toast("Consulta enviada. Te avisamos cuando esté respondida."); if (S.sec === "ay_consultas") asRecargar(); });
}

/* ───────────── Tutoriales y preguntas ───────────── */

const ayVideoHtml = (v, i, conSec) => `<button class="ayV" data-video="${v.id}"><span class="ayMnt t${i % 3}"><span class="ayPlay">${AY_PLAY}</span>${v.duracion ? `<span class="ayDur">${ayDur(v.duracion)}</span>` : ""}</span>
  <span class="ayT"><b>${esc(v.titulo)}</b><small>${esc(conSec ? ayNombre(v.seccion) + (v.descripcion ? " · " + v.descripcion : "") : v.descripcion)}</small></span></button>`;

const ayFaqHtml = (f, conSec) => {
  const v = f.video_id && AY.d.videos.find(x => x.id === f.video_id);
  return `<details class="ayFaq" data-faq="${f.id}" ${AY.abierta === f.id ? "open" : ""}><summary>${esc(f.pregunta)}${conSec ? `<span class="et info">${esc(ayNombre(f.seccion))}</span>` : ""}</summary>
    <div class="ayResp">${ayTexto(f.respuesta)}
      <div class="ayUtil"><span data-voto-txt>${f.mi_voto == null ? "¿Te sirvió esta respuesta?" : f.mi_voto ? "Marcaste que te sirvió." : "Marcaste que no te sirvió."}</span>
        <button class="btn mini ${f.mi_voto === 1 ? "primario" : ""}" data-voto="1">Sí</button><button class="btn mini ${f.mi_voto === 0 ? "primario" : ""}" data-voto="0">No</button>
        ${v ? `<button class="btn mini enlace" data-video="${v.id}">Ver el video${v.duracion ? ` (${ayDur(v.duracion)})` : ""}</button>` : ""}</div></div></details>`;
};

VISTAS.ay_inicio = async () => {
  const d = await ayCargar();
  contadores();
  if (!d.secciones.some(s => s.id === AY.sec)) AY.sec = d.secciones[0].id;
  $("#subtitulo").textContent = "Tutoriales en video y preguntas frecuentes de cada sección.";
  $("#vista").innerHTML = `<div class="ayCab"><label class="ayBusca"><input id="ayQ" type="search" aria-label="Buscar en la ayuda" placeholder="Buscar en la ayuda: por ejemplo «pedir prórroga»" value="${esc(AY.busca)}"></label>
      <button class="btn" id="ayNueva">Enviar una consulta</button></div>
    <div class="ayCuerpo"><aside class="ayLado" id="ayLado"></aside><section id="ayCont"></section></div>`;
  const pintar = () => {
    const q = norm(AY.busca.trim());
    $("#ayLado").innerHTML = `<p>Secciones</p>${d.secciones.map(s => `<button data-s="${s.id}" class="${!q && s.id === AY.sec ? "activo" : ""}">${esc(s.nombre)}<span>${s.videos} · ${s.faqs}</span></button>`).join("")}
      <small>Los números indican videos · preguntas.</small>`;
    let html;
    if (q) {
      const pal = q.split(/\s+/);
      const da = t => pal.every(p => norm(t).includes(p));
      const vs = d.videos.filter(v => da(v.titulo + " " + v.descripcion)), fs = d.faqs.filter(f => da(f.pregunta + " " + f.respuesta + " " + f.tema));
      html = `<div class="tarjeta"><div class="asCab"><h3>Resultados para «${esc(AY.busca.trim())}»</h3><button class="btn mini" id="ayLimpiar">Quitar búsqueda</button></div>
        ${vs.length ? `<div class="ayVideos">${vs.map((v, i) => ayVideoHtml(v, i, true)).join("")}</div>` : ""}
        ${fs.map(f => ayFaqHtml(f, true)).join("")}
        ${vs.length + fs.length ? "" : `<div class="vacio">No encontramos nada con esas palabras. Probá con otras, o enviá una consulta.</div>`}</div>`;
    } else {
      const vs = d.videos.filter(v => v.seccion === AY.sec), todas = d.faqs.filter(f => f.seccion === AY.sec);
      const temas = [...new Set(todas.map(f => f.tema).filter(Boolean))];
      if (!temas.includes(AY.tema)) AY.tema = "";
      const fs = todas.filter(f => !AY.tema || f.tema === AY.tema);
      html = `<div class="tarjeta"><div class="asCab"><h3>Tutoriales en video · ${esc(ayNombre(AY.sec))}</h3></div>
          ${vs.length ? `<div class="ayVideos">${vs.map((v, i) => ayVideoHtml(v, i)).join("")}</div>`
            : `<div class="vacio">Todavía no hay videos de esta sección.${d.admin ? " Se suben desde «Administrar ayuda»." : ""}</div>`}</div>
        <div class="tarjeta"><div class="asCab"><h3>Preguntas frecuentes · ${esc(ayNombre(AY.sec))}</h3></div>
          ${temas.length > 1 ? `<div class="ayChips"><button class="${AY.tema ? "" : "activo"}" data-tema="">Todas</button>${temas.map(t => `<button class="${AY.tema === t ? "activo" : ""}" data-tema="${esc(t)}">${esc(t)}</button>`).join("")}</div>` : ""}
          ${fs.map(f => ayFaqHtml(f)).join("") || `<div class="vacio">Todavía no hay preguntas de esta sección.</div>`}</div>`;
    }
    $("#ayCont").innerHTML = html + `<div class="ayPie"><span><b>¿No encontraste lo que buscabas?</b> Escribinos y te respondemos.</span><button class="btn primario" data-consultar>Enviar una consulta</button></div>`;
    $$("#ayLado [data-s]").forEach(b => b.onclick = () => { AY.sec = b.dataset.s; AY.tema = ""; AY.busca = ""; AY.abierta = null; $("#ayQ").value = ""; pintar(); });
    $$("#ayCont [data-tema]").forEach(b => b.onclick = () => { AY.tema = b.dataset.tema; pintar(); });
    $$("#ayCont [data-video]").forEach(b => b.onclick = () => ayVerVideo(+b.dataset.video));
    $$("#ayCont [data-consultar]").forEach(b => b.onclick = () => ayConsultar(AY.sec));
    if ($("#ayLimpiar")) $("#ayLimpiar").onclick = () => { AY.busca = ""; $("#ayQ").value = ""; pintar(); };
    $$("#ayCont details.ayFaq").forEach(det => {
      const f = d.faqs.find(x => x.id === +det.dataset.faq);
      det.addEventListener("toggle", () => { if (det.open) AY.abierta = f.id; else if (AY.abierta === f.id) AY.abierta = null; });
      $$("[data-voto]", det).forEach(b => b.onclick = async () => {
        try {
          await api("/api/ayuda/voto", { json: { faq_id: f.id, util: b.dataset.voto === "1" } });
          f.mi_voto = +b.dataset.voto;
          $$("[data-voto]", det).forEach(x => x.classList.toggle("primario", x === b));
          $("[data-voto-txt]", det).textContent = f.mi_voto ? "Gracias. Marcaste que te sirvió." : "Gracias. Si te quedó la duda, enviá una consulta y te respondemos.";
        } catch (e) { fallo(e); }
      });
    });
  };
  pintar();
  let espera;
  $("#ayQ").oninput = e => { clearTimeout(espera); espera = setTimeout(() => { AY.busca = e.target.value; pintar(); }, 180); };
  $("#ayNueva").onclick = () => ayConsultar(AY.sec);
};

/* ───────────── Mis consultas ───────────── */

VISTAS.ay_consultas = async () => {
  const d = await ayCargar();
  contadores();
  $("#subtitulo").textContent = "Las consultas que enviaste y sus respuestas.";
  $("#vista").innerHTML = `<div class="asCab"><button class="btn primario" id="ayNueva">Enviar una consulta</button></div>
    ${d.consultas.length ? d.consultas.map(c => `<div class="tarjeta ayCon"><div class="asCab"><span class="et ${c.estado === "Pendiente" ? "info" : "ok"}">${c.estado === "Pendiente" ? "Esperando respuesta" : "Respondida"}</span>
        <span class="suave">${esc(ayNombre(c.seccion))} · enviada el ${asFecha(c.creada)}</span></div>
      <p class="ayPreg">${esc(c.texto)}</p>
      ${c.respuesta ? `<div class="ayRta"><small>Respuesta del ${asFecha(c.respondida)}</small>${ayTexto(c.respuesta)}</div>` : ""}</div>`).join("")
      : `<div class="tabla"><div class="vacio">Todavía no enviaste consultas.</div></div>`}`;
  $("#ayNueva").onclick = () => ayConsultar(AY.sec || d.secciones[0].id);
};

/* ───────────── Administrar ayuda ───────────── */

const ayOpc = (secs, sel) => secs.map(s => `<option value="${s.id}" ${s.id === sel ? "selected" : ""}>${esc(s.nombre)}</option>`).join("");

function ayFaqForm(a, f) {
  f = f || { seccion: AY.fsec || a.secciones[0].id, tema: "", pregunta: "", respuesta: "", video_id: null, orden: 0, activo: 1 };
  const temas = [...new Set(a.faqs.map(x => x.tema).filter(Boolean))];
  modal(`<h3>${f.id ? "Modificar pregunta" : "Nueva pregunta frecuente"}</h3>
    <form id="fAyFaq" novalidate><div class="rejilla">
      <label>Sección<select name="seccion">${ayOpc(a.secciones, f.seccion)}</select></label>
      <label>Tema (agrupa las preguntas)<input name="tema" maxlength="60" list="ayTemas" value="${esc(f.tema)}"><datalist id="ayTemas">${temas.map(t => `<option value="${esc(t)}">`).join("")}</datalist></label>
      <label class="ancha">Pregunta, como la haría la persona<input name="pregunta" maxlength="200" value="${esc(f.pregunta)}"></label>
      <label class="ancha">Respuesta<textarea name="respuesta" rows="9" maxlength="4000">${esc(f.respuesta)}</textarea>
        <small class="suave">Un renglón por idea. «1. » al comienzo arma pasos numerados, «- » una lista y **así** va la negrita.</small></label>
      <label>Video relacionado<select name="video_id"><option value="">Ninguno</option>${a.videos.map(v => `<option value="${v.id}" ${v.id === f.video_id ? "selected" : ""}>${esc(v.titulo)}</option>`).join("")}</select></label>
      ${f.id ? `<label>Orden dentro de la sección<input name="orden" type="number" min="0" value="${f.orden}"></label>
      <label class="ancha taTildes"><span><input type="checkbox" name="activo" ${f.activo ? "checked" : ""}> Visible para los usuarios</span></label>` : ""}
    </div>${AS_PIE("Guardar")}</form>`);
  asEnvio($("#fAyFaq"), async d => {
    d.video_id = +d.video_id || null;
    if (f.id) { d.activo = $("#fAyFaq [name=activo]").checked; d.orden = +d.orden || 0; }
    await api("/api/ayuda/admin/faq" + (f.id ? "/" + f.id : ""), { json: d, method: f.id ? "PUT" : "POST" });
    cerrarModal(); toast("Pregunta guardada."); asRecargar();
  });
}

function ayResponder(a, c) {
  modal(`<h3>Consulta de ${esc(c.nombre)}</h3><p class="suave">${esc((a.secciones.find(s => s.id === c.seccion) || {}).nombre || c.seccion)} · ${asFecha(c.creada)}</p>
    <p class="ayPreg">${esc(c.texto)}</p>
    ${c.estado !== "Pendiente" ? `<div class="ayRta"><small>Respondida el ${asFecha(c.respondida)} por ${esc(c.respondio)}</small>${ayTexto(c.respuesta)}</div><div class="pie"><button class="btn" data-cerrar>Cerrar</button></div>`
      : `<form id="fAyRta" novalidate><div class="rejilla">
      <label class="ancha">Respuesta<textarea name="respuesta" rows="7" maxlength="4000"></textarea></label>
      <label class="ancha taTildes"><span><input type="checkbox" name="publicar" id="ayPub"> Publicarla también como pregunta frecuente de la sección</span></label>
      <label class="ancha oculto" id="ayPubP">Pregunta a publicar (sin datos de personas)<input name="pregunta" maxlength="200" value="${esc(c.texto.slice(0, 200))}"></label>
      <label class="oculto" id="ayPubT">Tema<input name="tema" maxlength="60"></label>
    </div>${AS_PIE("Responder")}</form>`}`);
  if (c.estado !== "Pendiente") return;
  $("#ayPub").onchange = e => { $("#ayPubP").classList.toggle("oculto", !e.target.checked); $("#ayPubT").classList.toggle("oculto", !e.target.checked); };
  asEnvio($("#fAyRta"), async d => {
    d.publicar = $("#ayPub").checked;
    const r = await api(`/api/ayuda/admin/consulta/${c.id}/responder`, { json: d });
    cerrarModal(); toast(r.faq_id ? "Respondida y publicada como pregunta frecuente." : "Consulta respondida."); asRecargar();
  });
}

/* La duración se toma del propio archivo una vez subido: el navegador la lee y queda guardada */
function ayMedir(id, datos) {
  const v = document.createElement("video");
  v.preload = "metadata";
  v.onloadedmetadata = () => { const s = Math.round(v.duration || 0); if (s) api("/api/ayuda/admin/video/" + id, { json: { ...datos, duracion: s }, method: "PUT" }).then(() => { if (S.sec === "ay_admin") asRecargar(); }).catch(() => {}); };
  v.src = "/api/ayuda/video/" + id;
}

function ayVideoForm(a, v) {
  modal(`<h3>${v ? "Modificar video" : "Subir video"}</h3>
    ${v ? "" : `<p class="suave">Formato MP4, hasta ${a.max_mb} MB. Para que pese poco, grabá la pantalla en 1280×720; un tutorial de 3 a 5 minutos queda entre 15 y 40 MB.</p>`}
    <form id="fAyVid" novalidate><div class="rejilla">
      <label>Sección<select name="seccion">${ayOpc(a.secciones, v ? v.seccion : AY.fsec || a.secciones[0].id)}</select></label>
      ${v ? `<label>Orden dentro de la sección<input name="orden" type="number" min="0" value="${v.orden}"></label>` : ""}
      <label class="ancha">Título<input name="titulo" maxlength="120" value="${esc(v ? v.titulo : "")}" placeholder="Por ejemplo: Cómo gestiono mis tareas"></label>
      <label class="ancha">A quién le sirve o qué muestra (opcional)<input name="descripcion" maxlength="200" value="${esc(v ? v.descripcion : "")}"></label>
      ${v ? "" : `<label class="ancha">Archivo del video<input type="file" name="archivo" accept="video/mp4,.mp4"></label>
      <progress class="ayProg oculto" id="ayProg" max="100" value="0"></progress>`}
    </div>${AS_PIE(v ? "Guardar" : "Subir video")}</form>`);
  asEnvio($("#fAyVid"), async d => {
    if (v) { await api("/api/ayuda/admin/video/" + v.id, { json: { ...d, orden: +d.orden || 0 }, method: "PUT" }); cerrarModal(); toast("Video guardado."); asRecargar(); return; }
    const arch = $("#fAyVid [name=archivo]").files[0];
    if (!arch) throw new Error("Elegí el archivo del video.");
    if (arch.size > a.max_mb * 1048576) throw new Error(`El video pesa ${Math.round(arch.size / 1048576)} MB y el máximo es ${a.max_mb} MB. Grabalo en 1280×720 o dividilo en dos.`);
    const r = await new Promise((res, rej) => {
      const x = new XMLHttpRequest(), prog = $("#ayProg");
      prog.classList.remove("oculto");
      x.open("POST", "/api/ayuda/admin/video");
      x.setRequestHeader("X-Requested-With", "app");
      x.upload.onprogress = e => { if (e.lengthComputable) prog.value = Math.round(e.loaded * 100 / e.total); };
      x.onerror = () => rej(new Error("Se cortó la conexión mientras subía. Volvé a intentar."));
      x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch (e) { /* sin cuerpo */ }
        x.status < 300 ? res(j) : rej(new Error(typeof j.detail === "string" ? j.detail : x.status === 413 ? "El servidor rechazó el archivo por su tamaño." : "Error " + x.status)); };
      x.send(new FormData($("#fAyVid")));
    }).catch(e => { $("#ayProg").classList.add("oculto"); throw e; });
    cerrarModal(); toast(`Video subido (${String(r.mb).replace(".", ",")} MB).`);
    ayMedir(r.id, { seccion: r.seccion, titulo: r.titulo, descripcion: d.descripcion || "" });
    asRecargar();
  });
}

VISTAS.ay_admin = async () => {
  const a = await api("/api/ayuda/admin");
  ayCargar().then(contadores).catch(() => {});
  const nom = id => (a.secciones.find(s => s.id === id) || {}).nombre || id;
  const pend = a.consultas.filter(c => c.estado === "Pendiente").length;
  $("#subtitulo").textContent = "Consultas de los usuarios, preguntas frecuentes y videos.";
  const filtro = `<label class="ayFiltro">Sección <select id="ayFsec"><option value="">Todas</option>${ayOpc(a.secciones, AY.fsec)}</select></label>`;
  const en = x => !AY.fsec || x.seccion === AY.fsec;
  let cuerpo;
  if (AY.solapa === "faqs") {
    cuerpo = `<div class="asCab">${filtro}<span class="sep"></span><button class="btn primario" id="ayAlta">Nueva pregunta</button></div>` + tabla([
      { k: "seccion", t: "Sección", f: f => esc(nom(f.seccion)) }, { k: "tema", t: "Tema" }, { k: "pregunta", t: "Pregunta" },
      { k: "si", t: "Sirvió", num: true }, { k: "no", t: "No sirvió", num: true },
      { k: "activo", t: "Estado", f: f => f.activo ? `<span class="et ok">Visible</span>` : `<span class="et">Oculta</span>` },
      { k: "x", t: "", f: f => `<button class="btn mini" data-editar="${f.id}">Modificar</button> <button class="btn mini" data-borrar="${f.id}">Eliminar</button>` }],
      a.faqs.filter(en), { vacio: "No hay preguntas cargadas en esta sección." });
  } else if (AY.solapa === "videos") {
    cuerpo = `<div class="asCab">${filtro}<span class="suave">${String(a.usado_mb).replace(".", ",")} MB ocupados por ${a.videos.length} video${a.videos.length === 1 ? "" : "s"}</span><span class="sep"></span><button class="btn primario" id="ayAlta">Subir video</button></div>
      <div class="aviso info">Los videos no entran en la copia de seguridad diaria: conservá los originales fuera del servidor.</div>` + tabla([
      { k: "seccion", t: "Sección", f: v => esc(nom(v.seccion)) }, { k: "titulo", t: "Título" }, { k: "descripcion", t: "Descripción" },
      { k: "duracion", t: "Duración", num: true, f: v => ayDur(v.duracion) || "—" }, { k: "bytes", t: "Peso", num: true, f: v => (v.bytes / 1048576).toFixed(1).replace(".", ",") + " MB" },
      { k: "creado", t: "Subido", f: v => asFecha(v.creado.slice(0, 10)) },
      { k: "x", t: "", f: v => `<button class="btn mini" data-ver="${v.id}">Ver</button> <button class="btn mini" data-editar="${v.id}">Modificar</button> <button class="btn mini" data-borrar="${v.id}">Eliminar</button>` }],
      a.videos.filter(en), { vacio: "Todavía no hay videos. Subí el primero con «Subir video»." });
  } else {
    cuerpo = tabla([
      { k: "creada", t: "Enviada", f: c => asFecha(c.creada) }, { k: "nombre", t: "Usuario" }, { k: "seccion", t: "Sección", f: c => esc(nom(c.seccion)) },
      { k: "texto", t: "Consulta", f: c => esc(c.texto.length > 90 ? c.texto.slice(0, 90) + "…" : c.texto) },
      { k: "estado", t: "Estado", f: c => `<span class="et ${c.estado === "Pendiente" ? "info" : "ok"}">${esc(c.estado)}</span>` },
      { k: "x", t: "", f: c => `<button class="btn mini ${c.estado === "Pendiente" ? "primario" : ""}" data-responder="${c.id}">${c.estado === "Pendiente" ? "Responder" : "Ver"}</button>` }],
      a.consultas, { vacio: "No hay consultas de los usuarios." });
  }
  $("#vista").innerHTML = `<div class="ayChips ayTabs">${[["consultas", `Consultas${pend ? ` (${pend} por responder)` : ""}`], ["faqs", `Preguntas frecuentes (${a.faqs.length})`], ["videos", `Videos (${a.videos.length})`]]
    .map(([id, t]) => `<button data-solapa="${id}" class="${AY.solapa === id ? "activo" : ""}">${t}</button>`).join("")}</div>${cuerpo}`;
  $$("[data-solapa]").forEach(b => b.onclick = () => { AY.solapa = b.dataset.solapa; asRecargar(); });
  if ($("#ayFsec")) $("#ayFsec").onchange = e => { AY.fsec = e.target.value; asRecargar(); };
  $$("[data-responder]").forEach(b => b.onclick = () => ayResponder(a, a.consultas.find(c => c.id === +b.dataset.responder)));
  if (AY.solapa === "faqs") {
    $("#ayAlta").onclick = () => ayFaqForm(a);
    $$("[data-editar]").forEach(b => b.onclick = () => ayFaqForm(a, a.faqs.find(f => f.id === +b.dataset.editar)));
    $$("[data-borrar]").forEach(b => b.onclick = async () => {
      if (!await confirmar("¿Eliminar esta pregunta frecuente? Si solo querés que no se vea, modificala y destildá «Visible».", "Eliminar", "peligro")) return;
      try { await api("/api/ayuda/admin/faq/" + b.dataset.borrar, { method: "DELETE" }); toast("Pregunta eliminada."); asRecargar(); } catch (e) { fallo(e); }
    });
  } else if (AY.solapa === "videos") {
    $("#ayAlta").onclick = () => ayVideoForm(a);
    $$("[data-ver]").forEach(b => b.onclick = async () => { if (!AY.d) await ayCargar(); AY.d.videos = a.videos; ayVerVideo(+b.dataset.ver); });
    $$("[data-editar]").forEach(b => b.onclick = () => ayVideoForm(a, a.videos.find(v => v.id === +b.dataset.editar)));
    $$("[data-borrar]").forEach(b => b.onclick = async () => {
      if (!await confirmar("¿Eliminar este video? Se borra del servidor y no se puede recuperar desde la aplicación.", "Eliminar", "peligro")) return;
      try { await api("/api/ayuda/admin/video/" + b.dataset.borrar, { method: "DELETE" }); toast("Video eliminado."); asRecargar(); } catch (e) { fallo(e); }
    });
  }
};
