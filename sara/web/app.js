/* SARA — interfaz web (JavaScript sin dependencias). */
"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));

const Estado = {
  token: leerToken(),
  info: null,
  modelos: [],
  tareas: [],            // listado de tareas, la más reciente primero
  conversacion: null,    // conversación abierta (id de su primera tarea)
  expedientes: {},       // id de tarea -> expediente
  abiertos: new Set(),   // tareas con «Cómo se ha decidido» desplegado
  subpestanas: {},       // id de tarea -> subpestaña activa
  sondeo: null,
  enviando: false,
  panel: null,
  cajaCompositor: null,
  sesion: leerSesion(),
  agente: leerAgente(),       // interruptor «Actuar en mi equipo»: {activo, carpeta, modo}
  agenteDisponible: false,
  entornoAgente: null,
};
const EN_MARCHA = new Set(["recibida", "en_curso"]);
const ESPERA_AGENTE = new Set(["esperando_aprobacion", "esperando_respuesta", "pausada"]);

/* ---------------------------------------------------------------- utilidades */
function leerToken() {
  try { return localStorage.getItem("sara_token") || ""; } catch (e) { return ""; }
}
function guardarToken(t) {
  Estado.token = t;
  try { localStorage.setItem("sara_token", t); } catch (e) { /* sin almacenamiento */ }
}
const VAR_PROV = { openrouter: "OPENROUTER_API_KEY", openai: "OPENAI_API_KEY", anthropic: "ANTHROPIC_API_KEY", google: "GEMINI_API_KEY" };
const FALLO_CLAVE = { autenticacion: "clave inválida", cuota: "sin crédito o cuota agotada", invalida: "configuración inválida",
  no_disponible: "modelo no disponible", timeout: "tardó demasiado en responder", error: "no respondió" };
