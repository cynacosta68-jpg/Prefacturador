"use strict";
/* Página pública que abre la obra social con el botón «Ver y descargar comprobantes» del mail de presentación. */
(async () => {
  const caja = document.getElementById("caja");
  const token = location.pathname.split("/").pop();
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pesos = n => "$ " + Number(n || 0).toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const tam = b => b >= 1048576 ? (b / 1048576).toFixed(1).replace(".", ",") + " MB" : Math.max(1, Math.round(b / 1024)) + " KB";
  const fecha = s => s ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)}` : "";
  let d;
  try {
    const r = await fetch("/api/presentacion/" + encodeURIComponent(token), { headers: { "X-Requested-With": "app" } });
    if (!r.ok) { caja.innerHTML = "<h1>Enlace no disponible</h1><p>Este enlace no es válido o ya venció. Pedí uno nuevo a Facturación del Colegio Médico del Sur del Chubut.</p>"; return; }
    d = await r.json();
  } catch (e) { caja.innerHTML = "<h1>No se pudo cargar</h1><p>Probá de nuevo en unos minutos.</p>"; return; }
  const base = "/api/presentacion/" + encodeURIComponent(token) + "/archivo/";
  caja.innerHTML = `<h1>Presentación ${esc(d.codigo)}</h1>
    <p class="persona">Colegio Médico del Sur del Chubut · ${esc(d.os)}</p>
    <p>${d.cantidad} ${d.cantidad === 1 ? "comprobante" : "comprobantes"} por <b>${pesos(d.total)}</b>${d.periodo ? " · Período " + esc(d.periodo) : ""} · Factura(s) ${esc(d.facturas.join(", "))}.</p>
    <div class="tabla presTabla"><table><thead><tr><th>Profesional</th><th>Matrícula</th><th>Factura CMSC</th><th>Comprobante</th><th class="num">Importe</th><th>Descargar</th></tr></thead><tbody>
      ${d.filas.map(f => `<tr><td>${esc(f.profesional)}</td><td>${esc(f.matricula)}</td><td>${esc(f.factura)}</td><td>${esc(f.comprobante || "—")}</td><td class="num">${pesos(f.total)}</td>
        <td>${f.archivos.map(a => `<a class="btn mini" href="${base}${a.id}" download>Descargar ${/\.pdf$/i.test(a.nombre) ? "PDF" : "imagen"} · ${tam(a.bytes)}</a>`).join(" ") || "—"}</td></tr>`).join("")}</tbody></table></div>
    <p class="suave">Enlace disponible hasta el ${fecha(d.vence)}. Ante cualquier consulta, respondé el mail de la presentación.</p>`;
})();
