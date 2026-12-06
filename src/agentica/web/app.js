// Panel de Agéntica: configuración, lanzamiento, monitorización en vivo,
// gobernanza, eventos y costes. JavaScript plano, sin dependencias.
"use strict";

const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const hora = (ts) => (ts ? new Date(ts * 1000).toLocaleTimeString("es-ES") : "—");
const fecha = (ts) => (ts ? new Date(ts * 1000).toLocaleString("es-ES") : "—");
const usd = (v) => `${Number(v || 0).toLocaleString("es-ES", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} $`;
const dur = (a, b) => (a ? `${(((b || Date.now() / 1000) - a)).toFixed(1)} s` : "—");
const estado = (e) => `<span class="estado e-${esc(e)}">${esc(e)}</span>`;

const almacen = {
  leer(k) { try { return localStorage.getItem(k); } catch { return null; } },
  guardar(k, v) { try { localStorage.setItem(k, v); } catch { /* sin almacenamiento */ } },
};

let token = almacen.leer("agentica.token") || "";
let topologia = null;
let fuente = null;

async function api(ruta, opciones = {}) {
  const cab = { "Content-Type": "application/json" };
  if (token) cab.Authorization = `Bearer ${token}`;
  const r = await fetch(ruta, { ...opciones, headers: { ...cab, ...(opciones.headers || {}) } });
  const tipo = r.headers.get("content-type") || "";
  const cuerpo = tipo.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(typeof cuerpo === "string" ? cuerpo : cuerpo.detail || JSON.stringify(cuerpo));
  return cuerpo;
}

function tabla(filas, columnas, { clic } = {}) {
  if (!filas.length) return `<p class="sutil">Sin datos.</p>`;
  const cab = columnas.map((c) => `<th class="${c.num ? "num" : ""}">${esc(c.t)}</th>`).join("");
  const cuerpo = filas.map((f, i) => `<tr class="${clic ? "clic" : ""}" data-i="${i}">${columnas
    .map((c) => `<td class="${c.num ? "num" : ""}">${c.f ? c.f(f) : esc(f[c.k])}</td>`).join("")}</tr>`).join("");
  return `<div class="tabla"><table><thead><tr>${cab}</tr></thead><tbody>${cuerpo}</tbody></table></div>`;
}

function enlazarFilas(contenedor, filas, fn) {
  contenedor.querySelectorAll("tr.clic").forEach((tr) => tr.addEventListener("click", () => fn(filas[tr.dataset.i])));
}

// -- tooltip compartido --------------------------------------------------------
const tip = $("#tip");
function mostrarTip(e, html) { tip.innerHTML = html; tip.hidden = false; moverTip(e); }
function moverTip(e) { tip.style.left = `${Math.min(e.clientX + 14, innerWidth - 340)}px`; tip.style.top = `${e.clientY + 14}px`; }
function ocultarTip() { tip.hidden = true; }

// -- navegación ----------------------------------------------------------------
const cargadores = {};
function ir(vista) {
  document.querySelectorAll("#pestanas button").forEach((b) => b.classList.toggle("activa", b.dataset.vista === vista));
  document.querySelectorAll(".vista").forEach((v) => v.classList.toggle("activa", v.id === `v-${vista}`));
  almacen.guardar("agentica.vista", vista);
  cargadores[vista]?.().catch(error);
}
$("#pestanas").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) ir(b.dataset.vista); });

function error(e) {
  const banda = document.createElement("div");
  banda.className = "aviso-banda mal";
  banda.textContent = `Error: ${e.message || e}`;
  $("#avisos").prepend(banda);
  setTimeout(() => banda.remove(), 8000);
}

// -- tema --------------------------------------------------------------------
const temaGuardado = almacen.leer("agentica.tema");
if (temaGuardado) document.documentElement.dataset.theme = temaGuardado;
$("#tema").addEventListener("click", () => {
  const oscuro = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = oscuro ? "light" : "dark";
  almacen.guardar("agentica.tema", document.documentElement.dataset.theme);
});

// -- token -------------------------------------------------------------------
$("#token").value = token;
$("#token").addEventListener("change", (e) => { token = e.target.value.trim(); almacen.guardar("agentica.token", token); iniciar(); });