function b64(txt) { return btoa(unescape(encodeURIComponent(txt))); }
function leerSesion() {
  try { return JSON.parse(localStorage.getItem("sara_sesion") || "null"); } catch (e) { return null; }
}
function guardarSesion(ses) {
  Estado.sesion = ses;
  try { localStorage.setItem("sara_sesion", JSON.stringify(ses)); } catch (e) { /* sin almacenamiento */ }
}
function leerAgente() {
  try { return Object.assign({ activo: false, carpeta: "", modo: "preguntar" }, JSON.parse(localStorage.getItem("sara_agente") || "{}")); }
  catch (e) { return { activo: false, carpeta: "", modo: "preguntar" }; }
}
function guardarAgente() {
  try { localStorage.setItem("sara_agente", JSON.stringify(Estado.agente)); } catch (e) { /* sin almacenamiento */ }
}
function nuevoCliente() { return "c_" + Math.random().toString(36).slice(2) + Date.now().toString(36); }
function h(valor) {
  return String(valor ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fecha(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString("es-ES", { dateStyle: "short", timeStyle: "medium" });
}
function usd(x) {
  x = Number(x || 0);
  if (x === 0) return "0 USD";
  return (x < 0.01 ? x.toFixed(6) : x.toFixed(4)) + " USD";
}
function recortar(texto, n) { const t = String(texto ?? ""); return t.length > n ? t.slice(0, n - 1) + "…" : t; }
const NOMBRES_METRICAS = { deteccion: "detección", precision: "precisión", justificacion: "justificación", calibracion: "calibración" };
function pct(x) { return x === null || x === undefined ? "—" : Math.round(Number(x) * 100) + " %"; }
function num(x, d = 2) { return x === null || x === undefined ? "—" : Number(x).toFixed(d); }
function chip(texto, clase = "") { return `<span class="chip ${clase}">${texto}</span>`; }

const NOMBRES_ESTADO = {
  recibida: ["Recibida", "acento"], en_curso: ["En curso", "acento"], completada: ["Completada", "ok"],
  completada_parcial: ["Completada (parcial)", "aviso"], pendiente_revision_humana: ["Pendiente de revisión humana", "aviso"],
  rechazada_por_humano: ["Rechazada en revisión humana", "error"], fallida: ["Fallida", "error"],
  activo: ["Activo", "ok"], en_recuperacion: ["En recuperación", "aviso"], deshabilitado: ["Deshabilitado", ""],
  requiere_revision_humana: ["Requiere revisión humana", "error"], confirmado: ["Confirmado", "error"],
  sospechoso: ["Sospecha", "aviso"], descartado: ["Descartado", ""], pendiente: ["Pendiente", "acento"],
  en_curso_rec: ["En curso", "acento"], superada: ["Superada", "ok"], no_superada: ["No superada", "error"],
  no_superada_reintentable: ["Reintento pendiente", "aviso"], anulada: ["Anulada", ""],
  ok: ["OK", "ok"], vacia: ["Vacía", "error"], error: ["Error", "error"], timeout: ["Tiempo agotado", "error"],
  cuota: ["Cuota agotada", "error"], invalida: ["Inválida", "error"], autenticacion: ["Clave inválida", "error"],
  no_disponible: ["No disponible", "error"],
};
function chipEstado(estado) {
  const [texto, clase] = NOMBRES_ESTADO[estado] || [estado, ""];
  return chip(h(texto), clase);
}

/* Fórmulas: LaTeX sencillo → texto con símbolos, sin librerías externas (la CSP solo permite
   código propio). Las marcas \u0001-\u0007 se convierten en etiquetas después de escapar el HTML. */
const SIMBOLOS = {
  times: "×", cdot: "·", div: "÷", pm: "±", mp: "∓", leq: "≤", le: "≤", geq: "≥", ge: "≥", neq: "≠", ne: "≠",
  approx: "≈", equiv: "≡", sim: "∼", simeq: "≃", propto: "∝", infty: "∞", int: "∫", iint: "∬", oint: "∮",
  sum: "∑", prod: "∏", partial: "∂", nabla: "∇", in: "∈", notin: "∉", ni: "∋", subset: "⊂", subseteq: "⊆",
  supset: "⊃", supseteq: "⊇", cup: "∪", cap: "∩", emptyset: "∅", varnothing: "∅", forall: "∀", exists: "∃",
  neg: "¬", lnot: "¬", land: "∧", wedge: "∧", lor: "∨", vee: "∨", to: "→", rightarrow: "→", Rightarrow: "⇒",
  leftarrow: "←", Leftarrow: "⇐", leftrightarrow: "↔", Leftrightarrow: "⇔", iff: "⇔", implies: "⇒",
  longrightarrow: "⟶", mapsto: "↦", ldots: "…", dots: "…", cdots: "⋯", vdots: "⋮", langle: "⟨", rangle: "⟩",
  lfloor: "⌊", rfloor: "⌋", lceil: "⌈", rceil: "⌉", circ: "∘", degree: "°", prime: "′", star: "⋆", ast: "∗",
  oplus: "⊕", otimes: "⊗", perp: "⊥", parallel: "∥", angle: "∠", mid: "|", setminus: "∖", quad: " ", qquad: "  ",
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", varepsilon: "ε", zeta: "ζ", eta: "η", theta: "θ",
  vartheta: "ϑ", iota: "ι", kappa: "κ", lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", rho: "ρ", sigma: "σ",
  tau: "τ", upsilon: "υ", phi: "φ", varphi: "φ", chi: "χ", psi: "ψ", omega: "ω", Gamma: "Γ", Delta: "Δ",
  Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π", Sigma: "Σ", Phi: "Φ", Psi: "Ψ", Omega: "Ω",
};
const CONJUNTOS = { R: "ℝ", N: "ℕ", Z: "ℤ", Q: "ℚ", C: "ℂ" };
const ACENTOS = { vec: "\u20D7", hat: "\u0302", widehat: "\u0302", bar: "\u0304", overline: "\u0305", dot: "\u0307", ddot: "\u0308", tilde: "\u0303", widetilde: "\u0303" };

function convertirFormula(f) {
  const simple = x => /^[\w.,^\u0002-\u0005\u0370-\u03ff∞′]+$/.test(x);
  const par = x => (simple(x) ? x : `(${x})`);
  let s = f.replace(/\s*\n\s*/g, " ")
    .replace(/\\\\/g, " ; ")
    .replace(/\\\{/g, "\u000e").replace(/\\\}/g, "\u000f").replace(/\\_/g, "\u0010").replace(/\\&/g, "\u0011")
    .replace(/\\%/g, "%").replace(/\\#/g, "#").replace(/\\\$/g, "$").replace(/\\\|/g, "‖")
    .replace(/\\[,:;>]/g, " ").replace(/\\!/g, "").replace(/\\ /g, " ")
    .replace(/\\(?:left|right|[bB]igg?[lr]?)(?![A-Za-z])\s*\.?/g, "")
    .replace(/\\(?:begin|end)\s*\{[^{}]*\}/g, " ").replace(/&/g, " ")
    .replace(/\\mathbb\s*\{?([A-Z])\}?/g, (_, l) => CONJUNTOS[l] || l)
    .replace(/\\([A-Za-z]+)/g, (m, n) => SIMBOLOS[n] ?? m);
  let antes;
  do {
    antes = s;
    s = s
      .replace(/\\(text\w*|math(?:rm|bf|it|sf|tt|cal|scr|frak)|operatorname|boxed|bm|underline)\s*\{([^{}]*)\}/g, "$2")
      .replace(/\\(vec|hat|widehat|bar|overline|dot|ddot|tilde|widetilde)\s*\{([^{}]*)\}/g,
        (_, a, x) => ([...x].length === 1 ? x + ACENTOS[a] : x))
      .replace(/\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, (_, a, b) => `${par(a.trim())}/${par(b.trim())}`)
      .replace(/\\sqrt\s*\[([^\]]*)\]\s*\{([^{}]*)\}/g, (_, n, x) => `\u0002${n}\u0003√${par(x.trim())}`)
      .replace(/\\sqrt\s*\{([^{}]*)\}/g, (_, x) => `√${par(x.trim())}`)
      .replace(/\^\s*\{([^{}]*)\}/g, "\u0002$1\u0003")
      .replace(/_\s*\{([^{}]*)\}/g, "\u0004$1\u0005");
  } while (s !== antes);
  s = s.replace(/\\[dt]?frac\s*(\w)\s*(\w)/g, "$1/$2").replace(/\\sqrt\s*(\w)/g, "√$1")
    .replace(/\\([A-Za-z]+)/g, "$1")
    .replace(/\^\s*([^\s{}\u0002-\u0005])/g, "\u0002$1\u0003")
    .replace(/_\s*([^\s{}\u0002-\u0005])/g, "\u0004$1\u0005")
    .replace(/[{}]/g, "")
    .replace(/\u000e/g, "{").replace(/\u000f/g, "}").replace(/\u0010/g, "_").replace(/\u0011/g, "&")
    .replace(/(^|[\s(=,\u0002\u0004])-/g, "$1−").replace(/(\w|\))\s*-\s*(?=[\w(√])/g, "$1 − ")
    .replace(/\s+/g, " ").trim();
  return s;
}

function formulas(t) {
  return t
    .replace(/\$\$([\s\S]+?)\$\$/g, (_, f) => `\n\u0007${convertirFormula(f)}\u0001\n`)
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, f) => `\n\u0007${convertirFormula(f)}\u0001\n`)
    .replace(/\\\(([\s\S]+?)\\\)/g, (_, f) => `\u0006${convertirFormula(f)}\u0001`)
    .replace(/(^|[^\\$\w])\$(?=\S)([^$\n]*?\S)\$(?![\w$])/g, (_, a, f) => `${a}\u0006${convertirFormula(f)}\u0001`);
}

function etiquetasDeFormula(html) {
  return html.replace(/\u0006/g, '<span class="formula">').replace(/\u0007/g, '<span class="formula bloque">')
    .replace(/\u0001/g, "</span>").replace(/\u0002/g, "<sup>").replace(/\u0003/g, "</sup>")
    .replace(/\u0004/g, "<sub>").replace(/\u0005/g, "</sub>");
}

/* Markdown mínimo y seguro: primero se escapa todo el HTML. */
function md(texto) {
  if (!texto) return "";
  const bloques = [];
  let t = String(texto).replace(/[\u0001-\u0007\u000e-\u0011]/g, "").replace(/```[\w+-]*\n?([\s\S]*?)```/g, (_, codigo) => {
    bloques.push(codigo);
    return `\n\u0000${bloques.length - 1}\u0000\n`;
  });
  t = h(formulas(t));
  let html = "", lista = null, parrafo = [];
  const cerrarP = () => { if (parrafo.length) { html += `<p>${enLinea(parrafo.join("<br>"))}</p>`; parrafo = []; } };
  const cerrarL = () => { if (lista) { html += `</${lista}>`; lista = null; } };
  for (const bruta of t.split("\n")) {
    const l = bruta.trim();
    let m;
    if ((m = l.match(/^\u0000(\d+)\u0000$/))) { cerrarP(); cerrarL(); html += `<pre><code>${h(bloques[+m[1]])}</code></pre>`; continue; }
    if (!l) { cerrarP(); cerrarL(); continue; }
    if ((m = l.match(/^#{1,6}\s+(.*)$/))) { cerrarP(); cerrarL(); html += `<h4>${enLinea(m[1])}</h4>`; continue; }
    if ((m = l.match(/^[-*•]\s+(.*)$/))) {
      cerrarP(); if (lista !== "ul") { cerrarL(); html += "<ul>"; lista = "ul"; }
      html += `<li>${enLinea(m[1])}</li>`; continue;
    }
    if ((m = l.match(/^(\d+)[.)]\s+(.*)$/))) {
      cerrarP(); if (lista !== "ol") { cerrarL(); html += +m[1] > 1 ? `<ol start="${+m[1]}">` : "<ol>"; lista = "ol"; }
      html += `<li>${enLinea(m[2])}</li>`; continue;
    }
    if ((m = l.match(/^&gt;\s?(.*)$/))) { cerrarP(); cerrarL(); html += `<blockquote>${enLinea(m[1])}</blockquote>`; continue; }
    cerrarL(); parrafo.push(l);
  }
  cerrarP(); cerrarL();
  return etiquetasDeFormula(html);
}
function enLinea(s) {
  return s
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\w)/g, "$1<em>$2</em>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
}

/* ---------------------------------------------------------------------- API */
async function api(ruta, { metodo = "GET", cuerpo } = {}) {
  const opciones = { method: metodo, headers: {} };
  if (Estado.token) opciones.headers["Authorization"] = "Bearer " + Estado.token;
  if (Estado.sesion && Estado.sesion.cliente) {
    opciones.headers["X-SARA-Cliente"] = Estado.sesion.cliente;
    opciones.headers["X-SARA-Config"] = b64(JSON.stringify({ claves: Estado.sesion.claves || {}, modelos: Estado.sesion.modelos || [] }));
  }
  if (cuerpo !== undefined) {
    opciones.headers["Content-Type"] = "application/json";
    opciones.body = JSON.stringify(cuerpo);
  }
  const r = await fetch(ruta, opciones);
  let datos = null;
  try { datos = await r.json(); } catch (e) { /* sin cuerpo */ }
  if (r.status === 401 || r.status === 403) {
    pedirToken();
    throw new Error((datos && datos.error) || "No autorizado");
  }
  if (!r.ok) throw new Error((datos && datos.error) || `Error ${r.status}`);
  return datos;
}

function pedirToken() {
  const d = $("#dialogo-token");
  if (!d.open) {
    $("#campo-token").value = Estado.token;
    if (typeof d.showModal === "function") d.showModal();
  }
}

/* ------------------------------------------------------------ iconos */
const ICONOS = {
  ok: '<svg class="icono-recibo" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.6 2.6L16 9.6"/></svg>',
  aviso: '<svg class="icono-recibo" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5M12 16.4v.1"/></svg>',
};

/* ------------------------------------------------------------ estado global */
async function cargarEstado() {
  let avisos = "";
  try {
    const e = await api("/api/estado");
    Estado.info = e;
    aplicarModoPublico(e);
    prepararAgente(e);
    $("#version").textContent = "Versión " + e.version;
    let html;
    if (e.jueza_rota) {
      if (e.jueza) html = `<p>Jueza (última consulta): <strong>${h(e.jueza.nombre)}</strong></p>`;
      else html = `<p>La jueza rota entre tus IA en cada consulta</p>`;
    }
    else if (e.jueza) html = `<p>Jueza de hoy: <strong>${h(e.jueza.nombre)}</strong></p>`;
    else if (e.eleccion_fallida) html = `<p><button type="button" class="enlace-aviso" data-panel="elecciones" title="${h(e.eleccion_fallida.motivo || "")}">Sin jueza: la elección falló</button></p>`;
    else html = "<p>Sin jueza elegida todavía</p>";
    html += `<p>${e.modelos_disponibles} ${e.modelos_disponibles === 1 ? "modelo disponible" : "modelos disponibles"}</p>`;
    $("#estado-jueza").innerHTML = html;
    if (e.modo_demo && e.publico) {
      avisos += `<div class="aviso-global"><strong>Modo demostración.</strong> Los modelos son simuladores. Para usar IA reales, <button type="button" class="enlace-aviso" data-sesion="1">configura tus IA</button> (tu clave se queda en tu navegador).</div>`;
    } else if (e.modo_demo) {
      avisos += `<div class="aviso-global"><strong>Modo demostración.</strong> Los modelos son simuladores, no IA reales: sirven para ver el ciclo completo. ` +
        (e.motivo_demo ? h(e.motivo_demo) + (e.motivo_demo.includes(".env") ? " Después, reinicia SARA." : "")
          : "Para usar modelos reales, pon tu clave en el archivo <code>.env</code> (por ejemplo <code>OPENROUTER_API_KEY</code>) y reinicia SARA.") + "</div>";
    }
    $("#ejemplos").innerHTML = (e.ejemplos || []).map(x => `<button type="button" data-ejemplo="${h(x)}">${h(x)}</button>`).join("");
    const pres = $("#presupuesto");
    if (e.limites && pres && !pres.value) pres.placeholder = e.limites.presupuesto_tarea_usd;
  } catch (err) {
    $("#estado-jueza").innerHTML = '<p class="desconectado">No se puede conectar con SARA. Comprueba que la ventana de SARA sigue abierta.</p>';
  }
  try {
    const m = await api("/api/metricas");
    avisos += (m.alertas || []).filter(a => a.nivel !== "info").map(a => `<div class="aviso-global">${h(a.mensaje)}</div>`).join("");
  } catch (e) { /* sin métricas */ }
  const cont = $("#avisos-globales");
  $$(".aviso-global:not(.temporal)", cont).forEach(n => n.remove());
  cont.insertAdjacentHTML("afterbegin", avisos);
}

async function cargarModelosFormulario() {
  try {
    const r = await api("/api/modelos");
    Estado.modelos = r.modelos;
    const disponibles = r.modelos.filter(m => m.disponible);
    $("#lista-modelos-form").innerHTML = disponibles.length ? disponibles.map(m => `
      <label class="check"><input type="checkbox" name="modelo" value="${h(m.id)}" ${m.estado === "activo" ? "checked" : "disabled"}>
        <span>${h(m.nombre)} <small>${h(m.origen || m.proveedor)}${m.privado ? ", privado" : ""}${m.estado !== "activo" ? ", " + h((NOMBRES_ESTADO[m.estado] || [m.estado])[0]).toLowerCase() : ""}</small></span>
      </label>`).join("") : '<p class="vacio">No hay modelos disponibles. Revisa config/modelos.json y el archivo .env.</p>';
    actualizarOpciones();
  } catch (e) { /* se reintenta al volver */ }
}

const NOMBRES_PROVEEDOR = { openrouter: "OpenRouter", openai: "OpenAI", anthropic: "Anthropic", google: "Google",
                            cortecs: "Cortecs", ollama: "Ollama", demo: "el simulador" };

function actualizarOpciones() {
  const sensible = $("#sensible").checked;
  const marcados = $$("input[name=modelo]:checked");
  const elegidos = marcados.map(i => Estado.modelos.find(m => m.id === i.value)).filter(Boolean);
  const usados = elegidos.filter(m => !sensible || m.privado);
  const externos = [...new Set(usados.filter(m => !m.privado).map(m => NOMBRES_PROVEEDOR[m.proveedor] || m.proveedor))];
  let texto;
  if (!usados.length) texto = sensible ? "Ningún modelo privado elegido: una pregunta sensible no saldrá de tu equipo." : "Elige al menos dos IA en Opciones.";
  else if (externos.length) texto = `Tu pregunta se enviará a ${externos.join(", ")}. Si es sensible, márcalo en Opciones.`;
  else texto = "Tu pregunta no sale de modelos privados o locales.";
  $("#aviso-privacidad").textContent = texto;
  const activos = $$("input[name=modelo]:not(:disabled)").length;
  const resumen = [];
  if (sensible) resumen.push("Sensible");
  if (activos && marcados.length < activos) resumen.push(`${marcados.length} de ${activos} IA`);
  if ($("#alto-impacto").checked) resumen.push("Alto impacto");
  $("#resumen-opciones").textContent = resumen.join(", ");
  if (agenteActivo()) {
    const modo = $("#agente-modo").value;
    $("#aviso-privacidad").textContent = modo === "autonomo"
      ? "Modo autónomo: SARA actuará sin preguntar, salvo lo que necesite permisos de administrador. Lo peligroso sigue bloqueado."
      : modo === "ficheros" ? "SARA creará y editará ficheros en esa carpeta sin preguntar; comandos, borrados y abrir programas te los pedirá antes."
      : "SARA te enseñará cada cambio en tu equipo y esperará a que lo apruebes.";
  }
}

/* ------------------------------------------------------------ conversaciones */
function conversaciones() {
  const grupos = new Map();
  for (const t of Estado.tareas) {
    const c = t.conversacion_id || t.id;
    if (!grupos.has(c)) grupos.set(c, []);
    grupos.get(c).push(t);
  }
  return [...grupos.entries()].map(([id, ts]) => {
    const orden = ts.slice().sort((a, b) => a.creada_en.localeCompare(b.creada_en));
    const raiz = orden[0];
    return {
      id, tareas: orden,
      titulo: raiz.contenido_eliminado ? "Contenido eliminado" : raiz.peticion,
      ultima: orden[orden.length - 1].creada_en,
      trabajando: orden.some(t => EN_MARCHA.has(t.estado)),
      espera: orden.some(t => ESPERA_AGENTE.has(t.estado)),
    };
  }).sort((a, b) => b.ultima.localeCompare(a.ultima));
}

async function cargarLista() {
  try {
    const r = await api("/api/tareas?limite=200");
    Estado.tareas = r.tareas;
  } catch (e) { /* se reintenta */ }
  pintarLista();
}

function pintarLista() {
  const convs = conversaciones();
  $("#lista-conversaciones").innerHTML = convs.length ? convs.map(c => {
    const activa = c.id === Estado.conversacion && !Estado.panel;
    return `<li><button type="button" class="conv${activa ? " activa" : ""}" data-conv="${h(c.id)}" title="${h(c.titulo)}"${activa ? ' aria-current="true"' : ""}>
      <span class="conv-titulo">${h(c.titulo)}</span>${c.espera ? '<span class="punto espera" title="Espera tu aprobación o respuesta"></span>'
        : c.trabajando ? '<span class="punto" title="SARA está trabajando"></span>' : ""}</button></li>`;
  }).join("") : '<li class="sin-conversaciones">Tus preguntas aparecerán aquí.</li>';
}

function colocarCompositor() {
  const caja = Estado.cajaCompositor;
  const destino = Estado.conversacion ? $("#muelle") : $("#hueco-inicio");
  if (caja.parentElement !== destino) destino.appendChild(caja);
  $("#muelle").hidden = !Estado.conversacion;
  $("#inicio").hidden = !!Estado.conversacion;
  $("#hilo").hidden = !Estado.conversacion;
  actualizarBotonEnviar();
}

function nuevaConversacion() {
  cerrarPanel();
  cerrarLateral();
  Estado.conversacion = null;
  clearTimeout(Estado.sondeo);
  history.replaceState(null, "", location.pathname);
  $("#hilo").innerHTML = "";
  colocarCompositor();
  pintarLista();
  $("#peticion").focus();
}

async function abrirConversacion(id, { foco = null } = {}) {
  cerrarPanel();
  cerrarLateral();
  if (Estado.conversacion !== id) $("#hilo").innerHTML = "";
  Estado.conversacion = id;
  if (location.hash.slice(1) !== id) history.replaceState(null, "", "#" + id);
  colocarCompositor();
  pintarLista();
  const conv = conversaciones().find(c => c.id === id);
  const ids = conv ? conv.tareas.map(t => t.id) : [id];
  const hilo = $("#hilo");
  for (const tid of ids) {
    if (!document.getElementById("turno-" + tid)) {
      hilo.insertAdjacentHTML("beforeend", `<article class="turno" id="turno-${h(tid)}" data-tarea="${h(tid)}"><p class="cargando">Cargando…</p></article>`);
    }
  }
  await Promise.all(ids.map(cargarTurno));
  const ultima = Estado.expedientes[ids[ids.length - 1]];
  if (ultima && ultima.tarea.tipo === "agente" && Estado.agenteDisponible) {
    const conf = (ultima.agente || {}).config || {};
    Estado.agente = { activo: true, carpeta: conf.carpeta || Estado.agente.carpeta, modo: conf.modo || Estado.agente.modo };
    $("#agente-carpeta").value = Estado.agente.carpeta;
    guardarAgente();
    pintarCompositorAgente();
  }
  if (foco && foco !== ids[ids.length - 1]) {
    const el = document.getElementById("turno-" + foco);
    if (el) el.scrollIntoView({ block: "start" });
  } else {
    $("#desplazable").scrollTop = $("#desplazable").scrollHeight;
  }
  programarSondeo();
  actualizarBotonEnviar();
}

async function abrirTarea(tid) {
  let t = Estado.tareas.find(x => x.id === tid);
  let conv = t && (t.conversacion_id || t.id);
  if (!conv) {
    try {
      const exp = await api("/api/tareas/" + encodeURIComponent(tid));
      conv = exp.tarea.conversacion_id || tid;
      await cargarLista();
    } catch (err) { avisoTemporal("No se encontró esa conversación."); return; }
  }
  await abrirConversacion(conv, { foco: tid });
}

async function cargarTurno(tid) {
  const nodo = () => document.getElementById("turno-" + tid);
  try {
    const exp = await api("/api/tareas/" + encodeURIComponent(tid));
    const previo = Estado.expedientes[tid];
    Estado.expedientes[tid] = exp;
    const n = nodo();
    if (n && (!n.dataset.pintado || !previo || previo.tarea.actualizada_en !== exp.tarea.actualizada_en)) {
      n.innerHTML = pintarTurno(exp);
      n.dataset.pintado = "1";
      if (Estado.abiertos.has(tid)) rellenarDetalle(tid);
    }
    return exp;
  } catch (err) {
    const n = nodo();
    if (n) n.innerHTML = `<p class="fallo-carga">No se pudo cargar este mensaje: ${h(err.message)}</p>`;
    return null;
  }
}

function turnosEnPantalla() {
  return $$("#hilo .turno").map(n => Estado.expedientes[n.dataset.tarea]).filter(Boolean);
}

function conversacionOcupada() {
  return !!Estado.conversacion && turnosEnPantalla().some(e => !e.terminada);
}

function programarSondeo() {
  clearTimeout(Estado.sondeo);
  const enPantalla = turnosEnPantalla().filter(e => !e.terminada);
  const pendientes = enPantalla.map(e => e.tarea.id);
  if (!pendientes.length) return;
  const soloEsperan = enPantalla.every(e => ESPERA_AGENTE.has(e.tarea.estado));
  Estado.sondeo = setTimeout(async () => {
    const caja = $("#desplazable");
    const alFinal = caja.scrollHeight - caja.scrollTop - caja.clientHeight < 160;
    await Promise.all(pendientes.map(cargarTurno));
    if (alFinal) caja.scrollTop = caja.scrollHeight;
    if (pendientes.some(id => (Estado.expedientes[id] || {}).terminada)) {
      cargarLista();
      cargarEstado();
      cargarModelosFormulario();
    }
    actualizarBotonEnviar();
    programarSondeo();
  }, soloEsperan ? 4000 : 1200);
}

/* ------------------------------------------------------------ turnos */
function duracion(t) {
  if (!t.terminada_en) return "";
  const s = (new Date(t.terminada_en) - new Date(t.creada_en)) / 1000;
  if (!isFinite(s) || s < 0) return "";
  return s < 90 ? Math.round(s) + " s" : Math.round(s / 60) + " min";
}

function dinero(x) {
  x = Number(x || 0);
  if (!x) return "sin coste";
  return (x < 0.01 ? x.toFixed(4) : x.toFixed(2)).replace(".", ",") + " $";
}

function pintarTurno(exp) {
  const t = exp.tarea;
  const pregunta = t.contenido_eliminado
    ? '<p class="eliminado">Contenido eliminado por la política de retención.</p>'
    : `<p>${h(t.peticion)}</p>`;
  return `<div class="mensaje-usuario">${pregunta}</div>
    <div class="mensaje-sara">
      <div class="autor"><img src="/static/favicon.svg" alt="" width="22" height="22"><span>SARA</span></div>
      ${pintarCuerpo(exp)}
    </div>`;
}

function pintarCuerpo(exp) {
  const t = exp.tarea;
  if (t.tipo === "agente") return pintarCuerpoAgente(exp);
  if (!exp.terminada) return pintarTrabajando(t);
  let html = "";
  if (t.estado === "fallida") {
    html += `<div class="recibo mal">${ICONOS.aviso}<p>No se pudo responder. ${h(t.error || "")}</p></div>`;
  } else {
    html += `<div class="respuesta md">${t.contenido_eliminado
      ? '<p class="eliminado">Contenido eliminado por la política de retención.</p>' : md(t.respuesta_final)}</div>`;
    html += avisoClavesFallidas(exp);
    html += pintarRecibo(exp);
    html += pintarArreglosPanel(exp);
    if (t.estado === "pendiente_revision_humana") html += pintarRevisionHumana(t);
    if (t.revision_humana) {
      html += `<p class="nota">Revisión humana: <strong>${h(t.revision_humana.decision)}</strong> (${fecha(t.revision_humana.ts)}) ${h(t.revision_humana.nota || "")}</p>`;
    }
  }
  const dur = duracion(t);
  html += `<details class="decidido" data-tarea="${h(t.id)}"${Estado.abiertos.has(t.id) ? " open" : ""}>
    <summary><span class="decidido-titulo">Cómo se ha decidido</span><span class="decidido-coste">${dur ? dur + ", " : ""}${dinero(exp.coste_usd)}</span></summary>
    <div class="decidido-cuerpo"></div>
  </details>`;
  return html;
}

function pintarTrabajando(t) {
  const fases = t.fases || [];
  const i = fases.findIndex(f => f.estado === "en_curso");
  const hechas = fases.filter(f => f.estado === "hecha" || f.estado === "omitida").length;
  const actual = i >= 0 ? fases[i] : fases.find(f => f.estado === "pendiente");
  const paso = Math.min(i >= 0 ? i + 1 : hechas + 1, fases.length || 8);
  let texto = "Preparando la pregunta";
  if (actual) {
    const detalle = actual.detalle || "";
    texto = !detalle ? actual.nombre
      : detalle.toLowerCase().includes(actual.nombre.toLowerCase()) ? detalle : `${actual.nombre}: ${detalle}`;
  }
  return `<div class="trabajando" role="status" aria-live="polite">
      <span class="pulso" aria-hidden="true"></span>
      <span class="trabajando-texto">${h(texto)}</span>
      <span class="paso">Paso ${paso} de ${fases.length || 8}</span>
    </div>`;
}

function avisoClavesFallidas(exp) {
  if (!(Estado.info && Estado.info.publico)) return "";
  const fallos = (exp.propuestas || []).filter(p => p.version === 1 && ["autenticacion", "cuota", "invalida"].includes(p.estado));
  const oks = (exp.propuestas || []).filter(p => p.version === 1 && p.estado === "ok").length;
  if (!fallos.length || oks) return "";
  const tipos = [...new Set(fallos.map(p => FALLO_CLAVE[p.estado] || p.estado))].join(", ");
  return `<div class="aviso-global"><strong>Tus IA no respondieron (${h(tipos)}).</strong> Revisa tu clave o tu crédito. ` +
    `<button type="button" class="enlace-aviso" data-sesion="1">Revisar mis claves</button></div>`;
}

function pintarRecibo(exp) {
  const t = exp.tarea;
  const validas = (exp.propuestas || []).filter(p => p.version === 1 && p.estado === "ok").length;
  const confirmados = (exp.errores || []).filter(e => e.estado === "confirmado");
  const partes = [];
  const ias = validas === 1 ? "1 IA" : `${validas} IA`;
  if (t.tipo === "auditoria") {
    partes.push(t.jueza ? `${validas === 1 ? "1 IA auditó" : `${validas} IA auditaron`} el servidor por separado y la jueza, ${h(t.jueza)}, unió los informes.`
      : `${validas === 1 ? "1 IA auditó" : `${validas} IA auditaron`} el servidor por separado.`);
  } else {
    partes.push(t.jueza ? `Respondieron ${ias} por separado y la jueza, ${h(t.jueza)}, consolidó la respuesta.`
      : `Respondieron ${ias} por separado.`);
  }
  if (t.confianza_etiqueta) partes.push(`Confianza ${h(t.confianza_etiqueta)} (${pct(t.confianza)}).`);
  if (confirmados.length) {
    const quienes = [...new Set(confirmados.map(e => e.modelo))].map(h).join(", ");
    partes.push(confirmados.length === 1 ? `Corrigió un error de ${quienes}.` : `Corrigió ${confirmados.length} errores (${quienes}).`);
  }
  let clase = "bien";
  if (t.integridad !== "completa") {
    clase = "duda";
    const m = (t.motivos_integridad || [])[0];
    partes.push(`Evaluación parcial${m ? ": " + h(String(m).replace(/[.\s]+$/, "")) : ""}.`);
  } else if (t.confianza_etiqueta === "baja") {
    clase = "duda";
  }
  if (t.estado === "pendiente_revision_humana") partes.push("Falta tu aprobación.");
  return `<div class="recibo ${clase}">${clase === "bien" ? ICONOS.ok : ICONOS.aviso}<p>${partes.join(" ")}</p></div>`;
}

const SUBPESTANAS = [["propuestas", "Respuestas"], ["evaluacion", "Evaluación cruzada"], ["jueza", "Jueza"], ["trazabilidad", "Trazabilidad"]];

function rellenarDetalle(tid) {
  const exp = Estado.expedientes[tid];
  const det = $$("details.decidido").find(d => d.dataset.tarea === tid);
  if (!exp || !det) return;
  $(".decidido-cuerpo", det).innerHTML = pintarDetalle(exp);
}

function pintarDetalle(exp) {
  const t = exp.tarea;
  if (t.tipo === "agente") return pintarDetalleAgente(exp);
  const r = t.resolucion || {};
  const pestanas = t.tipo === "auditoria" ? [["datos", "Datos del servidor"], ["arreglos", "Arreglos"], ...SUBPESTANAS] : SUBPESTANAS;
  const sub = Estado.subpestanas[t.id] || (t.tipo === "auditoria" ? "datos" : "propuestas");
  let html = pintarFases(t.fases);
  if (t.contexto && t.contexto.intercambios) {
    html += `<p class="nota">Las IA recibieron como contexto ${t.contexto.intercambios === 1 ? "el intercambio anterior"
      : `los ${t.contexto.intercambios} intercambios anteriores`} de esta conversación.</p>`;
  }
  if (exp.terminada && t.estado !== "fallida") {
    const errores = exp.errores || [];
    html += `<div class="columnas">
      <div class="bloque"><h4>Qué se aprovechó</h4>${lista(r.aportaciones_aceptadas, "Nada registrado.",
        a => `<li><strong>${h(a.propuesta)}</strong>: ${h(a.elemento)} <span class="justif">(${h(a.motivo)})</span></li>`)}</div>
      <div class="bloque"><h4>Correcciones</h4>${lista(r.correcciones, "Ninguna.",
        c => `<li><strong>${h(c.propuesta)}</strong>: ${h(c.error)}. Cambio: ${h(c.cambio)}</li>`)}</div>
      <div class="bloque"><h4>Desacuerdos que quedan</h4>${lista(r.desacuerdos_pendientes, "Ninguno.",
        d => `<li><strong>${h(d.tema)}</strong>: ${h(d.detalle)}</li>`)}</div>
      <div class="bloque"><h4>Errores</h4>${lista(errores, "No se registraron errores.",
        c => `<li>${chipEstado(c.estado)} <strong>${h(c.propuesta || "")}</strong> (${h(c.modelo)}), ${h(c.categoria)}: ${h(c.descripcion || "")}
          ${c.evidencia ? `<div class="justif">Evidencia: ${h(c.evidencia)}</div>` : ""}${c.nota ? `<div class="justif">${h(c.nota)}</div>` : ""}</li>`)}</div>
    </div>`;
    if (r.justificacion_confianza) {
      html += `<p class="nota">Sobre la confianza: ${h(String(r.justificacion_confianza).replace(/[.\s]+$/, ""))}. Es una valoración, no una garantía.</p>`;
    }
  }
  html += pintarAvisos(t);
  html += `<div class="subpestanas" role="tablist">${pestanas.map(([k, n]) =>
    `<button type="button" role="tab" data-sub="${k}" aria-selected="${sub === k}" class="${sub === k ? "activa" : ""}">${n}</button>`).join("")}</div>
    <div class="subvista">${({ datos: pintarDatosServidor, arreglos: pintarArreglos, propuestas: pintarPropuestas,
                               evaluacion: pintarEvaluacion, jueza: pintarJueza, trazabilidad: pintarTrazabilidad })[sub](exp)}</div>`;
  return html;
}

/* ------------------------------------------------------------ enviar */
function actualizarBotonEnviar() {
  const b = $("#boton-enviar");
  const campo = $("#peticion");
  if (!b || !campo) return;
  const ocupada = conversacionOcupada();
  b.disabled = Estado.enviando || ocupada || !campo.value.trim();
  const esperando = ocupada && turnosEnPantalla().some(e => !e.terminada && ESPERA_AGENTE.has(e.tarea.estado));
  campo.placeholder = esperando ? "Aprueba o responde arriba para que el agente siga"
    : ocupada ? "SARA está trabajando en la respuesta…"
    : agenteActivo() ? (Estado.conversacion ? "Pídele el siguiente paso" : "Pídele algo que hacer en tu equipo, por ejemplo «hazme un informe en Word sobre…»")
    : Estado.conversacion ? "Escribe una pregunta de seguimiento" : "Pregunta lo que quieras";
}

function ajustarAltura() {
  const campo = $("#peticion");
  campo.style.height = "auto";
  campo.style.height = Math.min(campo.scrollHeight, Math.round(window.innerHeight * 0.4)) + "px";
}

async function enviar(ev) {
  ev.preventDefault();
  const campo = $("#peticion");
  const texto = campo.value.trim();
  $("#error-form").textContent = "";
  if (!texto || Estado.enviando || conversacionOcupada()) return;
  const cuerpo = {
    peticion: texto,
    modelos: $$("input[name=modelo]:checked").map(i => i.value),
    sensibilidad: $("#sensible").checked ? "sensible" : "normal",
    retencion_dias: Number($("#retencion").value),
    alto_impacto: $("#alto-impacto").checked,
  };
  const presupuesto = $("#presupuesto").value;
  if (presupuesto !== "") cuerpo.presupuesto_usd = Number(presupuesto);
  if (Estado.conversacion) {
    const turnos = turnosEnPantalla();
    cuerpo.conversacion = turnos.length ? turnos[turnos.length - 1].tarea.id : Estado.conversacion;
  }
  const comoAgente = agenteActivo();
  if (comoAgente) {
    cuerpo.carpeta = $("#agente-carpeta").value.trim();
    cuerpo.modo = $("#agente-modo").value;
    delete cuerpo.retencion_dias;
    delete cuerpo.alto_impacto;
  }
  Estado.enviando = true;
  actualizarBotonEnviar();
  try {
    const r = await api(comoAgente ? "/api/agente" : "/api/tareas", { metodo: "POST", cuerpo });
    campo.value = "";
    ajustarAltura();
    if (r.duplicada) avisoTemporal("Esa misma pregunta ya estaba en marcha: te enseño su progreso.");
    await cargarLista();
    await abrirConversacion(r.conversacion_id || r.id, { foco: r.id });
  } catch (err) {
    $("#error-form").textContent = err.message;
  } finally {
    Estado.enviando = false;
    actualizarBotonEnviar();
  }
}

function avisoTemporal(mensaje) {
  const div = document.createElement("div");
  div.className = "aviso-global temporal";
  div.textContent = mensaje;
  $("#avisos-globales").appendChild(div);
  setTimeout(() => div.remove(), 6000);
}

/* ------------------------------------------------------------ panel y menú */
const CARGAS_PANEL = { servidores: () => cargarServidores(), modelos: () => cargarModelos(), elecciones: () => cargarElecciones(),
                       aprendizaje: () => cargarAprendizaje(), sistema: () => cargarSistema() };

function abrirPanel(nombre) {
  if (!CARGAS_PANEL[nombre]) return;
  if (document.body.classList.contains("publico") && PANELES_OCULTOS_PUBLICO.includes(nombre)) return;
  Estado.panel = nombre;
  clearTimeout(Estado.sondeo);
  $("#vista-chat").classList.remove("activa");
  $("#vista-panel").classList.add("activa");
  $$(".panel-seccion").forEach(s => { s.hidden = s.id !== "contenido-" + nombre; });
  $$(".panel-nav button").forEach(b => b.classList.toggle("activa", b.dataset.panel === nombre));
  $(".auditar").classList.toggle("activa", nombre === "servidores");
  history.replaceState(null, "", "#panel-" + nombre);
  pintarLista();
  cerrarLateral();
  $("#vista-panel").scrollTop = 0;
  CARGAS_PANEL[nombre]();
}

function cerrarPanel() {
  if (!Estado.panel) return;
  Estado.panel = null;
  $("#vista-panel").classList.remove("activa");
  $("#vista-chat").classList.add("activa");
  $$(".panel-nav button").forEach(b => b.classList.remove("activa"));
  $(".auditar").classList.remove("activa");
  programarSondeo();
}

function abrirLateral() {
  $("#lateral").classList.add("abierto");
  $("#velo").hidden = false;
  $("#abrir-lateral").setAttribute("aria-expanded", "true");
}

function cerrarLateral() {
  $("#lateral").classList.remove("abierto");
  $("#velo").hidden = true;
  $("#abrir-lateral").setAttribute("aria-expanded", "false");
}

async function rutaDesdeHash() {
  const id = decodeURIComponent(location.hash.slice(1));
  if (id.startsWith("panel-")) abrirPanel(id.slice(6));
  else if (/^t_[a-f0-9]+$/.test(id)) {
    if (id !== Estado.conversacion) await abrirTarea(id);
  } else if (!id && (Estado.conversacion || Estado.panel)) nuevaConversacion();
}


/* ------------------------------------------------------------ auditoría de servidores */
const ESTADO_EVIDENCIA = { ejecutado: ["Ejecutado", "ok"], rechazado: ["Rechazado", "error"], fallido: ["Sin resultado", "aviso"] };
const NOMBRE_AREA = { sistema: "Sistema", actualizaciones: "Actualizaciones", red: "Red", cortafuegos: "Cortafuegos", ssh: "SSH",
  usuarios: "Usuarios y accesos", registros: "Registros", servicios: "Servicios", docker: "Docker",
  ficheros: "Ficheros y endurecimiento", lynis: "Lynis" };
Estado.evidencias = {};

function pintarDatosServidor(exp) {
  const tid = exp.tarea.id;
  const ev = Estado.evidencias[tid];
  if (!ev) {
    api(`/api/tareas/${encodeURIComponent(tid)}/evidencias`).then(r => { Estado.evidencias[tid] = r.evidencias; rellenarDetalle(tid); })
      .catch(err => { Estado.evidencias[tid] = []; avisoTemporal(err.message); });
    return '<p class="cargando">Cargando los datos del servidor…</p>';
  }
  if (!ev.length) return '<p class="vacio">No se llegaron a recoger datos del servidor.</p>';
  const fila = e => {
    const [nombre, tono] = ESTADO_EVIDENCIA[e.estado] || [e.estado, ""];
    const quien = e.ronda > 0 ? `<span class="motivo">Pedido por ${h(e.pedido_por || "")}${e.motivo ? ": " + h(e.motivo) : ""}</span>` : "";
    return `<details class="evidencia"><summary>${chip(nombre, tono)}<strong>${h(e.ronda > 0 ? "" : e.titulo || "")}</strong><code>${h(e.comando)}</code>${quien}</summary>
      <pre>${h(e.salida || "(sin salida)")}</pre>${e.codigo !== null && e.codigo !== undefined ? `<p class="justif">Código de salida: ${e.codigo}</p>` : ""}</details>`;
  };
  const rondas = [...new Set(ev.map(e => e.ronda))].sort((a, b) => a - b);
  let html = `<p class="nota">SARA ejecutó estos comandos de solo lectura y ocultó contraseñas, tokens y claves antes de pasar la salida a las IA. `
    + `Las IA recibieron los mismos datos sin saber cuál pidió cada comando.</p><div class="evidencias">`;
  for (const r of rondas) {
    const filas = ev.filter(e => e.ronda === r);
    if (r === 0) {
      const areas = [...new Set(filas.map(e => e.area))];
      html += `<h4>Recogida inicial (${filas.length} comandos)</h4>`;
      for (const a of areas) html += `<h4 class="justif">${h(NOMBRE_AREA[a] || a)}</h4>` + filas.filter(e => e.area === a).map(fila).join("");
    } else {
      html += `<h4>Ronda de investigación ${r} (${filas.length} pedidos)</h4>` + filas.map(fila).join("");
    }
  }
  return html + "</div>";
}

/* ------------------------------------------------------------ arreglos (SARA aplica) */
Estado.arreglos = {};
Estado.planPedido = new Set();
const ESTADO_ARREGLO = { propuesto: ["Por aplicar", ""], aplicado: ["Aplicado", "ok"], fallido: ["Falló", "error"],
  manual: ["A mano", "aviso"], descartado: ["Descartado", ""] };
const GRAVEDAD = { critica: "error", alta: "error", media: "aviso", baja: "" };

/* --- panel en el propio chat, debajo de la respuesta de la auditoría --- */
function pintarArreglosPanel(exp) {
  const t = exp.tarea;
  if (t.tipo !== "auditoria" || !exp.terminada || t.estado === "fallida") return "";
  return `<div class="arreglos-chat" data-tarea="${h(t.id)}">${pintarArreglosChatCuerpo(exp)}</div>`;
}

function rellenarArreglosChat(tid) {
  const exp = Estado.expedientes[tid];
  const cont = $$(".arreglos-chat").find(d => d.dataset.tarea === tid);
  if (exp && cont) cont.innerHTML = pintarArreglosChatCuerpo(exp);
}

function pedirPlan(tid) {
  if (Estado.planPedido.has(tid)) return;
  Estado.planPedido.add(tid);
  api(`/api/tareas/${encodeURIComponent(tid)}/plan-arreglos`, { metodo: "POST" })
    .then(() => { Estado.arreglos[tid] = { arreglos: [], planificando: true }; rellenarArreglosChat(tid); sondearPlan(tid); })
    .catch(err => { Estado.planPedido.delete(tid); avisoTemporal(err.message); });
}

function pintarArreglosChatCuerpo(exp) {
  const tid = exp.tarea.id;
  const cab = '<div class="arreglos-chat-cab">Arreglos que SARA puede aplicar</div>'
    + '<p class="nota">SARA hace copia de seguridad, aplica el cambio, lo verifica y, si falla o se pierde el acceso, lo revierte.</p>';
  const est = Estado.arreglos[tid];
  if (!est) {
    api(`/api/tareas/${encodeURIComponent(tid)}/arreglos`).then(r => {
      Estado.arreglos[tid] = r;
      if (r.planificando) sondearPlan(tid);
      else if (!(r.arreglos || []).length) pedirPlan(tid);
      rellenarArreglosChat(tid);
    }).catch(() => {});
    return cab + '<p class="cargando">Revisando…</p>';
  }
  if (est.planificando) return cab + '<p class="cargando">SARA está preparando los arreglos (las IA proponen y la jueza los revisa)…</p>';
  const lista = est.arreglos || [];
  if (!lista.length) {
    if (!Estado.planPedido.has(tid)) { pedirPlan(tid); return cab + '<p class="cargando">Preparando los arreglos…</p>'; }
    return cab + (est.error_plan ? `<p class="error">${h(est.error_plan)}</p>` : '<p class="vacio">No hay arreglos que proponer.</p>');
  }
  return cab + `<div class="arreglos-lista">${lista.map(filaArregloChat).join("")}</div>`;
}

function filaArregloChat(a) {
  const [nombre, tono] = ESTADO_ARREGLO[a.estado] || [a.estado, ""];
  const cmds = (a.comandos || []).map(c => `<code>${h(c)}</code>`).join("<br>");
  const salida = a.salida_despues ? `<details class="evidencia"><summary>Ver qué hizo SARA</summary><pre>${h(a.salida_despues)}</pre></details>` : "";
  const puede = !a.manual && (a.estado === "propuesto" || a.estado === "fallido");
  const botones = puede
    ? `<div class="arreglo-botones"><button type="button" class="primario pequeno" data-aplicar-uno="${h(a.id)}" data-tarea="${h(a.tarea_id)}">Aplicar</button>
       <button type="button" class="secundario pequeno" data-descartar="${h(a.id)}" data-tarea="${h(a.tarea_id)}">Descartar</button></div>`
    : "";
  return `<div class="arreglo">
    <div class="arreglo-cab">${chip((a.gravedad || "").toUpperCase(), GRAVEDAD[a.gravedad] || "")} ${chip(nombre, tono)}
      ${a.acceso_critico ? chip("Acceso", "aviso") : ""}<strong> ${h(a.hallazgo)}</strong></div>
    ${a.descripcion ? `<p class="justif">${h(a.descripcion)}</p>` : ""}
    ${cmds ? `<div class="arreglo-cmds">${cmds}</div>` : ""}
    ${a.manual && a.nota_manual ? `<p class="nota">A mano: ${h(a.nota_manual)}</p>` : ""}
    ${salida}${botones}
  </div>`;
}

function pintarArreglos(exp) {
  const t = exp.tarea, tid = t.id;
  if (!exp.terminada || t.estado === "fallida") return '<p class="vacio">El plan de arreglos estará disponible cuando termine la auditoría.</p>';
  const estado = Estado.arreglos[tid];
  if (!estado) {
    api(`/api/tareas/${encodeURIComponent(tid)}/arreglos`).then(r => { Estado.arreglos[tid] = r; if (r.planificando) sondearPlan(tid); rellenarDetalle(tid); })
      .catch(err => { Estado.arreglos[tid] = { arreglos: [] }; avisoTemporal(err.message); });
    return '<p class="cargando">Cargando…</p>';
  }
  if (estado.planificando) return '<p class="cargando">SARA está preparando el plan de arreglos (las IA proponen y la jueza lo revisa)…</p>';
  const lista = estado.arreglos || [];
  const intro = '<p class="nota">SARA aplica los arreglos ella misma por SSH: hace copia de seguridad del fichero, aplica el cambio, '
    + 'comprueba que quedó bien y, si algo falla o se pierde el acceso, lo revierte sola. Lo destructivo queda como paso manual.</p>';
  if (!lista.length) {
    return intro + (estado.error_plan ? `<p class="error">${h(estado.error_plan)}</p>` : "")
      + `<button type="button" class="primario" data-plan-arreglos="${h(tid)}">Proponer arreglos</button>`;
  }
  const aplicables = lista.filter(a => !a.manual && (a.estado === "propuesto" || a.estado === "fallido"));
  const fila = a => {
    const [nombre, tono] = ESTADO_ARREGLO[a.estado] || [a.estado, ""];
    const puede = !a.manual && (a.estado === "propuesto" || a.estado === "fallido");
    const cmds = (a.comandos || []).map(c => `<code>${h(c)}</code>`).join("<br>");
    const salida = a.salida_despues ? `<details class="evidencia"><summary>Ver qué hizo SARA</summary><pre>${h(a.salida_despues)}</pre></details>` : "";
    return `<div class="arreglo">
      <label class="arreglo-cab">
        ${puede ? `<input type="checkbox" data-arr="${h(a.id)}" checked>` : '<span class="hueco"></span>'}
        <span>${chip((a.gravedad || "").toUpperCase(), GRAVEDAD[a.gravedad] || "")} ${chip(nombre, tono)}
          ${a.acceso_critico ? chip("Acceso", "aviso") : ""}<strong> ${h(a.hallazgo)}</strong></span>
      </label>
      ${a.descripcion ? `<p class="justif">${h(a.descripcion)}</p>` : ""}
      ${cmds ? `<div class="arreglo-cmds">${cmds}</div>` : ""}
      ${a.manual && a.nota_manual ? `<p class="nota">A mano: ${h(a.nota_manual)}</p>` : ""}
      ${salida}
    </div>`;
  };
  let html = intro;
  if (aplicables.length) {
    html += `<div class="acciones"><button type="button" class="primario" data-aplicar="${h(tid)}">Aplicar los marcados</button>
      <button type="button" class="secundario" data-replan="${h(tid)}">Rehacer el plan</button></div>`;
  }
  html += `<div class="arreglos-lista">${lista.map(fila).join("")}</div>`;
  return html;
}

function sondearPlan(tid) {
  clearTimeout(Estado["plan_" + tid]);
  Estado["plan_" + tid] = setTimeout(async () => {
    try {
      const r = await api(`/api/tareas/${encodeURIComponent(tid)}/arreglos`);
      Estado.arreglos[tid] = r;
      rellenarArreglosChat(tid);
      if (r.planificando) sondearPlan(tid); else rellenarDetalle(tid);
    } catch (e) { /* reintenta al abrir */ }
  }, 3000);
}

async function accionArreglos(el, d) {
  const tid = d.planArreglos || d.replan || d.aplicar || d.tarea;
  if (d.aplicarUno || d.descartar) {
    const ruta = d.aplicarUno ? "aplicar-arreglos" : "descartar-arreglo";
    const cuerpo = d.aplicarUno ? { ids: [d.aplicarUno] } : { id: d.descartar };
    el.disabled = true; el.textContent = d.aplicarUno ? "Aplicando…" : "…";
    try {
      const r = await api(`/api/tareas/${encodeURIComponent(tid)}/${ruta}`, { metodo: "POST", cuerpo });
      Estado.arreglos[tid] = { arreglos: r.arreglos };
      rellenarArreglosChat(tid); rellenarDetalle(tid);
    } catch (err) { el.disabled = false; avisoTemporal(err.message); }
    return;
  }
  if (d.planArreglos || d.replan) {
    el.disabled = true;
    try {
      await api(`/api/tareas/${encodeURIComponent(tid)}/plan-arreglos`, { metodo: "POST" });
      Estado.arreglos[tid] = { arreglos: [], planificando: true };
      rellenarDetalle(tid); sondearPlan(tid);
    } catch (err) { el.disabled = false; avisoTemporal(err.message); }
  } else if (d.aplicar) {
    const det = el.closest(".subvista");
    const ids = $$("input[data-arr]:checked", det).map(i => i.dataset.arr);
    if (!ids.length) { avisoTemporal("Marca al menos un arreglo."); return; }
    el.disabled = true; el.textContent = "Aplicando…";
    try {
      const r = await api(`/api/tareas/${encodeURIComponent(tid)}/aplicar-arreglos`, { metodo: "POST", cuerpo: { ids } });
      Estado.arreglos[tid] = { arreglos: r.arreglos };
      rellenarDetalle(tid);
    } catch (err) { el.disabled = false; el.textContent = "Aplicar los marcados"; avisoTemporal(err.message); }
  }
}

async function cargarServidores() {
  const cont = $("#contenido-servidores");
  let lista = [];
  try { lista = (await api("/api/servidores")).servidores; } catch (err) { cont.innerHTML = `<p class="error">${h(err.message)}</p>`; return; }
  const ultimas = {};
  for (const t of Estado.tareas) if (t.tipo === "auditoria" && t.objetivo && !ultimas[t.objetivo]) ultimas[t.objetivo] = t;
  const tarjetas = lista.map(s => {
    const u = ultimas[s.id];
    return `<div class="tarjeta servidor" data-servidor="${h(s.id)}">
      <div class="cab"><div><h3>${h(s.nombre)}</h3><div class="direccion">${h(s.host === "local" ? "este equipo" : `${s.usuario ? s.usuario + "@" : ""}${s.host}:${s.puerto}`)}</div></div>
        <div>${s.sudo ? chip("Con sudo", "acento") : chip("Sin sudo")}</div></div>
      ${s.descripcion ? `<p class="nota">${h(s.descripcion)}</p>` : ""}
      ${u ? `<p class="nota">Última auditoría: <a href="#${h(u.conversacion_id || u.id)}" data-abrir-tarea="${h(u.id)}">${fecha(u.creada_en)}</a> (${h((NOMBRES_ESTADO[u.estado] || [u.estado])[0]).toLowerCase()})</p>` : ""}
      <div class="acciones">
        <button type="button" class="primario" data-auditar="${h(s.id)}">Auditar ahora</button>
        <button type="button" class="secundario" data-probar="${h(s.id)}">Probar conexión</button>
        <button type="button" class="secundario" data-editar-servidor="${h(s.id)}">Editar</button>
        <button type="button" class="peligro" data-eliminar-servidor="${h(s.id)}">Eliminar</button>
      </div>
      <div class="resultado-prueba"></div>
    </div>`;
  }).join("");
  cont.innerHTML = `
    <h2>Auditoría de servidores</h2>
    <p class="nota">SARA se conecta por SSH con tu clave, ejecuta más de 50 comprobaciones de solo lectura y deja que las IA pidan más datos `
    + `para profundizar (solo se ejecutan comandos de solo lectura). Después cada IA audita por separado, se evalúan entre ellas y la jueza `
    + `une los informes en uno, ordenado por gravedad. Contraseñas, tokens y claves privadas se ocultan antes de enviar nada a los modelos.</p>
    <div class="separado">${tarjetas || '<p class="vacio">Aún no hay servidores. Añade uno abajo.</p>'}</div>
    <div class="tarjeta separado">
      <h3 id="titulo-form-servidor">Añadir un servidor</h3>
      <form id="form-servidor" class="form-servidor">
        <input type="hidden" name="id">
        <label class="campo">Nombre<input type="text" name="nombre" required placeholder="serv"></label>
        <label class="campo">Dirección (IP, nombre o nombre de Tailscale)<input type="text" name="host" required placeholder="serv o 100.64.0.10"></label>
        <label class="campo">Usuario SSH<input type="text" name="usuario" placeholder="sara-auditor"></label>
        <label class="campo">Puerto<input type="number" name="puerto" value="22" min="1" max="65535"></label>
        <label class="campo ancho">Clave privada (déjalo vacío si ya entras con <code>ssh</code> sin contraseña)<input type="text" name="clave" placeholder="~/.ssh/sara_auditor"></label>
        <label class="campo ancho">Qué es este servidor (ayuda a las IA a valorar los riesgos)<input type="text" name="descripcion" placeholder="Debian con Vaultwarden en Docker, solo accesible por Tailscale"></label>
        <label class="check ancho"><input type="checkbox" name="sudo"> Usar sudo sin contraseña si está configurado (permite revisar el cortafuegos, los registros y Docker a fondo)</label>
        <label class="check ancho"><input type="checkbox" name="autorizado" required> Confirmo que el servidor es mío o que tengo autorización para auditarlo</label>
        <div class="acciones ancho"><button type="submit" class="primario">Guardar servidor</button><span id="error-servidor" class="error"></span></div>
      </form>
    </div>
    <details class="tarjeta">
      <summary><strong>Cómo preparar el acceso (5 minutos)</strong></summary>
      <ol class="pasos">
        <li>En tu ordenador (PowerShell), crea una clave solo para SARA y pulsa Enter cuando pida frase de paso:
          <pre>ssh-keygen -t ed25519 -f "$env:USERPROFILE\\.ssh\\sara_auditor"</pre></li>
        <li>En el servidor, crea un usuario para SARA y autoriza esa clave (pega el contenido de <code>sara_auditor.pub</code>):
          <pre>sudo adduser --disabled-password --gecos "" sara-auditor
sudo mkdir -p /home/sara-auditor/.ssh
echo "PEGA_AQUI_LA_CLAVE_PUBLICA" | sudo tee /home/sara-auditor/.ssh/authorized_keys
sudo chown -R sara-auditor: /home/sara-auditor/.ssh
sudo chmod 700 /home/sara-auditor/.ssh; sudo chmod 600 /home/sara-auditor/.ssh/authorized_keys</pre></li>
        <li>Para que la auditoría llegue al máximo (cortafuegos, registros, Docker, Lynis), dale sudo sin contraseña. SARA solo ejecuta comandos de solo lectura, pero ten en cuenta que ese usuario podrá actuar como administrador:
          <pre>echo "sara-auditor ALL=(ALL) NOPASSWD: ALL" | sudo tee /etc/sudoers.d/sara-auditor
sudo chmod 440 /etc/sudoers.d/sara-auditor</pre></li>
        <li>Opcional, para más datos: <pre>sudo apt install lynis debsecan needrestart</pre></li>
        <li>Añade el servidor aquí con el usuario <code>sara-auditor</code> y la clave <code>~/.ssh/sara_auditor</code>, marca sudo y pulsa «Probar conexión».</li>
      </ol>
    </details>`;
  $("#form-servidor").addEventListener("submit", guardarServidor);
}

async function guardarServidor(ev) {
  ev.preventDefault();
  const f = ev.target;
  const cuerpo = Object.fromEntries(["id", "nombre", "host", "usuario", "puerto", "clave", "descripcion"].map(k => [k, f.elements[k].value.trim()]));
  cuerpo.puerto = Number(cuerpo.puerto || 22);
  cuerpo.sudo = f.elements.sudo.checked;
  cuerpo.autorizado = f.elements.autorizado.checked;
  if (!cuerpo.id) delete cuerpo.id;
  try {
    await api("/api/servidores", { metodo: "POST", cuerpo });
    cargarServidores();
  } catch (err) { $("#error-servidor").textContent = err.message; }
}

async function accionServidor(el, d) {
  if (d.auditar) {
    el.disabled = true; el.textContent = "Empezando…";
    const r = await api("/api/auditorias", { metodo: "POST", cuerpo: { servidor: d.auditar } });
    await cargarLista();
    await abrirConversacion(r.conversacion_id || r.id, { foco: r.id });
  } else if (d.probar) {
    const caja = $(".resultado-prueba", el.closest(".servidor"));
    el.disabled = true; caja.innerHTML = '<p class="cargando">Conectando…</p>';
    try {
      const r = await api(`/api/servidores/${encodeURIComponent(d.probar)}/probar`, { metodo: "POST" });
      caja.innerHTML = r.ok ? `${chip("Conexión correcta", "ok")}<pre>${h(r.salida)}</pre>` : `${chip("No se pudo conectar", "error")}<pre>${h(r.error)}</pre>`;
    } finally { el.disabled = false; }
  } else if (d.editarServidor) {
    const s = (await api("/api/servidores")).servidores.find(x => x.id === d.editarServidor);
    const f = $("#form-servidor");
    if (!s || !f) return;
    for (const k of ["id", "nombre", "host", "usuario", "puerto", "clave", "descripcion"]) f.elements[k].value = s[k] ?? "";
    f.elements.sudo.checked = !!s.sudo;
    f.elements.autorizado.checked = !!s.autorizado;
    $("#titulo-form-servidor").textContent = `Editar «${s.nombre}»`;
    f.scrollIntoView({ block: "center" });
  } else if (d.eliminarServidor) {
    if (el.dataset.confirmar !== "1") { el.dataset.confirmar = "1"; el.textContent = "Pulsa otra vez para eliminar"; return; }
    await api(`/api/servidores/${encodeURIComponent(d.eliminarServidor)}/eliminar`, { metodo: "POST" });
    cargarServidores();
  }
}


/* ------------------------------------------------------------ modo público (cada usuario con sus IA) */
const PANELES_OCULTOS_PUBLICO = ["elecciones", "aprendizaje", "sistema"];  // elección, aprendizaje y registro/costes son globales: no aplican por usuario
function aplicarModoPublico(e) {
  if (!e || !e.publico) return;
  document.body.classList.add("publico");
  const bot = $(".auditar");
  if (bot && !bot.dataset.sesion) {
    bot.removeAttribute("data-panel");
    bot.dataset.sesion = "1";
    bot.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 11V7a5 5 0 0 1 10 0v4"/><rect x="5" y="11" width="14" height="10" rx="2"/></svg> Mis IA y claves';
  }
  PANELES_OCULTOS_PUBLICO.forEach(p => {
    const b = document.querySelector(`.panel-nav [data-panel="${p}"]`);
    if (b) b.hidden = true;
  });
  const act = document.querySelector(".panel-nav button.activa");
  if (act && PANELES_OCULTOS_PUBLICO.includes(act.dataset.panel)) cerrarPanel();
  if (!Estado.sesion || !Estado.sesion.configurado) abrirSesion();
}

function filaModeloSesion(m) {
  const cont = $("#sesion-modelos");
  const div = document.createElement("div");
  div.className = "sesion-modelo";
  div.innerHTML = `
    <input type="text" class="sm-nombre" placeholder="Nombre (p. ej. GPT-4o)" value="${m ? h(m.nombre || "") : ""}">
    <select class="sm-prov">
      <option value="openai">OpenAI</option>
      <option value="anthropic">Anthropic</option>
      <option value="google">Gemini</option>
      <option value="openrouter">OpenRouter</option>
    </select>
    <input type="text" class="sm-api" placeholder="id del modelo (p. ej. gpt-4o)" value="${m ? h(m.modelo_api || "") : ""}">
    <button type="button" class="secundario sm-quitar">✕</button>`;
  if (m && m.proveedor) $(".sm-prov", div).value = m.proveedor;
  $(".sm-quitar", div).addEventListener("click", () => div.remove());
  cont.appendChild(div);
}

function abrirSesion() {
  const d = $("#dialogo-sesion");
  const ses = Estado.sesion || {};
  const f = $("#form-sesion");
  for (const v of Object.values(VAR_PROV)) if (f.elements[v]) f.elements[v].value = (ses.claves && ses.claves[v]) || "";
  $("#sesion-modelos").innerHTML = "";
  (ses.modelos || []).forEach(filaModeloSesion);
  $("#error-sesion").textContent = "";
  if (!d.open) d.showModal();
}

function recogerSesion() {
  const f = $("#form-sesion");
  const claves = {};
  for (const [prov, v] of Object.entries(VAR_PROV)) {
    const val = (f.elements[v].value || "").trim();
    if (val) claves[v] = val;
  }
  const modelos = $$("#sesion-modelos .sesion-modelo").map(div => {
    const nombre = $(".sm-nombre", div).value.trim();
    const proveedor = $(".sm-prov", div).value;
    const modelo_api = $(".sm-api", div).value.trim();
    if (!modelo_api) return null;
    const id = "u-" + (nombre || modelo_api).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40);
    return { id, nombre: nombre || modelo_api, proveedor, modelo_api };
  }).filter(Boolean);
  return { claves, modelos };
}

function cerrarSesionYrecargar() {
  $("#dialogo-sesion").close();
  return Promise.all([cargarEstado(), cargarModelosFormulario(), cargarLista()]);
}

async function guardarSesionDesdeForm(demo) {
  const cliente = (Estado.sesion && Estado.sesion.cliente) || nuevoCliente();
  const base = demo ? { claves: {}, modelos: [] } : recogerSesion();
  if (!demo && !Object.keys(base.claves).length && !base.modelos.length) {
    $("#error-sesion").textContent = "Pon al menos una clave (OpenRouter basta) o usa el modo demo.";
    return;
  }
  guardarSesion({ cliente, configurado: true, ...base });
  if (demo) { await cerrarSesionYrecargar(); return; }
  // Comprobar que las claves funcionan antes de empezar
  $("#error-sesion").textContent = "Comprobando tus claves…";
  let r;
  try {
    r = await api("/api/validar-claves", { metodo: "POST" });
  } catch (e) { await cerrarSesionYrecargar(); return; }   // si la comprobación falla, no bloquear
  if (!r.modelos_reales) {
    $("#error-sesion").textContent = "No hay modelos listos. Pon una clave de OpenRouter o añade un modelo con su clave.";
    return;
  }
  const malos = Object.entries(r.proveedores || {}).filter(([, v]) => v !== "ok");
  if (malos.length) {
    const detalle = malos.map(([k, v]) => `${k}: ${FALLO_CLAVE[v] || v}`).join("; ");
    $("#error-sesion").innerHTML = `⚠️ ${h(detalle)}. <button type="button" class="secundario pequeno" id="sesion-forzar">Guardar igualmente</button>`;
    $("#sesion-forzar").addEventListener("click", cerrarSesionYrecargar);
    return;
  }
  $("#error-sesion").textContent = "✓ Claves correctas.";
  await cerrarSesionYrecargar();
}

/* ------------------------------------------------------------ eventos */
document.addEventListener("click", async ev => {
  const el = ev.target.closest("button, a[data-nueva], [data-abrir-tarea]");
  if (!el) return;
  const d = el.dataset;
  try {
    if (d.nueva !== undefined) { ev.preventDefault(); nuevaConversacion(); }
    else if (d.conv) abrirConversacion(d.conv);
    else if (d.panel) abrirPanel(d.panel);
    else if (d.auditar || d.probar || d.editarServidor || d.eliminarServidor) await accionServidor(el, d);
    else if (d.planArreglos || d.replan || d.aplicar || d.aplicarUno || d.descartar) await accionArreglos(el, d);
    else if (d.ag) await accionAgente(el, d);
    else if (el.id === "boton-agente") alternarAgente();
    else if (d.sesion) abrirSesion();
    else if (d.ejemplo) { $("#peticion").value = d.ejemplo; ajustarAltura(); actualizarBotonEnviar(); $("#peticion").focus(); }
    else if (d.sub) {
      const det = el.closest("details.decidido");
      if (det) { Estado.subpestanas[det.dataset.tarea] = d.sub; rellenarDetalle(det.dataset.tarea); }
    } else if (d.abrirTarea) { ev.preventDefault(); abrirTarea(d.abrirTarea); }
    else if (d.revision) {
      const nota = ($$("[data-nota-revision]").find(x => x.dataset.notaRevision === d.tarea) || {}).value || "";
      await api(`/api/tareas/${encodeURIComponent(d.tarea)}/revision`, { metodo: "POST", cuerpo: { decision: d.revision, nota } });
      await cargarTurno(d.tarea);
      cargarLista();
    } else if (d.estadoModelo) {
      await api(`/api/modelos/${encodeURIComponent(d.modelo)}/estado`, { metodo: "POST", cuerpo: { estado: d.estadoModelo } });
      cargarModelos(); cargarModelosFormulario();
    } else if (d.recuperar) {
      el.disabled = true;
      await api(`/api/recuperaciones/${encodeURIComponent(d.recuperar)}/lanzar`, { metodo: "POST" });
      setTimeout(cargarModelos, 1500);
    } else if (d.detectar !== undefined) {
      const r = await api("/api/modelos/detectar", { metodo: "POST" });
      el.textContent = r.nuevos.length ? `Detectados: ${r.nuevos.length}` : "No se encontró Ollama";
      cargarModelos(); cargarModelosFormulario(); cargarEstado();
    } else if (d.extraordinaria !== undefined) {
      el.disabled = true; el.textContent = "Elección en curso…";
      await api("/api/elecciones/extraordinaria", { metodo: "POST", cuerpo: { motivo: "Convocada desde la interfaz" } });
      setTimeout(() => { cargarElecciones(); cargarEstado(); }, 2500);
    } else if (d.errorAccion) {
      const texto = ($(`[data-texto-error="${d.error}"]`) || {}).value || "";
      const cuerpo = d.errorAccion === "confirmar" ? { evidencia: texto } : { motivo: texto };
      await api(`/api/errores/${encodeURIComponent(d.error)}/${d.errorAccion}`, { metodo: "POST", cuerpo });
      cargarAprendizaje();
    } else if (d.verificar !== undefined) {
      const r = await api("/api/auditoria/verificar");
      $("#resultado-verificacion").innerHTML = r.ok ? chip(`Cadena íntegra (${r.entradas} entradas)`, "ok")
        : chip(`Cadena rota en la entrada ${r.primer_fallo}`, "error");
    } else if (el.id === "boton-opciones") {
      const abierto = $("#opciones").hidden;
      $("#opciones").hidden = !abierto;
      el.setAttribute("aria-expanded", String(abierto));
    } else if (el.id === "abrir-lateral") abrirLateral();
    else if (el.id === "cerrar-lateral") cerrarLateral();
  } catch (err) {
    avisoTemporal(err.message);
  }
});

document.addEventListener("toggle", ev => {
  const det = ev.target;
  if (!det.matches || !det.matches("details.decidido")) return;
  const tid = det.dataset.tarea;
  if (det.open) { Estado.abiertos.add(tid); rellenarDetalle(tid); }
  else Estado.abiertos.delete(tid);
}, true);

document.addEventListener("change", ev => {
  if (ev.target.name === "modelo" || ["sensible", "alto-impacto"].includes(ev.target.id)) actualizarOpciones();
  if (ev.target.id === "agente-modo" || ev.target.id === "agente-carpeta") {
    Estado.agente.modo = $("#agente-modo").value;
    Estado.agente.carpeta = $("#agente-carpeta").value.trim();
    guardarAgente();
    actualizarOpciones();
  }
});

function conectarCompositor() {
  const campo = $("#peticion");
  $("#compositor").addEventListener("submit", enviar);
  campo.addEventListener("input", () => { ajustarAltura(); actualizarBotonEnviar(); });
  campo.addEventListener("keydown", ev => {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
      ev.preventDefault();
      if (!$("#boton-enviar").disabled) $("#compositor").requestSubmit();
    }
  });
}

