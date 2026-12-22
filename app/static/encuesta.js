"use strict";
/* Encuesta de satisfacción: página pública a la que se llega con el enlace de un solo uso del mail de cierre. */
(async () => {
  const caja = document.getElementById("caja");
  const token = location.pathname.split("/").pop();
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const mensaje = (titulo, texto) => { caja.innerHTML = `<h1>${esc(titulo)}</h1><p>${esc(texto)}</p>`; };
  let info;
  try {
    const r = await fetch("/api/encuesta/" + encodeURIComponent(token), { headers: { "X-Requested-With": "app" } });
    if (!r.ok) return mensaje("Enlace no válido", "Este enlace no corresponde a ninguna encuesta. Revisá que esté completo.");
    info = await r.json();
  } catch (e) { return mensaje("No se pudo cargar", "Probá de nuevo en unos minutos."); }
  if (info.respondida) return mensaje("¡Gracias!", "Esta encuesta ya fue respondida.");
  if (info.vencida) return mensaje("Enlace vencido", "El plazo para responder esta encuesta terminó.");
  const tipo = info.tipo.toLowerCase();
  caja.innerHTML = `<h1>Colegio Médico del Sur del Chubut · Atención al socio</h1>
    <form id="f"><fieldset><legend>¿Cuál es su satisfacción con la gestión de su ${esc(tipo)} ${esc(info.numero)}?</legend>
      ${[1, 2, 3, 4, 5].map(n => `<label class="nota"><input type="radio" name="nota" value="${n}" required><span>${n}</span></label>`).join("")}</fieldset>
      <div class="escala"><span>1 · Muy malo</span><span>5 · Excelente</span></div>
      <p><label for="c">Comentario (opcional)</label><textarea id="c" name="comentario" rows="3" maxlength="500"></textarea></p>
      <p id="err" class="error" role="alert"></p>
      <button class="btn">Enviar</button></form>`;
  document.getElementById("f").onsubmit = async e => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(e.target));
    const b = e.target.querySelector("button");
    b.disabled = true;
    try {
      const r = await fetch("/api/encuesta/" + encodeURIComponent(token), { method: "POST", headers: { "X-Requested-With": "app", "Content-Type": "application/json" }, body: JSON.stringify(d) });
      if (r.ok) return mensaje("¡Gracias por su respuesta!", "Su opinión nos ayuda a mejorar la atención.");
      let m = "No se pudo enviar."; try { m = (await r.json()).detail || m; } catch (x) { /* sin cuerpo */ }
      document.getElementById("err").textContent = m;
    } catch (x) { document.getElementById("err").textContent = "No se pudo enviar. Probá de nuevo."; }
    b.disabled = false;
  };
})();