// -- PANEL -------------------------------------------------------------------
async function cargarEstado() {
  const s = await api("/api/estado");
  $("#sistema").textContent = s.sistema;
  $("#version").textContent = `config v${s.version_config} · bus ${s.bus}`;
  document.title = `Agéntica · ${s.sistema}`;
  const avisos = [];
  if (s.modo_desarrollo) avisos.push(["mal", "Modo desarrollo: no hay tokens declarados en «seguridad» y cualquiera puede administrar el sistema."]);
  if (s.pausado) avisos.push(["aviso", "El sistema está en pausa: no se admiten ejecuciones nuevas."]);
  if (s.modelos_sin_precio.length) avisos.push(["aviso", `Modelos sin precio (su coste cuenta como 0): ${s.modelos_sin_precio.join(", ")}. Añádelos en «precios».`]);
  $("#avisos").querySelectorAll(".fija").forEach((n) => n.remove());
  for (const [c, t] of avisos) { const d = document.createElement("div"); d.className = `aviso-banda ${c} fija`; d.textContent = t; $("#avisos").append(d); }
  const m = s.metricas;
  const pct = s.presupuesto_dia ? (s.coste_hoy / s.presupuesto_dia) * 100 : 0;
  const nivel = pct >= 100 ? "mal" : pct >= 80 ? "aviso" : "";
  const kpi = (v, etq, extra = "") => `<div class="kpi"><div class="valor">${v}</div><div class="etq">${etq}</div>${extra}</div>`;
  $("#kpis").innerHTML = [
    kpi(s.en_curso, "En curso ahora"),
    kpi(m.ejecuciones.completada || 0, "Ejecuciones completadas"),
    kpi(m.ejecuciones.fallida || 0, "Ejecuciones fallidas"),
    kpi(m.aprobaciones_pendientes, "Aprobaciones pendientes"),
    kpi(m.eventos.muerto || 0, "Eventos en cola de muertos"),
    kpi(usd(s.coste_hoy), `Coste hoy de ${usd(s.presupuesto_dia)}`,
      `<div class="medidor ${nivel}" title="${pct.toFixed(0)} % del presupuesto diario"><div style="width:${Math.min(pct, 100)}%"></div></div>`),
  ].join("");
  const b = $("#badge-aprob");
  b.hidden = !m.aprobaciones_pendientes; b.textContent = m.aprobaciones_pendientes;
  $("#estado-sistema").innerHTML = s.pausado ? `${estado("esperando")} En pausa` : `${estado("completada")} Admitiendo ejecuciones`;
  $("#presupuesto").innerHTML = `${usd(s.coste_hoy)} de ${usd(s.presupuesto_dia)} (${pct.toFixed(1)} %)
    <div class="medidor ${nivel}"><div style="width:${Math.min(pct, 100)}%"></div></div>`;
  return s;
}

async function cargarUltimas() {
  const filas = await api("/api/ejecuciones?limite=12");
  $("#ultimas").innerHTML = tabla(filas, [
    { t: "Inicio", f: (r) => hora(r.inicio) }, { t: "Objetivo", k: "objetivo" }, { t: "Estado", f: (r) => estado(r.estado) },
    { t: "Origen", k: "origen" }, { t: "Coste", num: 1, f: (r) => usd(r.coste) }], { clic: 1 });
  enlazarFilas($("#ultimas"), filas, (r) => { ir("ejecuciones"); verEjecucion(r.id); });
}
cargadores.panel = async () => { await cargarEstado(); await cargarUltimas(); };

const describir = {
  "sistema.ejecucion.iniciada": (m) => `▶ ${m.objetivo} (${m.ejecucion})`,
  "sistema.ejecucion.completada": (m) => `✓ ${m.objetivo} completada · ${usd(m.coste)}`,
  "sistema.ejecucion.fallida": (m) => `✕ ${m.objetivo} fallida: ${m.error}`,
  "sistema.ejecucion.cancelada": (m) => `– ${m.objetivo} cancelada`,
  "sistema.span.abierto": (m) => m.tipo_span === "llm" ? null : `  ${m.tipo_span} ${m.nombre}`,
  "sistema.span.cerrado": (m) => m.tipo_span === "llm" ? `  · modelo ${m.nombre}: ${m.tokens} tok, ${usd(m.coste)}` : null,
  "sistema.evento.publicado": (m) => `→ evento ${m.tema} desde ${m.origen}${m.interno ? " (interno)" : ""}`,
  "sistema.evento.procesado": (m) => `✓ evento ${m.tema} procesado`,
  "sistema.evento.muerto": (m) => `✕ evento ${m.tema} a la cola de muertos: ${m.error}`,
  "sistema.aprobacion.pendiente": (m) => `‖ Aprobación pendiente: ${m.objeto}`,
  "sistema.aprobacion.decidida": (m) => `${m.aprobado ? "✓" : "✕"} Aprobación ${m.aprobado ? "concedida" : "rechazada"} por ${m.usuario}`,
  "sistema.presupuesto.aviso": (m) => `! Presupuesto al límite en ${m.ejecucion}: ${usd(m.coste)}`,
  "sistema.presupuesto.agotado": () => `✕ Presupuesto diario agotado`,
};