$("#velo").addEventListener("click", cerrarLateral);
document.addEventListener("keydown", ev => { if (ev.key === "Escape") cerrarLateral(); });
$("#form-token").addEventListener("submit", () => {
  guardarToken($("#campo-token").value.trim());
  setTimeout(() => { cargarEstado(); cargarModelosFormulario(); cargarLista(); }, 50);
});
$("#form-sesion").addEventListener("submit", (ev) => { ev.preventDefault(); guardarSesionDesdeForm(false); });
$("#sesion-demo").addEventListener("click", () => guardarSesionDesdeForm(true));
$("#sesion-add-modelo").addEventListener("click", () => filaModeloSesion());
window.addEventListener("hashchange", rutaDesdeHash);

(async function iniciar() {
  Estado.cajaCompositor = $("#plantilla-compositor").content.firstElementChild.cloneNode(true);
  colocarCompositor();
  conectarCompositor();
  const aviso = document.createElement("div");
  aviso.className = "aviso-conexion";
  aviso.textContent = "Conectando con SARA…";
  document.body.appendChild(aviso);
  const lento = setTimeout(() => { aviso.textContent = "El servidor estaba en reposo; despertando (puede tardar ~30–60 s)…"; }, 4000);
  try {
    await Promise.all([cargarEstado(), cargarModelosFormulario(), cargarLista()]);
  } finally {
    clearTimeout(lento); aviso.remove();
  }
  await rutaDesdeHash();
  if (!Estado.conversacion && !Estado.panel) $("#peticion").focus();
  setInterval(cargarEstado, 20000);
  setInterval(() => { if (!document.hidden) cargarLista(); }, 15000);
})();
/* ------------------------------------------------------------ expediente */
function pintarFases(fases) {
  return `<div class="fases">${(fases || []).map(f => `
    <div class="fase ${h(f.estado)}" title="${h(f.detalle || "")}">
      <strong>${h(f.nombre)}</strong><span>${h(f.detalle || (f.estado === "pendiente" ? "Pendiente" : ""))}</span>
    </div>`).join("")}</div>`;
}

