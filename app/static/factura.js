"use strict";
/* Página pública a la que llega el profesional con el botón «Responder y adjuntar factura» del mail de solicitud. */
(async () => {
  const caja = document.getElementById("caja");
  const token = location.pathname.split("/").pop();
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pesos = n => "$ " + Number(n || 0).toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const mensaje = (titulo, texto) => { caja.innerHTML = `<h1>${esc(titulo)}</h1><p>${esc(texto)}</p>`; };
  let info;
  try {
    const r = await fetch("/api/factura/" + encodeURIComponent(token), { headers: { "X-Requested-With": "app" } });
    if (!r.ok) return mensaje("Enlace no válido", "Este enlace no corresponde a ninguna solicitud vigente. Si te volvieron a pedir la factura, usá el enlace del último mail.");
    info = await r.json();
  } catch (e) { return mensaje("No se pudo cargar", "Probá de nuevo en unos minutos."); }
  const NC = !!info.nc, que = NC ? "nota de crédito" : "factura", Que = NC ? "Nota de crédito" : "Factura";
  if (info.cerrada) return mensaje(Que + " ya presentada", `El Colegio ya presentó esta ${que} a la obra social: no hace falta enviar nada más.`);
  if (info.vencido) return mensaje("Enlace vencido", "El plazo de este enlace terminó. Comunicate con Facturación del Colegio.");
  caja.innerHTML = `<h1>Enviar ${que}</h1>
    <p class="persona">${esc(info.profesional)} · ${esc(info.os)} · Factura CMSC ${esc(info.factura)}</p>
    <p>Comprobante solicitado: <b>${esc(info.tipo)}</b> por <b>${pesos(info.total)}</b>, período ${esc(info.periodo)}.</p>
    ${info.desglose ? `<table class="importes"><tbody><tr><td>Neto gravado</td><td>${pesos(info.desglose.gravado)}</td></tr><tr><td>IVA</td><td>${pesos(info.desglose.iva)}</td></tr><tr><td>Exento</td><td>${pesos(info.desglose.exento)}</td></tr><tr class="tot"><td>Total</td><td>${pesos(info.total)}</td></tr></tbody></table>` : ""}
    ${info.recibidos ? `<p class="suave">Ya recibimos ${info.recibidos} ${info.recibidos === 1 ? "archivo" : "archivos"}. Podés enviar otro si hace falta corregirlo.</p>` : ""}
    <form id="f"><p><label for="a">${Que} emitida en ARCA (obligatoria · PDF, PNG o JPG · hasta 5 MB)</label><input id="a" type="file" name="archivo" accept=".pdf,.png,.jpg,.jpeg" required></p>
      <p id="err" class="error" role="alert"></p><button class="btn">Enviar ${que}</button></form>`;
  document.getElementById("f").onsubmit = async e => {
    e.preventDefault();
    const b = e.target.querySelector("button"), err = document.getElementById("err"), a = e.target.archivo.files[0];
    if (!a) { err.textContent = `Adjuntá la ${que}: es obligatoria.`; return; }
    if (!/\.(pdf|png|jpe?g)$/i.test(a.name)) { err.textContent = `La ${que} debe ser un archivo PDF, PNG o JPG.`; return; }
    if (a.size > 5 * 1024 * 1024) { err.textContent = "El archivo supera los 5 MB."; return; }
    const fd = new FormData(); fd.append("archivo", a);
    b.disabled = true;
    try {
      const r = await fetch("/api/factura/" + encodeURIComponent(token), { method: "POST", headers: { "X-Requested-With": "app" }, body: fd });
      if (r.ok) return mensaje(Que + " recibida", "Gracias. El Colegio ya la tiene y la va a presentar a la obra social.");
      let m = "No se pudo enviar."; try { m = (await r.json()).detail || m; } catch (x) { /* sin cuerpo */ }
      err.textContent = m;
    } catch (x) { err.textContent = "No se pudo enviar. Probá de nuevo."; }
    b.disabled = false;
  };
})();