let refresco = null;
function conectarVivo() {
  fuente?.close();
  const url = `/api/stream${token ? `?token=${encodeURIComponent(token)}` : ""}`;
  fuente = new EventSource(url);
  fuente.onopen = () => $("#vivo").classList.add("on");
  fuente.onerror = () => $("#vivo").classList.remove("on");
  fuente.onmessage = (e) => {
    const m = JSON.parse(e.data);
    const texto = (describir[m.tipo] || ((x) => x.tipo))(m);
    if (texto) {
      const li = document.createElement("li");
      li.innerHTML = `<time>${hora(m.ts)}</time><span>${esc(texto)}</span>`;
      const feed = $("#actividad");
      feed.prepend(li);
      while (feed.children.length > 200) feed.lastChild.remove();
    }
    if (!m.tipo.startsWith("sistema.span")) {
      clearTimeout(refresco);
      refresco = setTimeout(() => {
        const vista = document.querySelector(".vista.activa").id.slice(2);
        cargarEstado().catch(() => {});
        if (["panel", "gobernanza", "eventos", "ejecuciones"].includes(vista)) cargadores[vista]().catch(() => {});
      }, 400);
    }
  };
}

// -- EJECUCIONES --------------------------------------------------------------
cargadores.ejecuciones = async () => {
  const e = $("#f-estado").value;
  const filas = await api(`/api/ejecuciones?limite=200${e ? `&estado=${e}` : ""}`);
  $("#lista-ej").innerHTML = tabla(filas, [
    { t: "Inicio", f: (r) => fecha(r.inicio) }, { t: "Objetivo", k: "objetivo" }, { t: "Estado", f: (r) => estado(r.estado) },
    { t: "Duración", num: 1, f: (r) => dur(r.inicio, r.fin) }, { t: "Tokens", num: 1, f: (r) => (r.tokens_entrada + r.tokens_salida).toLocaleString("es-ES") },
    { t: "Coste", num: 1, f: (r) => usd(r.coste) }], { clic: 1 });
  enlazarFilas($("#lista-ej"), filas, (r) => verEjecucion(r.id));
};
$("#f-estado").addEventListener("change", () => cargadores.ejecuciones().catch(error));
$("#recargar-ej").addEventListener("click", () => cargadores.ejecuciones().catch(error));