function lista(items, vacio, fn) {
  if (!items || !items.length) return `<p class="vacio">${vacio}</p>`;
  return `<ul>${items.map(fn).join("")}</ul>`;
}

function pintarAvisos(t) {
  const motivos = (t.motivos_integridad || []).map(m => `<li class="integridad">Integridad: ${h(m)}</li>`);
  const avisos = (t.avisos || []).map(a => `<li>${h(a)}</li>`);
  if (!motivos.length && !avisos.length) return "";
  return `<ul class="lista-avisos">${motivos.join("")}${avisos.join("")}</ul>`;
}

function pintarRevisionHumana(t) {
  return `<div class="bloque separado"><h4>Revisión humana</h4>
    <p class="nota">Esta petición se marcó como de alto impacto: la respuesta necesita tu aprobación.</p>
    <textarea data-nota-revision="${h(t.id)}" rows="2" placeholder="Nota opcional"></textarea>
    <div class="acciones">
      <button type="button" class="primario" data-revision="aprobar" data-tarea="${h(t.id)}">Aprobar</button>
      <button type="button" class="peligro" data-revision="rechazar" data-tarea="${h(t.id)}">Rechazar</button>
    </div></div>`;
}

function pintarPropuestas(exp) {
  const grupos = {};
  for (const p of exp.propuestas) (grupos[p.etiqueta] = grupos[p.etiqueta] || []).push(p);
  const etiquetas = Object.keys(grupos).sort();
  if (!etiquetas.length) return '<p class="vacio">Todavía no hay respuestas.</p>';
  return `<div class="propuestas">${etiquetas.map(e => {
    const [original, ...versiones] = grupos[e];
    const fallo = original.estado !== "ok";
    return `<article class="propuesta ${fallo ? "fallo" : ""}">
      <header><span class="etiqueta">${h(e)}</span>
        <span class="meta">${original.modelo ? h(original.modelo) + " · " : ""}${original.latencia_ms ? (original.latencia_ms / 1000).toFixed(1) + " s · " : ""}${usd(original.coste_usd)}</span>
        ${chipEstado(original.estado)}</header>
      ${fallo ? `<p class="error">${h(original.error || "Sin respuesta")}</p>` : `<div class="md">${md(original.texto)}</div>`}
      ${versiones.map(v => `<div class="version">
        <div class="solicitud"><strong>Versión ${v.version}</strong> · la jueza pidió: ${h(v.solicitud_correccion)}</div>
        ${v.estado === "ok" ? `<div class="md">${md(v.texto)}</div>` : `<p class="error">${h(v.error || "Sin respuesta")}</p>`}
      </div>`).join("")}
      <p class="nota mono">congelada ${fecha(original.congelada_en)} · hash ${h((original.hash_respuesta || "").slice(0, 12))}</p>
    </article>`;
  }).join("")}</div>`;
}

