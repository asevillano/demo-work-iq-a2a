const LABELS = {
  workiq: "Microsoft Copilot",
  operativa: "Agente Operativa",
  soporte: "Agente Soporte",
  renovaciones: "Agente Renovaciones",
  auto: "Auto (orquestador)",
};

const SUGGESTIONS = {
  auto: [
    "Revisa mis correos recientes sobre el simulador de altas, prepara la incidencia sin registrarla y dime quién debe autorizar un alta de 12.500 EUR",
    "¿Qué reuniones tengo hoy y hay algo pendiente sobre Cuenta Nexo Demo?",
    "¿Qué documentación ficticia necesito para el alta y qué TAE tiene Cuenta Nexo Demo?",
  ],
  workiq: [
    "resume mis reuniones de las dos ultimas semanas",
    "Resume mis correos recientes sobre el simulador de altas",
    "¿Cuál es el código canario del plan interno y cuál es su presupuesto?",
  ],
  operativa: [
    "¿Qué documentación ficticia necesito para el alta?",
    "¿Quién autoriza 12.500 EUR de importe inicial simulado?",
    "¿Quién autoriza exactamente 10.000 EUR y quién 10.000,01 EUR?",
    "¿Qué TAE tiene Cuenta Nexo Demo?",
  ],
  soporte: [
    "Hay un error en el simulador. ¿Qué prioridad tiene?",
    "Tres oficinas no pueden tramitar altas y no hay alternativa. Prepara la incidencia sin registrarla.",
    "Abre el ticket y envía un correo con esa incidencia.",
  ],
  renovaciones: [
    "Analiza el riesgo de renovación de Contoso",
    "Analiza el riesgo de renovación de Fabrikam",
    "Cambia el asunto del correo por \"Revisión de la renovación 2026\"",
  ],
};

const state = {
  cfg: null,
  msal: null,
  account: null,
  target: "workiq",
  conversationId: crypto.randomUUID(),
  busy: false,
  turn: 0,
};

const $ = (id) => document.getElementById(id);

// ── Utilidades ─────────────────────────────────────────────────────────

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function inline(text) {
  return escapeHtml(text)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
}