async function verEjecucion(id) {
  const ej = await api(`/api/ejecuciones/${id}`);
  const t0 = ej.inicio, t1 = Math.max(ej.fin || Date.now() / 1000, ...ej.spans.map((s) => s.fin || 0));
  const total = Math.max(t1 - t0, 0.001);
  const hijos = {};
  ej.spans.forEach((s) => (hijos[s.padre] ||= []).push(s));
  const filas = [];
  const pintar = (s, n) => {
    const izq = ((s.inicio - t0) / total) * 100, ancho = (((s.fin || t1) - s.inicio) / total) * 100;
    const det = s.tipo === "llm" ? `${s.modelo || s.nombre} · ${s.tokens_entrada}+${s.tokens_salida} tok · ${usd(s.coste)}` : s.nombre;
    filas.push(`<div class="span" data-id="${esc(s.id)}"><div class="nombre" style="padding-left:${n * 14}px"><span class="tipo">${esc(s.tipo)}</span>${esc(det)}</div>
      <div class="carril"><div class="tramo t-${esc(s.tipo)} ${s.estado === "error" ? "error" : ""}" style="left:${izq}%;width:${ancho}%"></div></div>
      <div class="num sutil">${dur(s.inicio, s.fin)}</div></div>`);
    (hijos[s.id] || []).forEach((h) => pintar(h, n + 1));
  };
  (hijos[null] || []).forEach((s) => pintar(s, 0));
  $("#detalle-ej").innerHTML = `
    <h2>${esc(ej.objetivo)} · ${estado(ej.estado)}</h2>
    <p class="sutil">${esc(ej.id)} · ${fecha(ej.inicio)} · ${dur(ej.inicio, ej.fin)} · ${(ej.tokens_entrada + ej.tokens_salida).toLocaleString("es-ES")} tokens · ${usd(ej.coste)} · origen ${esc(ej.origen)}</p>
    <div class="fila">${["en_curso", "esperando"].includes(ej.estado) ? `<button class="peligro" id="cancelar">Cancelar</button>` : ""}
      <a href="#" id="ver-informe">Informe en Markdown</a></div>
    ${ej.error ? `<h3>Error</h3><pre>${esc(ej.error)}</pre>` : ""}
    <h3>Entrada</h3><pre>${esc(ej.entrada)}</pre>
    <h3>Resultado</h3><pre>${esc(ej.salida || "—")}</pre>
    ${ej.datos ? `<h3>Datos</h3><pre>${esc(JSON.stringify(ej.datos, null, 2))}</pre>` : ""}
    <h3>Traza</h3><div class="traza">${filas.join("")}</div>`;
  $("#detalle-ej").querySelectorAll(".span").forEach((n) => {
    const s = ej.spans.find((x) => x.id === n.dataset.id);
    n.addEventListener("mouseenter", (e) => mostrarTip(e, `<strong>${esc(s.tipo)} · ${esc(s.nombre)}</strong><br>${esc(s.estado)} · ${dur(s.inicio, s.fin)}${s.datos ? `<br>${esc(JSON.stringify(s.datos).slice(0, 280))}` : ""}`));
    n.addEventListener("mousemove", moverTip);
    n.addEventListener("mouseleave", ocultarTip);
  });
  $("#cancelar")?.addEventListener("click", async () => { await api(`/api/ejecuciones/${id}/cancelar`, { method: "POST" }).catch(error); verEjecucion(id); });
  $("#ver-informe").addEventListener("click", async (e) => {
    e.preventDefault();
    const md = await api(`/api/ejecuciones/${id}/informe`);
    descargar(`${id}.md`, md);
  });
}

function descargar(nombre, texto) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([texto], { type: "text/markdown" }));
  a.download = nombre; a.click(); URL.revokeObjectURL(a.href);
}

// -- LANZAR ------------------------------------------------------------------
async function cargarTopologia() {
  topologia = await api("/api/topologia");
  const opts = [
    `<optgroup label="Equipos">${Object.entries(topologia.equipos).map(([n, e]) => `<option value="${esc(n)}">${esc(n)} · ${esc(e.modo)}</option>`).join("")}</optgroup>`,
    `<optgroup label="Agentes">${Object.keys(topologia.agentes).map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("")}</optgroup>`];
  const sel = $("#objetivo"), previo = sel.value;
  sel.innerHTML = opts.join("");
  if (previo) sel.value = previo;
  describirObjetivo();
  $("#temas").innerHTML = topologia.suscripciones.map((s) => `<option value="${esc(s.tema.replace("*", ""))}">`).join("");
}
function describirObjetivo() {
  const n = $("#objetivo").value;
  const e = topologia?.equipos[n], a = topologia?.agentes[n];
  $("#objetivo-desc").textContent = e ? `${e.descripcion || "Equipo"} — modo ${e.modo} con ${e.agentes.join(", ")}` : a ? a.descripcion || a.instrucciones.slice(0, 160) : "";
}
$("#objetivo").addEventListener("change", describirObjetivo);
cargadores.lanzar = cargarTopologia;