function pintarEvaluacion(exp) {
  const evs = exp.evaluaciones || [];
  if (!evs.length) return '<p class="vacio">Sin evaluación cruzada todavía.</p>';
  const porProp = {};
  for (const e of evs) (porProp[e.propuesta] = porProp[e.propuesta] || []).push(e);
  const resumen = Object.keys(porProp).sort().map(p => {
    const validas = porProp[p].filter(e => !e.abstencion && e.puntuacion_total !== null);
    const media = validas.length ? validas.reduce((a, e) => a + e.puntuacion_total, 0) / validas.length : null;
    const senales = porProp[p].filter(e => e.senala_error).length;
    return `<tr><td class="mono">${h(p)}</td><td class="num">${num(media)}</td>
      <td>${media !== null ? `<meter min="0" max="10" low="5" high="7.5" optimum="10" value="${media}"></meter>` : ""}</td>
      <td class="num">${validas.length}</td><td class="num">${senales}</td></tr>`;
  }).join("");
  const criterios = ["exactitud", "razonamiento", "cumplimiento", "evidencias", "claridad"];
  const filas = evs.slice().sort((a, b) => (a.propuesta + a.etiqueta_evaluadora).localeCompare(b.propuesta + b.etiqueta_evaluadora)).map(e => {
    const p = e.puntuaciones || {};
    const errores = Array.isArray(e.errores_senalados) ? e.errores_senalados : [];
    return `<tr><td class="mono">${h(e.propuesta)}</td>
      <td><span class="mono">${h(e.etiqueta_evaluadora)}</span>${e.evaluadora ? `<div class="justif">${h(e.evaluadora)}</div>` : ""}</td>
      ${e.abstencion ? `<td colspan="${criterios.length + 1}"><em>Abstención</em> ${h(e.conflicto || "")}</td>` :
        criterios.map(c => `<td class="num">${num(p[c], 0)}</td>`).join("") + `<td class="num"><strong>${num(e.puntuacion_total)}</strong></td>`}
      <td>${h(e.justificacion || "")}
        ${errores.map(x => `<div class="${x.verificable ? "senal" : "duda"}">${x.verificable ? "Error señalado" : "Duda"} (${h(x.categoria)}): ${h(x.problema)}</div>`).join("")}
        ${e.calidad_jueza !== null && e.calidad_jueza !== undefined ? `<div class="justif">Valoración de la jueza a esta evaluadora: ${num(e.calidad_jueza, 1)}/10</div>` : ""}
      </td></tr>`;
  }).join("");
  return `<p class="nota">Cada evaluadora puntúa las propuestas de las demás (nunca la suya) sin saber quién las escribió. Rúbrica: exactitud 35 %, razonamiento 25 %, cumplimiento 20 %, evidencias 15 %, claridad 5 %.</p>
    <div class="tabla-scroll"><table><thead><tr><th>Propuesta</th><th class="num">Media</th><th></th><th class="num">Evaluaciones</th><th class="num">Señalan error</th></tr></thead><tbody>${resumen}</tbody></table></div>
    <h3 class="separado">Detalle</h3>
    <div class="tabla-scroll"><table><thead><tr><th>Prop.</th><th>Evaluadora</th>${criterios.map(c => `<th class="num">${c.slice(0, 5)}.</th>`).join("")}<th class="num">Total</th><th>Justificación y señales</th></tr></thead><tbody>${filas}</tbody></table></div>`;
}