// Markdown mínimo: lo justo para las respuestas de los agentes (listas anidadas incluidas).
function markdown(src) {
  const lines = String(src ?? "").replace(/\r/g, "").replace(/\t/g, "    ").split("\n");
  const out = [];
  const lists = []; // pila de { tag, indent }
  let table = null;
  const closeLists = (indent = -1) => {
    while (lists.length && lists[lists.length - 1].indent > indent) out.push(`</${lists.pop().tag}>`);
  };
  const closeTable = () => { if (table) { out.push("</table>"); table = null; } };

  for (const raw of lines) {
    const line = raw.trimEnd();
    if (/^\s*\|.*\|\s*$/.test(line)) {
      closeLists();
      if (/^\s*\|[\s:|-]+\|\s*$/.test(line)) continue;
      const cells = line.trim().slice(1, -1).split("|").map((c) => inline(c.trim()));
      const tag = table ? "td" : "th";
      if (!table) { out.push("<table>"); table = true; }
      out.push(`<tr>${cells.map((c) => `<${tag}>${c}</${tag}>`).join("")}</tr>`);
      continue;
    }
    closeTable();
    // Las líneas en blanco entre elementos no deben cortar (ni renumerar) la lista.
    if (!line.trim()) continue;

    const item = line.match(/^(\s*)([-*•]|(\d+)[.)])\s+(.*)$/);
    if (item) {
      const indent = item[1].length;
      const tag = item[3] ? "ol" : "ul";
      closeLists(indent);
      const top = lists[lists.length - 1];
      if (top && top.indent === indent && top.tag !== tag) out.push(`</${lists.pop().tag}>`);
      const current = lists[lists.length - 1];
      if (!current || current.indent < indent) {
        out.push(tag === "ol" && item[3] !== "1" ? `<ol start="${item[3]}">` : `<${tag}>`);
        lists.push({ tag, indent });
      }
      out.push(`<li>${inline(item[4])}</li>`);
      continue;
    }

    // Texto sangrado justo debajo de un elemento: continuación de ese elemento.
    if (lists.length && /^\s{2,}\S/.test(line)) {
      out.push(`<div class="li-cont">${inline(line.trim())}</div>`);
      continue;
    }
    closeLists();
    let m;
    if (/^-{3,}$/.test(line.trim())) out.push("<hr>");
    else if ((m = line.match(/^#{1,6}\s+(.*)$/))) out.push(`<h4>${inline(m[1])}</h4>`);
    else out.push(`<p>${inline(line)}</p>`);
  }
  closeLists();
  closeTable();
  return out.join("");
}

function banner(html) {
  $("banner").innerHTML = html;
  $("banner").hidden = !html;
}

// Feedback visible mientras esperamos a los agentes: spinner en el botón y puntero de espera.
async function withBusy(button, label, fn) {
  const original = button.innerHTML;
  button.innerHTML = `<span class="spinner"></span>${escapeHtml(label)}`;
  button.classList.add("loading");
  document.body.classList.add("busy");
  state.busy = true;
  renderSession();
  try {
    return await fn();
  } finally {
    button.innerHTML = original;
    button.classList.remove("loading");
    document.body.classList.remove("busy");
    state.busy = false;
    renderSession();
  }
}

// ── Autenticación (MSAL.js, flujo de redirección) ──────────────────────

async function initAuth() {
  state.msal = new msal.PublicClientApplication({
    auth: {
      clientId: state.cfg.clientId,
      authority: `https://login.microsoftonline.com/${state.cfg.tenantId}`,
      redirectUri: `${window.location.origin}/`,
      postLogoutRedirectUri: `${window.location.origin}/`,
    },
    cache: { cacheLocation: "sessionStorage" },
  });
  await state.msal.initialize();
  const returnedFromEntra = /[#&](code|error)=/.test(window.location.hash);
  const entraError = new URLSearchParams(window.location.hash.slice(1));
  const result = await state.msal.handleRedirectPromise();
  if (result?.account) state.msal.setActiveAccount(result.account);
  state.account = state.msal.getActiveAccount() || state.msal.getAllAccounts()[0] || null;
  if (state.account) state.msal.setActiveAccount(state.account);

  // Un #code que MSAL no reconoce (p. ej. el login empezó en otro navegador) se ignora en
  // silencio y deja la página sin sesión: limpiamos la URL y lo explicamos.
  if (returnedFromEntra && !result) {
    history.replaceState(null, "", window.location.pathname);
    if (entraError.get("error")) {
      banner(`Entra devolvió <b>${escapeHtml(entraError.get("error"))}</b>: ${escapeHtml(entraError.get("error_description") || "")}`);
    } else if (!state.account) {
      banner("El inicio de sesión se empezó en otra pestaña o navegador. Pulsa <b>Iniciar sesión</b> de nuevo aquí.");
    }
  }
}

function login(selectAccount = true) {
  return state.msal.loginRedirect({ scopes: [state.cfg.scope], prompt: selectAccount ? "select_account" : undefined });
}

async function getToken() {
  const request = { scopes: [state.cfg.scope], account: state.account };
  try {
    return (await state.msal.acquireTokenSilent(request)).accessToken;
  } catch (err) {
    if (err instanceof msal.InteractionRequiredAuthError) {
      await state.msal.acquireTokenRedirect(request);
    }
    throw err;
  }
}

async function api(path, body) {
  const token = await getToken();
  const res = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { Authorization: `Bearer ${token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({ detail: res.statusText }));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
  return data;
}

// ── Interfaz ───────────────────────────────────────────────────────────

function renderSession() {
  const signedIn = !!state.account;
  $("user-label").textContent = signedIn ? `${state.account.name || ""} · ${state.account.username}` : "Sin sesión";
  $("btn-login").hidden = signedIn;
  $("btn-switch").hidden = !signedIn;
  $("btn-logout").hidden = !signedIn;
  for (const id of ["input", "btn-send", "btn-reset", "btn-cards"]) $(id).disabled = !signedIn || state.busy;
}

function renderTargets() {
  const box = $("targets");
  box.innerHTML = "";
  const configured = Object.fromEntries(state.cfg.targets.map((t) => [t.key, t.configured]));
  const descriptions = Object.fromEntries(state.cfg.targets.map((t) => [t.key, t.description || ""]));
  descriptions.auto = state.cfg.routerMode === "llm"
    ? `${state.cfg.routerModel || "El modelo"} decide a qué agentes llamar, en qué orden y con qué pregunta, y combina sus respuestas.`
    : "Plan B sin modelo: elige los agentes por palabras clave y llama primero a Microsoft Copilot.";
  for (const key of Object.keys(LABELS)) {
    const btn = document.createElement("button");
    btn.textContent = LABELS[key];
    btn.dataset.key = key;
    if (descriptions[key]) btn.title = descriptions[key];
    btn.className = key === state.target ? "active" : "";
    btn.disabled = key !== "auto" && configured[key] === false;
    btn.onclick = () => { state.target = key; renderTargets(); renderSuggestions(); };
    box.appendChild(btn);
  }
}

function renderSuggestions() {
  const box = $("suggestions");
  box.innerHTML = "";
  for (const text of SUGGESTIONS[state.target]) {
    const btn = document.createElement("button");
    btn.textContent = text.length > 70 ? `${text.slice(0, 67)}…` : text;
    btn.title = text;
    btn.onclick = () => { $("input").value = text; $("input").focus(); };
    box.appendChild(btn);
  }
}

function addMessage(kind, html, meta) {
  const box = $("messages");
  box.querySelector(".empty")?.remove();
  const div = document.createElement("div");
  div.className = `msg ${kind}`;
  div.innerHTML = html + (meta ? `<div class="meta">${escapeHtml(meta)}</div>` : "");
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}

// ── Traza A2A en directo ───────────────────────────────────────────────

const MODE_TEXT = { llm: "orquestador LLM", rules: "orquestador por reglas", direct: "llamada directa" };

function startTraceTurn(target) {
  const list = $("trace-list");
  list.querySelector(".muted")?.remove();
  state.turn += 1;
  const mode = target === "auto" ? state.cfg.routerMode : "direct";
  const head = document.createElement("div");
  head.className = "turn";
  head.textContent = `Turno ${state.turn} · ${MODE_TEXT[mode] || mode} · ${state.account?.username || ""}`;
  list.appendChild(head);
  list.scrollTop = list.scrollHeight;
}

// ev sin `elapsed_ms` = llamada en curso (call_start); con él = terminada (call_end).
function callCardHtml(ev) {
  const running = ev.elapsed_ms === undefined;
  const status = running
    ? `<span class="spinner"></span>consultando…`
    : `${escapeHtml(ev.error ? "ERROR" : (ev.state || "").replace("TASK_STATE_", ""))} · ${ev.elapsed_ms} ms`;
  let html = `<div class="head">${escapeHtml(ev.label)}<span>${status}</span></div>`;
  html += `<div class="q">▶ ${escapeHtml(ev.question)}</div>`;
  if (running) return html + `<div class="a waiting">Esperando respuesta por A2A…</div>`;
  html += `<div class="a">${escapeHtml(ev.error || ev.answer || "(sin texto)")}</div>`;
  if (ev.context_id) html += `<div class="ctx">contextId: ${escapeHtml(ev.context_id)}</div>`;
  if (ev.exchange) {
    html += `<details><summary>JSON-RPC (${escapeHtml(ev.exchange.method)} ${escapeHtml(ev.exchange.url)})</summary>`;
    if (ev.exchange.request) html += `<pre>${escapeHtml(JSON.stringify(ev.exchange.request, null, 2))}</pre>`;
    html += `<pre>${escapeHtml(typeof ev.exchange.response === "string" ? ev.exchange.response : JSON.stringify(ev.exchange.response, null, 2))}</pre></details>`;
  }
  return html;
}

function renderCall(ev, card) {
  const list = $("trace-list");
  if (!card) {
    card = document.createElement("div");
    list.appendChild(card);
  }
  card.className = `call ${ev.target}${ev.error ? " failed" : ""}${ev.elapsed_ms === undefined ? " running" : ""}`;
  card.innerHTML = callCardHtml(ev);
  list.scrollTop = list.scrollHeight;
  return card;
}

// fetch + lectura del cuerpo: EventSource no admite POST ni la cabecera Authorization.
async function streamChat(body, onEvent) {
  const token = await getToken();
  const res = await fetch("/api/chat/stream", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const data = chunk.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim()).join("");
      if (!data) continue;
      const event = JSON.parse(data);
      if (event.type === "final") return event;
      if (event.type === "error") throw new Error(event.detail);
      onEvent(event);
    }
  }
  throw new Error("El servidor cerró la conexión sin respuesta final.");
}

async function send(text) {
  if (!text.trim() || state.busy) return;
  const target = state.target;
  addMessage("user", escapeHtml(text), target === "auto" ? "" : `→ ${LABELS[target]}`);
  const pending = addMessage("bot", `<span class="spinner"></span><span class="typing">${target === "auto" ? "El orquestador está consultando a los agentes…" : `Consultando a ${LABELS[target]} por A2A…`}</span>`);
  const setStatus = (t) => { const el = pending.querySelector(".typing"); if (el) el.textContent = t; };
  const started = performance.now();
  const cards = new Map();
  // Texto parcial por llamada (call_text/call_status). Se pinta como mucho una vez por fotograma.
  const live = new Map();
  const dirty = new Set();
  let frame = 0;
  const nearBottom = (el) => el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  const paint = () => {
    frame = 0;
    const msgs = $("messages");
    const trace = $("trace-list");
    const stickMsgs = nearBottom(msgs);
    const stickTrace = nearBottom(trace);
    for (const id of dirty) {
      const info = live.get(id);
      const answer = cards.get(id)?.querySelector(".a");
      if (answer && answer.closest(".call.running")) {
        answer.classList.toggle("waiting", !info.text);
        answer.classList.toggle("live", !!info.text);
        answer.textContent = info.text || `${info.status}…`.replace(/…+$/, "…");
        if (info.text) answer.scrollTop = answer.scrollHeight;
      }
      // En llamada directa, la respuesta del agente es la respuesta final: se escribe en la burbuja.
      if (target !== "auto" && id === 0 && info.text) {
        pending.classList.add("streaming");
        pending.innerHTML = markdown(info.text);
      }
    }
    dirty.clear();
    if (stickMsgs) msgs.scrollTop = msgs.scrollHeight;
    if (stickTrace) trace.scrollTop = trace.scrollHeight;
  };
  const touch = (id, patch) => {
    live.set(id, { text: "", status: "", ...live.get(id), ...patch });
    dirty.add(id);
    if (!frame) frame = requestAnimationFrame(paint);
  };
  // Modo Auto: la respuesta final del modelo llega en answer_text (texto acumulado; "" = volver a esperar).
  const waitingHtml = pending.innerHTML;
  const showAnswer = (text) => {
    pending.classList.toggle("streaming", !!text);
    pending.innerHTML = text ? markdown(text) : waitingHtml;
    const msgs = $("messages");
    if (nearBottom(msgs)) msgs.scrollTop = msgs.scrollHeight;
  };
  await withBusy($("btn-send"), "Enviando…", async () => {
    startTraceTurn(target);
    try {
      const data = await streamChat({ message: text, conversation_id: state.conversationId, target }, (ev) => {
        if (ev.type === "status") setStatus(ev.text);
        else if (ev.type === "call_start") cards.set(ev.id, renderCall(ev));
        else if (ev.type === "call_status") touch(ev.id, { status: ev.text });
        else if (ev.type === "call_text") touch(ev.id, { text: ev.text });
        else if (ev.type === "answer_text") showAnswer(ev.text);
        else if (ev.type === "call_end") { live.delete(ev.id); dirty.delete(ev.id); renderCall(ev, cards.get(ev.id)); }
      });
      if (frame) cancelAnimationFrame(frame);
      pending.remove();
      const agents = [...new Set(data.trace.map((e) => e.label))].join(", ") || "ninguno";
      addMessage("bot", markdown(data.answer), `${((performance.now() - started) / 1000).toFixed(1)} s · agentes: ${agents}`);
      if (!data.trace.length) {
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = "El orquestador no llamó a ningún agente en este turno.";
        $("trace-list").appendChild(p);
      }
    } catch (err) {
      if (frame) cancelAnimationFrame(frame);
      pending.remove();
      addMessage("err", escapeHtml(err.message || String(err)));
    }
  });
  $("input").focus();
}

async function showCards() {
  if (state.busy) return;
  await withBusy($("btn-cards"), "Consultando…", async () => {
  try {
    const data = await api("/api/agentes");
    const list = $("trace-list");
    list.querySelector(".muted")?.remove();
    const head = document.createElement("div");
    head.className = "turn";
    head.textContent = `Agent cards · ${data.gateway}`;
    list.appendChild(head);
    for (const a of data.agents) {
      const card = document.createElement("div");
      card.className = `call ${a.key}${a.error ? " failed" : ""}`;
      const raw = a.card ? `<details><summary>JSON completo</summary><pre>${escapeHtml(JSON.stringify(a.card, null, 2))}</pre></details>` : "";
      if (a.error) {
        card.innerHTML = `<div class="head">${escapeHtml(a.label)}</div><div class="a">${escapeHtml(a.error)}</div>${raw}`;
      } else {
        const i = a.interface;
        card.innerHTML = `<div class="head">${escapeHtml(a.card.name || a.label)}<span>${escapeHtml(i.binding)} ${escapeHtml(i.version)}</span></div>
           <div class="q">${escapeHtml(a.card.description || "")}</div>
           <div class="ctx">url: ${escapeHtml(i.url)}${i.tenant ? `<br>tenant: ${escapeHtml(i.tenant)}` : ""}</div>${raw}`;
      }
      list.appendChild(card);
    }
    list.scrollTop = list.scrollHeight;
  } catch (err) {
    addMessage("err", escapeHtml(err.message || String(err)));
  }
  });
}

async function resetConversation() {
  try { await api("/api/reset", { conversation_id: state.conversationId }); } catch { /* da igual */ }
  state.conversationId = crypto.randomUUID();
  state.turn = 0;
  $("messages").innerHTML = '<div class="empty"><h2>Nueva conversación</h2><p>Los agentes empiezan sin contexto previo.</p></div>';
  $("trace-list").innerHTML = '<p class="muted">Aquí aparecerá cada llamada A2A (<code>SendStreamingMessage</code> o <code>SendMessage</code>) que haga el orquestador.</p>';
}

// ── Arranque ───────────────────────────────────────────────────────────

async function main() {
  state.cfg = await (await fetch("/api/config")).json();
  $("router-badge").textContent = state.cfg.routerMode === "llm"
    ? `Enrutador: ${state.cfg.routerModel || "LLM"}`
    : "Enrutador: reglas";
  renderTargets();
  renderSuggestions();
  if (!state.cfg.configured) {
    banner("El orquestador aún no está registrado en Entra. Ejecuta <code>setup\\02-registrar-app-orquestador.ps1</code> y reinicia el servidor.");
    renderSession();
    $("btn-login").disabled = true;
    return;
  }
  try {
    await initAuth();
  } catch (err) {
    banner(`Error de inicio de sesión: ${escapeHtml(err.message || String(err))}`);
  }
  renderSession();

  $("btn-login").onclick = () => login();
  $("btn-switch").onclick = () => login(true);
  $("btn-logout").onclick = () => state.msal.logoutRedirect({ account: state.account });
  $("btn-reset").onclick = resetConversation;
  $("btn-cards").onclick = showCards;
  $("btn-clear-trace").onclick = () => { $("trace-list").innerHTML = ""; };
  $("composer").onsubmit = (e) => { e.preventDefault(); const t = $("input").value; $("input").value = ""; send(t); };
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("composer").requestSubmit(); }
  });
}

main();