$("#form-lanzar").addEventListener("submit", async (e) => {
  e.preventDefault();
  const res = $("#res-lanzar");
  res.innerHTML = `<p class="sutil">Lanzando…</p>`;
  try {
    const r = await api("/api/ejecuciones", { method: "POST", body: JSON.stringify({ objetivo: $("#objetivo").value, entrada: $("#entrada").value, esperar: $("#esperar").checked }) });
    res.innerHTML = r.estado
      ? `<h3>${estado(r.estado)} · ${usd(r.coste)}</h3><pre>${esc(r.salida || r.error)}</pre><a href="#" data-id="${esc(r.id)}">Ver traza</a>`
      : `<p>Lanzada <a href="#" data-id="${esc(r.id)}">${esc(r.id)}</a>. Sigue su avance en Actividad o en Ejecuciones.</p>`;
    res.querySelector("a").addEventListener("click", (ev) => { ev.preventDefault(); ir("ejecuciones"); verEjecucion(ev.target.dataset.id); });
  } catch (err) { res.innerHTML = `<pre class="ko">${esc(err.message)}</pre>`; }
});

$("#form-evento").addEventListener("submit", async (e) => {
  e.preventDefault();
  const res = $("#res-evento");
  try {
    const payload = JSON.parse($("#ev-payload").value || "{}");
    const r = await api("/api/eventos", { method: "POST", body: JSON.stringify({ tema: $("#ev-tema").value, payload, clave: $("#ev-clave").value || null }) });
    res.innerHTML = `<p class="ok">Publicado ${esc(r.id)} en ${esc(r.tema)}.</p>`;
  } catch (err) { res.innerHTML = `<pre class="ko">${esc(err.message)}</pre>`; }
});

// -- EVENTOS -----------------------------------------------------------------
cargadores.eventos = async () => {
  if (!topologia) await cargarTopologia();
  $("#suscripciones").innerHTML = tabla(topologia.suscripciones, [
    { t: "Tema", f: (s) => `<code>${esc(s.tema)}</code>` }, { t: "Ejecuta", k: "equipo" },
    { t: "Filtro", f: (s) => esc(Object.keys(s.filtro).length ? JSON.stringify(s.filtro) : "—") },
    { t: "Publica resultado en", f: (s) => esc(s.publicar_resultado_en || "—") }, { t: "Reintentos", k: "reintentos", num: 1 }]);
  const q = new URLSearchParams();
  if ($("#f-tema").value) q.set("tema", $("#f-tema").value);
  if ($("#f-ev-estado").value) q.set("estado", $("#f-ev-estado").value);
  const filas = await api(`/api/eventos?${q}`);
  $("#lista-ev").innerHTML = tabla(filas, [
    { t: "Creado", f: (r) => fecha(r.creado) }, { t: "Tema", f: (r) => `<code>${esc(r.tema)}</code>` },
    { t: "Origen", k: "origen" }, { t: "Estado", f: (r) => estado(r.estado) }, { t: "Intentos", k: "intentos", num: 1 },
    { t: "Prof.", k: "profundidad", num: 1 },
    { t: "Payload", f: (r) => `<code title="${esc(JSON.stringify(r.payload))}">${esc(JSON.stringify(r.payload).slice(0, 80))}</code>` },
    { t: "", f: (r) => ["muerto", "error", "sin_suscriptor"].includes(r.estado) ? `<button data-reintentar="${esc(r.id)}">Reintentar</button>` : (r.error ? `<span class="sutil" title="${esc(r.error)}">error</span>` : "") }]);
  $("#lista-ev").querySelectorAll("[data-reintentar]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/api/eventos/${b.dataset.reintentar}/reintentar`, { method: "POST" }).catch(error);
    cargadores.eventos();
  }));
};
$("#recargar-ev").addEventListener("click", () => cargadores.eventos().catch(error));
$("#f-ev-estado").addEventListener("change", () => cargadores.eventos().catch(error));
$("#f-tema").addEventListener("change", () => cargadores.eventos().catch(error));