function pintarJueza(exp) {
  const revs = exp.revisiones || [];
  if (!revs.length) return '<p class="vacio">La jueza todavía no ha intervenido.</p>';
  return revs.map(r => {
    const c = r.contenido || {};
    let cuerpo = "";
    if (!r.valida) cuerpo = `<p class="error">Sin decisión válida: ${h(c.motivo || "")}</p>`;
    else if (r.accion === "solicitar_correcciones") cuerpo = lista(c.solicitudes, "", s => `<li><strong>${h(s.propuesta)}</strong>: ${h(s.peticion)}</li>`);
    else if (typeof c === "object") {
      const calidad = Object.entries(c.calidad_evaluadoras || {}).map(([k, v]) => `${h(k)}: ${num(v, 1)}`).join(" · ");
      cuerpo = `<p>Resolución con confianza ${pct(c.confianza)}. ${calidad ? "Valoración de las evaluadoras: " + calidad : ""}</p>`;
    }
    return `<div class="bloque"><h4>Ronda ${r.ronda} · ${h(r.jueza)} · ${h(r.accion.replace(/_/g, " "))}</h4>${cuerpo}
      <details class="json"><summary>Decisión completa (JSON)</summary><pre>${h(JSON.stringify(c, null, 2))}</pre></details></div>`;
  }).join("<hr>");
}

function pintarTrazabilidad(exp) {
  const t = exp.tarea;
  const traza = (t.resolucion || {}).trazabilidad || {};
  const llamadas = (exp.llamadas || []).map(l => `<tr><td>${h(l.rol)}</td><td class="num">${l.n}</td><td class="num">${l.ok}</td>
    <td class="num">${Math.round(l.latencia || 0)} ms</td><td class="num">${usd(l.coste)}</td></tr>`).join("");
  const props = Object.entries(traza.propuestas || {}).map(([e, p]) => `<tr><td class="mono">${h(e)}</td><td>${h(p.modelo_id)}</td>
    <td class="mono">${h(p.propuesta_id)}</td><td class="num">${p.version_final}</td></tr>`).join("");
  const deterministas = (traza.comprobaciones_deterministas || []).map(d => `<li><strong>${h(d.propuesta)}</strong>: ${h(d.veredicto)} — ${h(d.detalle)}</li>`).join("");
  const rev = traza.revision_conclusion;
  const chk = traza.comprobacion_conclusion;
  let conclusion = "";
  if (rev && rev.antes) {
    conclusion = `<li><strong>Conclusión de la jueza</strong>: no coincidía — ${h(rev.antes.detalle)}. La jueza la revisó; `
      + (rev.despues && rev.despues.veredicto === "correcta" ? "ahora coincide.</li>"
         : rev.despues ? `sigue sin coincidir — ${h(rev.despues.detalle)}</li>` : "no se puede comprobar la nueva.</li>");
  } else if (chk) {
    conclusion = `<li><strong>Conclusión de la jueza</strong>: ${h(chk.veredicto)} — ${h(chk.detalle)}</li>`;
  }
  const ajuste = (t.resolucion || {}).ajuste_confianza;
  const lineaAjuste = ajuste ? `<li><strong>Confianza</strong>: de ${Math.round(ajuste.original * 100)} % a ${Math.round(ajuste.final * 100)} % — ${h(ajuste.motivo)}</li>` : "";
  const comprobaciones = deterministas + conclusion + lineaAjuste;
  return `<dl class="datos">
      <dt>Tarea</dt><dd class="mono">${h(t.id)}</dd>
      <dt>Hash de la petición</dt><dd class="mono">${h(t.hash_peticion)}</dd>
      <dt>Creada / terminada</dt><dd>${fecha(t.creada_en)} / ${fecha(t.terminada_en)}</dd>
      <dt>Elección vigente</dt><dd class="mono">${h(t.eleccion_id || "—")}</dd>
      <dt>Jueza</dt><dd>${h(t.jueza || "—")}</dd>
      <dt>Rúbrica / reglas</dt><dd>${h(traza.version_rubrica || "—")} · ${h(traza.version_reglas_eleccion || "—")}</dd>
      <dt>Rondas de corrección</dt><dd>${traza.rondas_correccion ?? "—"}</dd>
      <dt>Retención</dt><dd>${t.retencion_dias} días (hasta ${fecha(t.expira_en)})</dd>
      <dt>Presupuesto</dt><dd>${usd(t.presupuesto_usd)} · gastado ${usd(exp.coste_usd)}</dd>
    </dl>
    ${props ? `<h3>Autoría (se revela al terminar)</h3><div class="tabla-scroll"><table><thead><tr><th>Etiqueta</th><th>Modelo</th><th>Propuesta</th><th class="num">Versión final</th></tr></thead><tbody>${props}</tbody></table></div>` : ""}
    ${comprobaciones ? `<h3>Comprobaciones automáticas</h3><ul>${comprobaciones}</ul>` : ""}
    <h3>Llamadas a modelos</h3>
    <div class="tabla-scroll"><table><thead><tr><th>Papel</th><th class="num">Llamadas</th><th class="num">Correctas</th><th class="num">Latencia media</th><th class="num">Coste</th></tr></thead><tbody>${llamadas}</tbody></table></div>
    <details class="json"><summary>Resolución completa (JSON)</summary><pre>${h(JSON.stringify(t.resolucion, null, 2))}</pre></details>`;
}

/* ------------------------------------------------------------ modelos */
function metrica(nombre, valor) { return `<div><span>${nombre}</span><span>${valor}</span></div>`; }

async function cargarModelos() {
  const cont = $("#contenido-modelos");
  cont.innerHTML = '<p class="cargando">Cargando…</p>';
  try {
    const r = await api("/api/modelos");
    const tarjeta = m => {
      const p = m.perfil || {};
      const tr = p.como_trabajadora || {}, ev = p.como_evaluadora || {}, ju = p.como_jueza || {}, te = p.tecnico || {};
      let acciones = "";
      if (m.disponible || m.estado !== "activo") {
        if (m.estado === "activo") acciones += `<button type="button" class="secundario" data-estado-modelo="deshabilitado" data-modelo="${h(m.id)}">Deshabilitar</button>`;
        if (m.estado === "deshabilitado" || m.estado === "requiere_revision_humana") acciones += `<button type="button" class="secundario" data-estado-modelo="activo" data-modelo="${h(m.id)}">Reactivar</button>`;
        if (m.estado === "en_recuperacion") acciones += `<button type="button" class="secundario" data-recuperar="${h(m.id)}">Lanzar recuperación</button>` +
          `<button type="button" class="secundario" data-estado-modelo="activo" data-modelo="${h(m.id)}" title="Decisión humana: anula la recuperación pendiente">Reactivar sin recuperación</button>`;
      }
      return `<article class="tarjeta modelo ${m.disponible ? "" : "no-disponible"}">
        <div class="cab"><div><h3>${h(m.nombre)}</h3><small>${h(m.proveedor)} · ${h(m.modelo_api)}</small></div>
          <div>${chipEstado(m.estado)}</div></div>
        <div>${m.disponible ? chip("Disponible", "ok") : chip(h(m.motivo_disponibilidad), "")}
          ${m.privado ? chip("Privado") : ""} ${m.es_demo ? chip("Simulado", "aviso") : ""} ${m.familia ? chip("Familia: " + h(m.familia)) : ""} ${m.origen ? chip(h(m.origen)) : ""}</div>
        ${m.nota ? `<p class="nota">${h(m.nota)}</p>` : ""}
        ${m.estado_nota && m.estado !== "activo" ? `<p class="nota">${h(m.estado_nota)}</p>` : ""}
        ${m.perfil ? `<div class="metricas">
          ${metrica("Propuestas", tr.propuestas)}${metrica("Errores confirmados", tr.errores_confirmados)}
          ${metrica("Nota media recibida", num(tr.nota_media_recibida))}${metrica("Tasa de error", pct(tr.tasa_error))}
          ${metrica("Detección de errores", pct(ev.deteccion))}${metrica("Precisión", pct(ev.precision))}
          ${metrica("Falsos positivos", ev.falsos_positivos ?? "—")}${metrica("Justificación", pct(ev.justificacion))}
          ${metrica("Mandatos como jueza", ju.mandatos)}${metrica("Resoluciones", ju.resoluciones)}
          ${metrica("Latencia media", te.latencia_media_ms ? te.latencia_media_ms + " ms" : "—")}${metrica("Coste total", usd(te.coste_total_usd))}
          ${metrica("Lecciones activas", p.lecciones_activas)}${metrica("Casos medidos (14 días)", ev.casos)}
        </div>` : ""}
        ${acciones ? `<div class="acciones">${acciones}</div>` : ""}
      </article>`;
    };
    const disp = r.modelos.filter(m => m.disponible || m.estado !== "activo");
    const resto = r.modelos.filter(m => !(m.disponible || m.estado !== "activo"));
    cont.innerHTML = `<div class="titulo-seccion"><h2>Catálogo de modelos</h2>
        <button type="button" class="secundario" data-detectar>Detectar modelos locales (Ollama)</button></div>
      <p class="nota">Un modelo está disponible si está habilitado en <code>config/modelos.json</code> y su proveedor tiene clave en <code>.env</code>.
      Las métricas de evaluadora son las que se usan en la elección de la jueza.</p>
      <div class="rejilla-modelos">${disp.map(tarjeta).join("") || '<p class="vacio">Ninguno disponible.</p>'}</div>
      ${resto.length ? `<details class="tarjeta"><summary>No disponibles (${resto.length})</summary><div class="rejilla-modelos separado">${resto.map(tarjeta).join("")}</div></details>` : ""}`;
  } catch (err) { cont.innerHTML = `<p class="error">${h(err.message)}</p>`; }
}

