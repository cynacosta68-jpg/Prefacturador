"use strict";
/* Respuesta del área derivada: página pública a la que se llega con el botón «Responder aquí» del mail de derivación. */
(async () => {
  const caja = document.getElementById("caja");
  const token = location.pathname.split("/").pop();
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const mensaje = (titulo, texto, otra) => {
    caja.innerHTML = `<h1>${esc(titulo)}</h1><p>${esc(texto)}</p>${otra ? `<p><button class="btn" id="otra">Agregar otra respuesta</button></p>` : ""}`;
    if (otra) document.getElementById("otra").onclick = () => location.reload();
  };
  let info;
  try {
    const r = await fetch("/api/responder/" + encodeURIComponent(token), { headers: { "X-Requested-With": "app" } });
    if (!r.ok) return mensaje("Enlace no válido", "Este enlace no corresponde a ningún ticket, o el ticket fue derivado después a otra persona.");
    info = await r.json();
  } catch (e) { return mensaje("No se pudo cargar", "Probá de nuevo en unos minutos."); }
  const tipo = info.tipo.toLowerCase(), cual = `${tipo === "consulta" ? "la" : "el"} ${tipo} ${info.numero}`;
  if (!info.abierto) return mensaje("Ticket cerrado", `Atención al socio ya cerró ${cual}: no admite más respuestas.`);
  if (info.vencido) return mensaje("Enlace vencido", "El plazo para responder desde este enlace terminó. Comunicate con Atención al socio.");
  caja.innerHTML = `<h1>Responder ${esc(cual)}</h1>
    <p class="persona">Responde: ${esc(info.persona)}. La respuesta queda registrada en el ticket con fecha y hora, y le llega a Atención al socio.</p>
    <form id="f"><p><label for="t">Tu respuesta o la gestión realizada</label><textarea id="t" name="texto" rows="6" maxlength="1000" required></textarea></p>
      <p><label for="a">Archivos adjuntos (opcional · hasta 3 · PDF, PNG, JPG, Excel o Word · 5 MB cada uno)</label><input id="a" type="file" name="archivos" multiple accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx"></p>
      <p id="err" class="error" role="alert"></p>
      <button class="btn">Enviar respuesta</button></form>`;
  document.getElementById("f").onsubmit = async e => {
    e.preventDefault();
    const b = e.target.querySelector("button"), err = document.getElementById("err");
    const texto = e.target.texto.value.trim();
    if (texto.length < 5) { err.textContent = "Escribí la respuesta (al menos 5 caracteres)."; return; }
    const arch = [...e.target.archivos.files];
    if (arch.length > 3) { err.textContent = "Se pueden adjuntar hasta 3 archivos por vez."; return; }
    const mal = arch.find(x => !/\.(pdf|png|jpe?g|xlsx|docx)$/i.test(x.name)), grande = arch.find(x => x.size > 5 * 1024 * 1024);
    if (mal) { err.textContent = `«${mal.name}»: solo se aceptan archivos PDF, PNG, JPG, Excel (.xlsx) o Word (.docx).`; return; }
    if (grande) { err.textContent = `«${grande.name}» supera los 5 MB.`; return; }
    const fd = new FormData();
    fd.append("texto", texto); arch.forEach(x => fd.append("archivos", x));
    b.disabled = true;
    try {
      const r = await fetch("/api/responder/" + encodeURIComponent(token), { method: "POST", headers: { "X-Requested-With": "app" }, body: fd });
      if (r.ok) return mensaje("Respuesta enviada", `Quedó registrada en ${cual}${arch.length ? ", con " + arch.length + (arch.length === 1 ? " archivo adjunto" : " archivos adjuntos") : ""}. Atención al socio ya la puede ver.`, true);
      let m = "No se pudo enviar."; try { m = (await r.json()).detail || m; } catch (x) { /* sin cuerpo */ }
      err.textContent = m;
    } catch (x) { err.textContent = "No se pudo enviar. Probá de nuevo."; }
    b.disabled = false;
  };
})();