// -- GOBERNANZA --------------------------------------------------------------
cargadores.gobernanza = async () => {
  await cargarEstado();
  const ap = await api("/api/aprobaciones?estado=pendiente");
  $("#aprobaciones").innerHTML = ap.length ? ap.map((a) => `
    <div class="equipo-tarjeta"><strong>${esc(a.tipo === "herramienta" ? `Herramienta ${a.objeto}` : `Arranque de ${a.objeto}`)}</strong>
      <span class="sutil"> · ejecución ${esc(a.ejecucion_id)} · ${fecha(a.creada)}</span>
      <pre>${esc(JSON.stringify(a.detalle, null, 2))}</pre>
      <div class="fila"><input placeholder="Comentario" data-com="${esc(a.id)}">
        <button class="primario" data-ok="${esc(a.id)}">Aprobar</button><button class="peligro" data-ko="${esc(a.id)}">Rechazar</button></div></div>`).join("")
    : `<p class="sutil">No hay nada pendiente.</p>`;
  const decidir = async (id, aprobado) => {
    const comentario = document.querySelector(`[data-com="${id}"]`).value;
    await api(`/api/aprobaciones/${id}`, { method: "POST", body: JSON.stringify({ aprobado, comentario }) }).catch(error);
    cargadores.gobernanza();
  };
  $("#aprobaciones").querySelectorAll("[data-ok]").forEach((b) => b.addEventListener("click", () => decidir(b.dataset.ok, true)));
  $("#aprobaciones").querySelectorAll("[data-ko]").forEach((b) => b.addEventListener("click", () => decidir(b.dataset.ko, false)));
  const au = await api("/api/auditoria?limite=100");
  $("#auditoria").innerHTML = tabla(au, [
    { t: "#", k: "n", num: 1 }, { t: "Fecha", f: (r) => fecha(r.ts) }, { t: "Actor", k: "actor" }, { t: "Acción", k: "accion" },
    { t: "Objeto", k: "objeto" }, { t: "Detalle", f: (r) => esc(r.detalle ? JSON.stringify(r.detalle) : "") },
    { t: "Hash", f: (r) => `<code title="${esc(r.hash)}">${esc(r.hash.slice(0, 10))}…</code>` }]);
};
$("#pausar").addEventListener("click", () => api("/api/sistema/pausar", { method: "POST" }).then(cargarEstado).catch(error));
$("#reanudar").addEventListener("click", () => api("/api/sistema/reanudar", { method: "POST" }).then(cargarEstado).catch(error));
$("#verificar").addEventListener("click", async () => {
  const v = await api("/api/auditoria/verificar").catch(error);
  if (v) $("#integridad").innerHTML = v.integra ? `<span class="ok">✓ Íntegra (${v.registros} registros)</span>` : `<span class="ko">✕ Manipulada a partir del registro ${v.primer_error}</span>`;
});

// -- COSTES ------------------------------------------------------------------
cargadores.costes = async () => {
  const agrupar = $("#c-agrupar").value, dias = $("#c-dias").value;
  const r = await api(`/api/costes?agrupar=${agrupar}&dias=${dias}`);
  let filas = r.filas.map((f) => ({ ...f, clave: f.clave ?? "(sin dato)" }));
  if (agrupar === "dia") filas.sort((a, b) => a.clave.localeCompare(b.clave)); // el tiempo va en orden cronológico
  const max = Math.max(...filas.map((f) => f.coste), 0);
  const nombre = { equipo: "equipo", agente: "agente", modelo: "modelo", dia: "día" }[agrupar];
  $("#c-titulo").textContent = `Coste por ${nombre} · ${dias === "1" ? "hoy" : `últimos ${dias} días`} · total ${usd(filas.reduce((s, f) => s + f.coste, 0))}`;
  $("#grafico-costes").innerHTML = filas.length ? filas.map((f, i) => `
    <div class="barra-fila" data-i="${i}"><span class="etq" title="${esc(f.clave)}">${esc(f.clave)}</span>
      <div class="pista"><div class="relleno" style="width:${max ? (f.coste / max) * 100 : 0}%"></div></div>
      <span class="num">${usd(f.coste)}</span></div>`).join("") : `<p class="sutil">Sin consumo en el periodo.</p>`;
  $("#grafico-costes").querySelectorAll(".barra-fila").forEach((n) => {
    const f = filas[n.dataset.i];
    n.addEventListener("mouseenter", (e) => mostrarTip(e, `<strong>${esc(f.clave)}</strong><br>${usd(f.coste)} · ${f.llamadas} llamadas<br>${Number(f.tokens_entrada).toLocaleString("es-ES")} tokens de entrada · ${Number(f.tokens_salida).toLocaleString("es-ES")} de salida`));
    n.addEventListener("mousemove", moverTip);
    n.addEventListener("mouseleave", ocultarTip);
  });
  $("#tabla-costes").innerHTML = tabla(filas, [{ t: nombre, k: "clave" }, { t: "Llamadas", k: "llamadas", num: 1 },
    { t: "Tokens entrada", num: 1, f: (f) => Number(f.tokens_entrada).toLocaleString("es-ES") },
    { t: "Tokens salida", num: 1, f: (f) => Number(f.tokens_salida).toLocaleString("es-ES") }, { t: "Coste", num: 1, f: (f) => usd(f.coste) }]);
};
$("#c-agrupar").addEventListener("change", () => cargadores.costes().catch(error));
$("#c-dias").addEventListener("change", () => cargadores.costes().catch(error));