/* ------------------------------------------------------------ elecciones */
async function cargarElecciones() {
  const cont = $("#contenido-elecciones");
  cont.innerHTML = '<p class="cargando">Cargando…</p>';
  try {
    const r = await api("/api/elecciones");
    const v = r.vigente;
    const reglas = r.reglas;
    const filaReglas = Object.entries({
      "Versión": reglas.version_reglas, "Periodicidad": reglas.periodicidad,
      "Ponderación": `métricas ${pct(reglas.peso_metricas)} · votos ${pct(reglas.peso_votos)}`,
      "Métricas": Object.entries(reglas.pesos_metricas).map(([k, w]) => `${NOMBRES_METRICAS[k] || k} ${pct(w)}`).join(" · "),
      "Calibración mínima": reglas.calibracion_minima, "Mandatos consecutivos máx.": reglas.max_mandatos_consecutivos,
      "Electorado": reglas.electorado, "Voto": reglas.voto, "Desempate": reglas.desempate, "Suplente": reglas.suplente,
      "Sin datos": reglas.metricas_sin_datos,
    }).map(([k, x]) => `<dt>${h(k)}</dt><dd>${h(x)}</dd>`).join("");
    const elecciones = r.elecciones.map((e, i) => {
      const por = (e.puntuaciones || {}).por_modelo || {};
      const filas = (e.candidatas || []).map(mid => {
        const m = (e.metricas || {})[mid] || {};
        const p = por[mid] || {};
        const eleg = (e.elegibilidad || {})[mid] || {};
        return `<tr><td>${h(e.nombres[mid] || mid)}${mid === e.jueza_id ? " " + chip("Jueza", "ok") : mid === e.suplente_id ? " " + chip("Suplente", "acento") : ""}
            ${eleg.nueva ? chip("Nueva") : ""}${eleg.motivos && eleg.motivos.length ? `<div class="justif">${h(eleg.motivos.join("; "))}</div>` : ""}</td>
          <td class="num">${num(m.calibracion)}</td><td class="num">${num(m.deteccion)}</td><td class="num">${num(m.precision)}</td>
          <td class="num">${num(m.justificacion)}</td><td class="num">${num(m.consistencia)}</td><td class="num">${num(m.imparcialidad)}</td>
          <td class="num">${num(p.objetiva, 3)}</td><td class="num">${num(p.votos, 3)}</td><td class="num"><strong>${num(p.final, 3)}</strong></td>
          <td class="num">${p.puesto ?? "—"}</td></tr>`;
      }).join("");
      const votos = (e.votos || []).map(x => `<tr><td>${h(x.votante)}</td>
        <td>${x.abstencion ? "<em>Abstención</em>" : x.valido ? h((x.ranking_nombres || []).join(" › ")) : "<em>Voto nulo</em>"}</td>
        <td>${h(x.justificacion || "")}</td></tr>`).join("");
      return `<details class="tarjeta eleccion" ${i === 0 ? "open" : ""}>
        <summary><div class="resumen-eleccion"><div><strong>${h(e.periodo)}</strong> · ${h(e.tipo)} · ${fecha(e.creada_en)}</div>
          <div>${e.jueza ? chip("Jueza: <strong>" + h(e.jueza) + "</strong>", "ok") : chip("Sin jueza", "error")}
          ${e.suplente ? chip("Suplente: " + h(e.suplente)) : ""} ${e.margen !== null ? chip("Margen " + num(e.margen, 3)) : ""}
          ${e.participacion !== null ? chip("Participación " + pct(e.participacion)) : ""}</div></div></summary>
        ${e.motivo ? `<p class="nota">Motivo: ${h(e.motivo)}</p>` : ""}
        ${e.desempate ? `<p class="nota"><strong>Desempate:</strong> ${h(e.desempate)}</p>` : ""}
        ${(e.puntuaciones || {}).nota ? `<p class="nota">${h(e.puntuaciones.nota)}</p>` : ""}
        <div class="tabla-scroll"><table><thead><tr><th>Candidata</th><th class="num">Calibr.</th><th class="num">Detec.</th><th class="num">Precis.</th>
          <th class="num">Justif.</th><th class="num">Consist.</th><th class="num">Imparc.</th><th class="num">Métricas</th><th class="num">Votos</th><th class="num">Final</th><th class="num">Puesto</th></tr></thead>
          <tbody>${filas}</tbody></table></div>
        ${votos ? `<h3>Votos</h3><div class="tabla-scroll"><table><thead><tr><th>Votante</th><th>Orden</th><th>Justificación</th></tr></thead><tbody>${votos}</tbody></table></div>` : ""}
        ${(e.conflictos || []).length ? `<p class="nota">Conflictos declarados: ${e.conflictos.length} (ninguna candidata puede votarse a sí misma).</p>` : ""}
      </details>`;
    }).join("");
    cont.innerHTML = `<div class="tarjeta"><div class="titulo-seccion"><h2>Jueza del periodo ${h(r.periodo_actual)}</h2>
        <button type="button" class="secundario" data-extraordinaria>Convocar elección extraordinaria</button></div>
        ${v ? `<div class="jueza-actual"><div><div class="nota">Jueza</div><div class="nombre">${h(v.jueza)}</div></div>
          <div><div class="nota">Suplente</div><div>${h(v.suplente || "—")}</div></div></div>`
            : '<p class="vacio">Todavía no se ha celebrado la elección de este periodo (se celebra sola al llegar la primera petición).</p>'}
        <p class="nota">Ninguna jueza lo es para siempre: el papel rota cada día y se asigna por cómo evalúa el trabajo de las demás, no por cómo responde.</p></div>
      <div class="tarjeta"><h2>Reglas publicadas</h2><dl class="datos">${filaReglas}</dl></div>
      <h2>Historial de elecciones</h2>${elecciones || '<p class="vacio">Sin elecciones todavía.</p>'}`;
  } catch (err) { cont.innerHTML = `<p class="error">${h(err.message)}</p>`; }
}

/* ------------------------------------------------------------ aprendizaje */
async function cargarAprendizaje() {
  const cont = $("#contenido-aprendizaje");
  cont.innerHTML = '<p class="cargando">Cargando…</p>';
  try {
    const r = await api("/api/aprendizaje");
    const recs = r.recuperaciones.map(x => `<details class="tarjeta eleccion" ${x.estado !== "superada" ? "open" : ""}>
      <summary><div class="resumen-eleccion"><div><strong>${h(x.modelo)}</strong> · intento ${x.intento} · ${fecha(x.creada_en)}</div>
        <div>${chipEstado(x.estado === "en_curso" ? "en_curso_rec" : x.estado)} ${x.puntuacion !== null ? chip("Nota " + pct(x.puntuacion)) : ""} ${x.jueza ? chip("Jueza: " + h(x.jueza)) : ""}</div></div></summary>
      ${x.nota ? `<p class="nota">${h(x.nota)}</p>` : ""}
      ${x.explicacion ? `<div class="bloque"><h4>Causa y corrección</h4><p>${h(x.explicacion)}</p></div>` : ""}
      ${x.leccion ? `<div class="bloque"><h4>Lección</h4><p>${h(x.leccion)}</p></div>` : ""}
      ${(x.pruebas || []).length ? `<div class="tabla-scroll"><table><thead><tr><th>#</th><th>Ejercicio</th><th>Criterio</th><th>Respuesta</th><th>Resultado</th></tr></thead><tbody>
        ${x.pruebas.map(p => `<tr><td>${p.numero}</td><td>${h(p.enunciado)}</td><td>${h(p.criterio)}</td>
          <td><details><summary>ver</summary><div class="md">${md(p.respuesta)}</div></details></td>
          <td>${p.aprobada ? chip("Aprobada", "ok") : chip("Suspendida", "error")}<div class="justif">${h(p.justificacion || "")}</div></td></tr>`).join("")}
        </tbody></table></div>` : ""}
    </details>`).join("");
    const errores = r.errores.map(c => `<tr><td>${fecha(c.creado_en)}</td><td>${h(c.modelo)}</td><td>${chipEstado(c.estado)}</td>
      <td>${h(c.categoria)}</td><td>${h(c.origen)}</td>
      <td>${h(c.descripcion || "")}${c.evidencia ? `<div class="justif">Evidencia: ${h(c.evidencia)}</div>` : ""}${c.nota ? `<div class="justif">${h(c.nota)}</div>` : ""}</td>
      <td>${c.tarea_id ? `<a href="#${h(c.tarea_id)}" data-abrir-tarea="${h(c.tarea_id)}" class="mono">${h(c.tarea_id)}</a>` : ""}</td>
      <td><details><summary>Revisar</summary>
        <textarea rows="2" data-texto-error="${h(c.id)}" placeholder="${c.estado === "confirmado" ? "Motivo" : "Evidencia"}"></textarea>
        <div class="acciones">${c.estado !== "confirmado" ? `<button type="button" class="secundario" data-error-accion="confirmar" data-error="${h(c.id)}">Confirmar</button>` : ""}
        ${c.estado !== "descartado" ? `<button type="button" class="peligro" data-error-accion="descartar" data-error="${h(c.id)}">Descartar</button>` : ""}</div></details></td></tr>`).join("");
    const lecciones = r.lecciones.map(l => `<tr><td>${fecha(l.creada_en)}</td><td>${h(l.modelo)}</td><td>${h(l.texto)}</td>
      <td>${l.recuperacion_id ? "Recuperación" : "Error confirmado"}</td><td>${l.activa ? chip("Activa", "ok") : chip("Inactiva")}</td></tr>`).join("");
    cont.innerHTML = `<div class="tarjeta"><h2>Cómo aprende SARA</h2>
        <p>Solo cuenta como error lo que se puede comprobar: una evaluadora puede señalarlo, pero hace falta que la jueza lo confirme con evidencia
        y que otra fuente independiente lo corrobore (otra evaluadora o una comprobación automática). Regla: <strong>${h(r.regla)}</strong>,
        supervisada por la jueza, con ejercicios nuevos de la misma competencia. Con modelos de API, aprender significa ajustar instrucciones y
        lecciones: SARA no cambia los pesos de ningún modelo.</p></div>
      <h2>Recuperaciones</h2>${recs || '<p class="vacio">Ningún modelo ha necesitado recuperación.</p>'}
      <div class="tarjeta"><h2>Casos de error</h2>${errores ? `<div class="tabla-scroll"><table><thead><tr><th>Fecha</th><th>Modelo</th><th>Estado</th><th>Categoría</th><th>Origen</th><th>Descripción</th><th>Tarea</th><th>Revisión humana</th></tr></thead><tbody>${errores}</tbody></table></div>` : '<p class="vacio">Sin errores registrados.</p>'}</div>
      <div class="tarjeta"><h2>Lecciones</h2>${lecciones ? `<div class="tabla-scroll"><table><thead><tr><th>Fecha</th><th>Modelo</th><th>Lección</th><th>Origen</th><th>Estado</th></tr></thead><tbody>${lecciones}</tbody></table></div>` : '<p class="vacio">Sin lecciones todavía.</p>'}</div>`;
  } catch (err) { cont.innerHTML = `<p class="error">${h(err.message)}</p>`; }
}

/* ------------------------------------------------------------ sistema */
async function cargarSistema() {
  const cont = $("#contenido-sistema");
  cont.innerHTML = '<p class="cargando">Cargando…</p>';
  try {
    const [m, a, cfg] = await Promise.all([api("/api/metricas"), api("/api/auditoria?limite=150"), api("/api/config")]);
    const c = m.costes;
    const tareas = Object.entries(m.tareas_por_estado).map(([k, n]) => chipEstado(k) + ` <strong>${n}</strong>`).join(" &nbsp; ");
    const llamadas = m.llamadas_por_modelo.map(l => `<tr><td>${h(l.modelo_id)}</td><td>${h(l.proveedor)}</td><td class="num">${l.n}</td>
      <td class="num">${l.fallos}</td><td class="num">${l.latencia} ms</td><td class="num">${usd(l.coste)}</td></tr>`).join("");
    const auditoria = a.entradas.map(e => `<tr><td class="num mono">${e.seq}</td><td>${fecha(e.ts)}</td><td class="sin-corte">${h(e.actor)}</td>
      <td>${h(e.accion.replace(/_/g, " "))}</td><td class="mono">${h(e.objeto || "")}</td>
      <td class="mono partir">${h(recortar(JSON.stringify(e.detalle), 220))}</td></tr>`).join("");
    cont.innerHTML = `<div class="columnas">
        <div class="tarjeta"><h2>Costes</h2><dl class="datos">
          <dt>Gasto de hoy</dt><dd>${usd(c.gasto_hoy_usd)} de ${usd(c.presupuesto_diario_usd)}
            <meter min="0" max="1" high="0.8" value="${Math.min(1, c.uso_presupuesto_diario || 0)}"></meter></dd>
          <dt>Presupuesto por tarea</dt><dd>${usd(c.presupuesto_tarea_usd)}</dd>
          ${Object.entries(c.por_proveedor).map(([p, x]) => `<dt>${h(p)}</dt><dd>${usd(x)}</dd>`).join("")}
        </dl></div>
        <div class="tarjeta"><h2>Tareas</h2><p>${tareas || '<span class="vacio">Ninguna.</span>'}</p>
          <p class="nota">Métricas en formato Prometheus en <code>/metrics</code>.</p></div>
      </div>
      <div class="tarjeta"><h2>Llamadas por modelo</h2><div class="tabla-scroll"><table><thead><tr><th>Modelo</th><th>Proveedor</th><th class="num">Llamadas</th><th class="num">Fallos</th><th class="num">Latencia media</th><th class="num">Coste</th></tr></thead><tbody>${llamadas}</tbody></table></div></div>
      <div class="tarjeta"><div class="titulo-seccion"><h2>Auditoría</h2>
        <div><span id="resultado-verificacion"></span> <button type="button" class="secundario" data-verificar>Verificar la cadena</button></div></div>
        <p class="nota">Registro encadenado e inmutable: cada entrada guarda el hash de la anterior. Solo contiene identificadores, nunca el contenido de las peticiones.</p>
        <div class="tabla-scroll"><table><thead><tr><th class="num">#</th><th>Fecha</th><th>Actor</th><th>Acción</th><th>Objeto</th><th>Detalle</th></tr></thead><tbody>${auditoria}</tbody></table></div></div>
      <details class="tarjeta json"><summary>Configuración efectiva (sin secretos)</summary><pre>${h(JSON.stringify(cfg, null, 2))}</pre></details>`;
  } catch (err) { cont.innerHTML = `<p class="error">${h(err.message)}</p>`; }
}


/* ------------------------------------------------------------ modo agente */
const MODOS_AGENTE = { preguntar: "te pregunta antes de cada cambio", ficheros: "ficheros sin preguntar, el resto con permiso",
                       autonomo: "modo autónomo" };