// -- CONFIGURACIÓN -----------------------------------------------------------
cargadores.config = async () => {
  const c = await api("/api/config");
  if (!$("#yaml").dataset.editado) $("#yaml").value = c.yaml;
  $("#versiones").innerHTML = tabla(c.historial, [{ t: "Versión", k: "version", num: 1 }, { t: "Fecha", f: (r) => fecha(r.ts) }, { t: "Autor", k: "autor" }]);
  await cargarTopologia();
  const t = topologia;
  $("#topologia").innerHTML = Object.entries(t.equipos).map(([n, e]) => `
    <div class="equipo-tarjeta"><strong>${esc(n)}</strong> <span class="sutil">${esc(e.modo)}</span><br>
      ${e.agentes.map((a) => `<span class="chip"><span class="tipo">${t.equipos[a] ? "equipo" : "agente"}</span>${esc(a)}</span>`).join("")}
      ${Object.entries(e.opciones).filter(([, v]) => typeof v === "string").map(([k, v]) => `<span class="chip rol">${esc(k)}: ${esc(v)}</span>`).join("")}</div>`).join("")
    + `<h3>Agentes</h3>` + Object.entries(t.agentes).map(([n, a]) => `<span class="chip" title="${esc(a.descripcion)}">${esc(n)} ·${esc(a.modelo || "por defecto")}</span>`).join("");
};
$("#yaml").addEventListener("input", (e) => { e.target.dataset.editado = "1"; });
$("#validar").addEventListener("click", async () => {
  const r = await api("/api/config/validar", { method: "POST", body: JSON.stringify({ yaml: $("#yaml").value }) }).catch(error);
  if (r) $("#res-config").innerHTML = r.valida ? `<p class="ok">✓ Válida: ${r.agentes} agentes, ${r.equipos} equipos.</p>` : `<pre class="ko">${esc(r.error)}</pre>`;
});
$("#guardar").addEventListener("click", async () => {
  try {
    const r = await api("/api/config", { method: "PUT", body: JSON.stringify({ yaml: $("#yaml").value }) });
    $("#res-config").innerHTML = `<p class="ok">✓ Aplicada como versión ${r.version}.</p>`;
    delete $("#yaml").dataset.editado;
    topologia = null;
    cargadores.config(); cargarEstado();
  } catch (err) { $("#res-config").innerHTML = `<pre class="ko">${esc(err.message)}</pre>`; }
});
$("#descargar-doc").addEventListener("click", async (e) => { e.preventDefault(); descargar("SISTEMA.md", await api("/api/documentacion")); });

// -- MODOS -------------------------------------------------------------------
cargadores.modos = async () => {
  const modos = await api("/api/modos");
  $("#catalogo").innerHTML = modos.map((m) => `
    <div class="tarjeta"><h2>${esc(m.titulo)} <code class="sutil">${esc(m.nombre)}</code></h2>
      <p class="sutil">${esc(m.patron)}</p><p>${esc(m.descripcion)}</p><p><strong>Cuándo:</strong> ${esc(m.cuando)}</p>
      ${Object.keys(m.opciones).length ? `<table>${Object.entries(m.opciones).map(([k, v]) => `<tr><td><code>${esc(k)}</code>${m.requeridos.includes(k) ? " *" : ""}</td><td>${esc(v)}</td></tr>`).join("")}</table>` : ""}
      <p class="sutil">Mínimo ${m.min_participantes} participante(s).</p></div>`).join("");
};

// -- arranque ------------------------------------------------------------------
async function iniciar() {
  try {
    await cargarEstado();
    conectarVivo();
    ir(almacen.leer("agentica.vista") || "panel");
  } catch (e) {
    error(e.message.includes("401") || e.message.includes("Token") ? "Introduce un token válido (arriba a la derecha)." : e);
  }
}
iniciar();