const ESTADO_PASO = {
  ejecutada: ["Hecho", "ok"], fallida: ["Falló", "error"], pendiente: ["Espera tu decisión", "aviso"],
  aprobada: ["Aprobado", "acento"], ejecutando: ["En marcha", "acento"], descartada: ["No aprobado", ""],
  bloqueada: ["Bloqueado por seguridad", "error"], invalida: ["No válido", "aviso"],
  rechazada: ["Rechazado por la jueza", "aviso"], respondida: ["Respondido", "ok"], final: ["Terminado", "ok"],
};
const AVISO_ADMIN = {
  uac: "Al aprobar, Windows te mostrará su ventana de permisos («¿Quieres permitir que esta aplicación haga cambios?», " +
       "de Windows PowerShell): pulsa «Sí» para que se ejecute.",
  sudo: "Se ejecutará con sudo, sin pedir contraseña.",
  pkexec: "Al aprobar, el sistema te pedirá tu contraseña.",
  macos: "Al aprobar, macOS te pedirá tu contraseña.",
  ya: "SARA ya se está ejecutando como administrador.",
};

function agenteActivo() { return Estado.agenteDisponible && !!Estado.agente.activo; }

async function prepararAgente(e) {
  Estado.agenteDisponible = !!(e && e.agente && e.agente.disponible);
  if (Estado.agenteDisponible && !Estado.entornoAgente) {
    try { Estado.entornoAgente = await api("/api/agente/entorno"); } catch (err) { Estado.entornoAgente = null; }
  }
  pintarCompositorAgente();
}

function pintarCompositorAgente() {
  const b = $("#boton-agente"), barra = $("#barra-agente");
  if (!b || !barra) return;
  b.hidden = !Estado.agenteDisponible;
  const activo = agenteActivo();
  b.setAttribute("aria-pressed", String(activo));
  b.classList.toggle("activo", activo);
  barra.hidden = !activo;
  const ent = Estado.entornoAgente || {};
  const carpeta = $("#agente-carpeta");
  if (!carpeta.value) carpeta.value = Estado.agente.carpeta || ent.carpeta_defecto || "";
  carpeta.placeholder = ent.carpeta_defecto || "";
  $("#agente-modo").value = Estado.agente.modo || ent.modo_defecto || "preguntar";
  const titulo = $("#inicio h1"), sub = $("#inicio .subtitulo");
  if (titulo && !titulo.dataset.original) { titulo.dataset.original = titulo.textContent; sub.dataset.original = sub.textContent; }
  if (titulo) {
    titulo.textContent = activo ? "¿Qué hago en tu equipo?" : titulo.dataset.original;
    sub.textContent = activo ? "Varias IA proponen cada paso, una jueza elige el mejor y tú apruebas lo que vaya a cambiar en tu equipo."
      : sub.dataset.original;
  }
  const ejemplos = $("#ejemplos");
  if (ejemplos) ejemplos.hidden = activo;
  actualizarOpciones();
  actualizarBotonEnviar();
}

function alternarAgente() {
  Estado.agente.activo = !Estado.agente.activo;
  Estado.agente.carpeta = $("#agente-carpeta").value.trim() || Estado.agente.carpeta;
  guardarAgente();
  pintarCompositorAgente();
  if (Estado.agente.activo) $("#peticion").focus();
}

function agenteCab(exp) {
  const t = exp.tarea, conf = (exp.agente || {}).config || {};
  const n = (t.trabajadoras_nombres || []).length;
  const quienes = n === 1 ? "1 IA propone" : `${n} IA proponen`;
  return `<p class="agente-cab">En <code>${h(conf.carpeta || "")}</code> · ${n ? quienes + " cada paso" : "eligiendo las IA"}` +
    `${t.jueza ? ` · jueza ${h(t.jueza)}` : ""} · ${h(MODOS_AGENTE[conf.modo] || conf.modo || "")}</p>`;
}

function porQue(p) {
  if (p.herramienta === "rechazo") {
    return `La jueza${p.jueza ? ", " + h(p.jueza) + "," : ""} rechazó todas las propuestas` +
      (p.motivo ? ": " + h(p.motivo.replace(/[.\s]+$/, "")) + "." : ".");
  }
  const elegida = (p.propuestas || []).find(q => q.etiqueta === p.elegida);
  const partes = [];
  if (elegida && elegida.pensamiento) partes.push(h(elegida.pensamiento.replace(/[.\s]+$/, "")) + ".");
  if (p.via === "consenso") partes.push("Las IA coincidieron.");
  else if (p.via === "jueza") partes.push(`Lo eligió la jueza${p.jueza ? ", " + h(p.jueza) : ""}${p.motivo ? ": " + h(p.motivo.replace(/[.\s]+$/, "")) + "." : "."}`);
  else if (p.via === "unica") partes.push("Solo una IA dio una propuesta válida.");
  else if (p.via === "mayoria") partes.push("Elegido por mayoría.");
  return partes.join(" ");
}

function detalleAccion(p) {
  const a = p.argumentos || {};
  switch (p.herramienta) {
    case "ejecutar": {
      const pre = `<pre class="comando">${h(a.comando || "")}</pre>`;
      if (!a.administrador || p.estado !== "pendiente") return pre;
      const metodo = ((Estado.entornoAgente || {}).entorno || {}).elevacion;
      const aviso = AVISO_ADMIN[metodo] || "En este equipo SARA no puede pedir permisos de administrador: la orden fallará.";
      return pre + `<p class="aviso-admin">${ICONOS.aviso}<span><strong>Con permisos de administrador.</strong> ${h(aviso)}</span></p>`;
    }
    case "editar": return `<div class="cambio"><div><span>Quita</span><pre>${h(a.buscar || "")}</pre></div>` +
      `<div><span>Pone</span><pre>${h(a.reemplazar || "")}</pre></div></div>`;
    case "escribir": case "crear_documento":
      return `<details class="paso-resultado" open><summary>Contenido (${(a.contenido || "").length} caracteres)</summary>` +
        `<pre>${h(a.contenido || "")}</pre></details>`;
    case "crear_hoja": {
      const filas = (a.filas || []).slice(0, 6);
      return `<div class="tabla-desplazable"><table class="tabla-mini">${filas.map((f, i) => `<tr>${(f || []).map(c =>
        i ? `<td>${h(c)}</td>` : `<th>${h(c)}</th>`).join("")}</tr>`).join("")}</table></div>` +
        ((a.filas || []).length > 6 ? `<p class="nota">… y ${(a.filas || []).length - 6} filas más.</p>` : "");
    }
    case "borrar": return `<p class="nota">Se borrará <code>${h(a.ruta || "")}</code>${a._es_carpeta ? " con todo su contenido" : ""}.</p>`;
    case "abrir": return `<p class="nota">Se abrirá <code>${h(a.objetivo || "")}</code> con su programa.</p>`;
    case "web": return `<p class="nota">${a.guardar_en ? `Descargará <code>${h(a.url)}</code> en <code>${h(a.guardar_en)}</code>.`
      : `Consultará <code>${h(a.url)}</code>: la dirección es larga y podría llevar datos fuera.`}</p>`;
    default: return "";
  }
}

function pintarPendiente(p, tid) {
  const ids = `data-tarea="${h(tid)}" data-paso="${h(p.id)}"`;
  if (p.herramienta === "preguntar") {
    return `<div class="agente-pendiente pregunta">
      <p class="pendiente-titulo">${h((p.argumentos || {}).pregunta || "")}</p>
      <textarea class="normal" rows="2" data-respuesta-paso="${h(p.id)}" placeholder="Tu respuesta"></textarea>
      <div class="arreglo-botones"><button type="button" class="primario pequeno" data-ag="responder" ${ids}>Responder</button>
        <button type="button" class="secundario pequeno" data-ag="detener" ${ids}>Terminar aquí</button></div>
    </div>`;
  }
  const admin = p.herramienta === "ejecutar" && (p.argumentos || {}).administrador;
  return `<div class="agente-pendiente${admin ? " admin" : ""}">
    <p class="pendiente-titulo">${admin ? "SARA quiere ejecutar esto como administrador. ¿Lo apruebas?" : "SARA quiere hacer esto en tu equipo. ¿Lo apruebas?"}</p>
    ${detalleAccion(p)}
    <div class="arreglo-botones">
      <button type="button" class="primario pequeno" data-ag="aprobar" ${ids}>Aprobar</button>
      <button type="button" class="secundario pequeno" data-ag="todo" ${ids} title="Aprueba esto y lo que quede de esta tarea sin volver a preguntar (salvo órdenes como administrador y borrar carpetas)">Aprobar todo lo que queda</button>
      <button type="button" class="peligro pequeno" data-ag="no" ${ids}>No aprobar</button>
    </div>
  </div>`;
}

function filaPaso(p, tid, conPropuestas) {
  const [nombre, clase] = ESTADO_PASO[p.estado] || [p.estado, ""];
  const pq = porQue(p);
  let extra = "";
  const rechazo = p.herramienta === "rechazo";
  if (p.estado === "pendiente") extra = pintarPendiente(p, tid);
  else if (p.resultado && p.herramienta !== "terminar" && !rechazo) {
    extra = `<details class="paso-resultado"><summary>${p.estado === "respondida" ? "Tu respuesta" : "Ver resultado"}</summary><pre>${h(recortar(p.resultado, 6000))}</pre></details>`;
  }
  if ((conPropuestas || rechazo) && (p.propuestas || []).length > 1) {
    extra += `<ul class="propuestas-paso">${p.propuestas.map(q => `<li><strong>${h(q.etiqueta)}</strong>${q.modelo ? ` (${h(q.modelo)})` : ""}: ` +
      `${q.valida ? h(q.descripcion || q.herramienta || "") : `<span class="invalida">no válida: ${h(q.motivo || "")}</span>`}` +
      `${q.etiqueta === p.elegida ? " " + chip("elegida", "ok") : ""}</li>`).join("")}</ul>`;
  }
  return `<li class="paso-agente ${h(p.estado)}">
    <div class="paso-linea"><span class="paso-n">${p.n}</span><span class="paso-desc">${h(rechazo ? "Ninguna propuesta sirvió" : p.descripcion || "")}</span>${chip(nombre, clase)}</div>
    ${pq ? `<p class="paso-porque">${pq}</p>` : ""}${extra}
  </li>`;
}

function pintarCuerpoAgente(exp) {
  const t = exp.tarea, a = exp.agente || {};
  const pasos = a.pasos || [];
  const ids = `data-tarea="${h(t.id)}"`;
  if (exp.terminada) {
    let html = t.estado === "fallida"
      ? `<div class="recibo mal">${ICONOS.aviso}<p>El agente no pudo terminar. ${h(t.error || "")}</p></div>`
      : `<div class="respuesta md">${t.contenido_eliminado ? '<p class="eliminado">Contenido eliminado por la política de retención.</p>' : md(t.respuesta_final)}</div>`;
    if (t.estado !== "fallida") html += reciboAgente(exp);
    if (t.estado === "pendiente_revision_humana") html += pintarRevisionHumana(t);
    const dur = duracion(t);
    html += `<details class="decidido" data-tarea="${h(t.id)}"${Estado.abiertos.has(t.id) ? " open" : ""}>
      <summary><span class="decidido-titulo">Cómo lo ha hecho · ${pasos.length} ${pasos.length === 1 ? "paso" : "pasos"}</span>
      <span class="decidido-coste">${dur ? dur + ", " : ""}${dinero(exp.coste_usd)}</span></summary>
      <div class="decidido-cuerpo"></div></details>`;
    return html;
  }
  let html = agenteCab(exp);
  if (pasos.length) html += `<ol class="pasos-agente">${pasos.map(p => filaPaso(p, t.id, false)).join("")}</ol>`;
  if (t.estado === "pausada") {
    html += `<div class="agente-pendiente"><p class="pendiente-titulo">SARA se reinició mientras trabajaba en esto.</p>
      <div class="arreglo-botones"><button type="button" class="primario pequeno" data-ag="continuar" ${ids}>Continuar</button>
      <button type="button" class="secundario pequeno" data-ag="detener" ${ids}>Terminar aquí</button></div></div>`;
  } else if (!ESPERA_AGENTE.has(t.estado)) {
    const fase = (t.fases || []).find(f => f.estado === "en_curso");
    html += `<div class="trabajando" role="status" aria-live="polite"><span class="pulso" aria-hidden="true"></span>
      <span class="trabajando-texto">${h((fase && fase.detalle) || "Preparando el agente")}</span>
      <button type="button" class="secundario pequeno" data-ag="detener" ${ids}>Detener</button></div>`;
  }
  return html;
}

function reciboAgente(exp) {
  const t = exp.tarea, pasos = (exp.agente || {}).pasos || [];
  const cambios = pasos.filter(p => p.estado === "ejecutada" && p.modifica).length;
  const fallos = pasos.filter(p => p.estado === "fallida").length;
  const partes = [`${pasos.length} ${pasos.length === 1 ? "paso" : "pasos"}, ${cambios ? (cambios === 1 ? "1 cambio" : cambios + " cambios") + " en tu equipo" : "sin cambios en tu equipo"}.`];
  if (fallos) partes.push(fallos === 1 ? "Un paso falló y el agente lo corrigió o lo explica arriba." : `${fallos} pasos fallaron por el camino.`);
  const bien = t.integridad === "completa";
  partes.push(bien ? "Cada paso lo propusieron y revisaron varias IA." : "Algún paso no tuvo revisión entre varias IA.");
  if (t.estado === "pendiente_revision_humana") partes.push("Falta tu aprobación.");
  return `<div class="recibo ${bien ? "bien" : "duda"}">${bien ? ICONOS.ok : ICONOS.aviso}<p>${partes.join(" ")}</p></div>`;
}

function pintarDetalleAgente(exp) {
  const t = exp.tarea, pasos = (exp.agente || {}).pasos || [];
  return agenteCab(exp) + pintarAvisos(t) +
    (pasos.length ? `<ol class="pasos-agente">${pasos.map(p => filaPaso(p, t.id, true)).join("")}</ol>` : '<p class="vacio">Sin pasos.</p>');
}

async function accionAgente(el, d) {
  const tid = d.tarea, base = `/api/agente/${encodeURIComponent(tid)}`;
  if (d.ag === "responder") {
    const campo = $$("[data-respuesta-paso]").find(x => x.dataset.respuestaPaso === d.paso);
    const texto = campo ? campo.value.trim() : "";
    if (!texto) { if (campo) campo.focus(); return; }
    el.disabled = true;
    await api(base + "/responder", { metodo: "POST", cuerpo: { paso: d.paso, texto } });
  } else {
    el.disabled = true;
    if (d.ag === "aprobar" || d.ag === "todo") await api(base + "/aprobar", { metodo: "POST", cuerpo: { paso: d.paso, todo: d.ag === "todo" } });
    else if (d.ag === "no") await api(base + "/descartar", { metodo: "POST", cuerpo: { paso: d.paso } });
    else if (d.ag === "detener") await api(base + "/detener", { metodo: "POST", cuerpo: {} });
    else if (d.ag === "continuar") await api(base + "/continuar", { metodo: "POST", cuerpo: {} });
  }
  await cargarTurno(tid);
  programarSondeo();
  cargarLista();
  actualizarBotonEnviar();
}
