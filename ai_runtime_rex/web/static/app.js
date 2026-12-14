// rex web - the browser front-end of rex
// Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
// AI models: claude-sonnet-5-5
// SPDX-License-Identifier: MIT
// The page: fields, chat with streaming, the "+" tools pane, permission questions, ctx indicator, shortcuts.
// Input goes to the server by POST; everything rex says comes back over one event stream (SSE).

import { renderMarkdown, codeBlock, setImageHook } from "./markdown.js";
import { buildPermissionCard, markDone, markSending, markFailed, pendingCards, denyOldest, buildToolRow, finishToolRow, fillDiff } from "./cards.js";

let TOKEN = "";          // the API token, kept in memory only (login below)
const $ = (id) => document.getElementById(id);
const LANGS = ["en", "bg", "de", "fr", "ru", "zh"];

let sid = sessionStorage.getItem("rexweb.sid");   // this page's session (its own rex process); kept for a reload
let split = false;       // a tool row ended the text bubble of this turn
let es = null;           // EventSource
let running = false;     // rex is up (after "ready")
let busy = false;        // a chat request is running
let starting = false;    // a start was asked, "ready" not seen yet
let startedWith = null;  // {endpoint, workspace} rex was started with
let waitingText = null;  // a message typed before rex was ready
let current = null;      // the assistant bubble being streamed: {node, text}
const cards = new Map();  // permission id -> its inline card
let toolRow = null;      // the inline row of the tool that is running
let strings = {}, english = {};

// ---- strings ---------------------------------------------------------------------------------------------
function t(key, vars) {
  let s = strings[key] || english[key] || key;
  if (vars) for (const [k, v] of Object.entries(vars)) s = s.split("{" + k + "}").join(String(v));
  return s;
}

async function loadLang(code) {
  const get = async (c) => { try { const r = await fetch("/lang/" + c + ".json"); return r.ok ? await r.json() : {}; } catch (e) { return {}; } };
  if (!Object.keys(english).length) english = await get("en");
  strings = code === "en" ? english : await get(code);
  document.documentElement.lang = code;
  for (const n of document.querySelectorAll("[data-s]")) n.textContent = t(n.dataset.s);
  for (const n of document.querySelectorAll("[data-sp]")) n.placeholder = t(n.dataset.sp);
  for (const n of document.querySelectorAll("[data-st]")) n.title = t(n.dataset.st);
  $("lang").value = code;
  setStatus();
}

function pickLang(configured) {
  const saved = localStorage.getItem("rexweb.lang");
  if (LANGS.includes(saved)) return saved;
  if (LANGS.includes(configured)) return configured;
  for (const l of navigator.languages || [navigator.language || "en"]) {
    const c = String(l).slice(0, 2).toLowerCase();
    if (LANGS.includes(c)) return c;
  }
  return "en";
}

// ---- server calls ----------------------------------------------------------------------------------------
async function post(route, body) {
  try {
    const r = await fetch("/api/" + route, {
      method: "POST", headers: { "Content-Type": "application/json", "X-Rex-Token": TOKEN },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try { data = await r.json(); } catch (e) { /* not JSON */ }
    return { ok: r.ok, status: r.status, data };
  } catch (e) { return { ok: false, status: 0, data: { error: String(e) } }; }
}

async function get(route) {
  const r = await fetch("/api/" + route, { headers: { "X-Rex-Token": TOKEN } });
  return r.json();
}

// ---- chat log --------------------------------------------------------------------------------------------
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function nearBottom() { const l = $("log"); return l.scrollHeight - l.scrollTop - l.clientHeight < 80; }
function add(node) { const stick = nearBottom(); $("log").appendChild(node); if (stick) node.scrollIntoView({ block: "end" }); return node; }
function sys(text, cls) { return add(el("div", "sys" + (cls ? " " + cls : ""), text)); }

const special = (lang, code, closed) => {
  if (lang !== "mermaid" || !closed) return null;
  const box = el("div", "diagram");
  box.appendChild(el("div", "sys", t("diagramRendering")));
  post("render", { source: code }).then(({ data }) => {
    box.replaceChildren();
    if (data && data.svg) {
      const img = el("img");
      img.alt = "mermaid";
      img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(data.svg);
      box.appendChild(img);
    } else {
      box.appendChild(el("div", "sys", t("diagramFailed", { error: (data && data.error) || "" })));
      box.appendChild(codeBlock(code, "mermaid", labels()));
    }
  });
  return box;
};

function labels() { return { copy: t("copy"), copied: t("copied") }; }

setImageHook((path, alt) => {
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(path) || /^data:/i.test(path) || !sid) return null;  // local files only
  const img = el("img", "local");
  img.alt = alt || path;
  img.title = path;
  img.src = "/api/image?sid=" + encodeURIComponent(sid) + "&path=" + encodeURIComponent(path);
  img.addEventListener("error", () => img.replaceWith(el("span", "sys", t("imageMissing", { path }))), { once: true });
  return img;
});

function renderAnswer(node, text) {
  node.replaceChildren(renderMarkdown(text, { special, labels: labels() }));
}

// ---- the "+" tools pane ----------------------------------------------------------------------------------
function paneLine(text, cls) {
  const log = $("panelog");
  const stick = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.appendChild(el("span", cls || null, text + "\n"));
  while (log.childNodes.length > 3000) log.removeChild(log.firstChild);
  if (stick) log.scrollTop = log.scrollHeight;
  if ($("pane").hidden) $("plus").classList.add("news");
}

function togglePane(open) {
  const pane = $("pane");
  pane.hidden = open === undefined ? !pane.hidden : !open;
  $("plus").textContent = pane.hidden ? "+" : "−";
  $("plus").setAttribute("aria-pressed", String(!pane.hidden));
  if (!pane.hidden) $("plus").classList.remove("news");
}

// ---- permission cards (inline, see cards.js) -------------------------------------------------------------
function pendingCount() { return pendingCards($("log")).length; }

function updateWaiting() {
  const n = pendingCount();
  const b = $("waiting");
  b.hidden = n === 0;
  b.textContent = t("waiting", { n });
}

function showCard(ev) {
  const card = buildPermissionCard(ev, { t, now: () => performance.now(), answer: answerCard });
  cards.set(ev.id, card);
  add(card);
  updateWaiting();
}

async function answerCard(id, decision) {
  const card = cards.get(id);
  if (card) markSending(card, t);                  // final text only from permission_done (the server's word)
  const r = await post("permission", { sid, id, decision });
  if (!r.ok && card) {
    if (r.status === 409 || r.status === 404) closeCard(id, "ended");   // no such question / session: nothing to retry
    else markFailed(card);                         // not delivered: the buttons come back
  }
  updateWaiting(); setStatus();
}

function closeCard(id, decision) {                 // answered in another window, or rex ended
  const card = cards.get(id);
  if (card) markDone(card, decision, t, false);
  updateWaiting();
}

// A tool row is next: the text so far is complete, later text starts a new bubble below the row.
function endSegment() {
  if (!current) return;
  current.node.classList.remove("streaming");
  current.node.classList.add("md");
  renderAnswer(current.node, current.text);
  current = null; split = true;
}

function endCards() { for (const c of pendingCards($("log"))) markDone(c, "ended", t, false); updateWaiting(); }

// ---- status ----------------------------------------------------------------------------------------------
function setStatus() {
  const state = !running ? (starting ? "starting" : "off") : (busy || pendingCount() ? "busy" : "idle");
  $("dot").className = "dot " + (state === "starting" ? "busy" : state);
  $("status").textContent = sid ? t("status_" + state) : t("status_off");
  const go = $("send");                       // one round button in the prompt box: Send, Stop while a run is busy
  go.classList.toggle("busy", busy);
  go.setAttribute("aria-label", busy ? t("stop") : t("send"));
  go.title = busy ? t("stop") : t("send");
  $("reset").disabled = !running || busy;
  const changed = startedWith && (startedWith.endpoint !== $("endpoint").value.trim() || startedWith.workspace !== $("workspace").value.trim());
  $("start").textContent = startedWith ? t("restart") : t("start");
  $("start").classList.toggle("hot", !!changed);
}

function setCtx(ev) {
  const p = Number(ev.percent);
  if (!Number.isFinite(p)) return;
  const c = $("ctx");
  c.hidden = false;
  c.textContent = "ctx " + Math.round(p) + "%";
  c.classList.toggle("warn", p >= 80);
  c.title = (ev.used || "?") + " / " + (ev.limit || "?") + (ev.source ? " (" + ev.source + ")" : "");
}

// The answer is complete. After a tool row the earlier text is already shown in its own bubbles: show only the last piece.
function finishAnswer(ev) {
  const own = current ? current.text : "";
  if (!(split && !current)) {
    const node = current ? current.node : add(el("div", "block assistant"));
    node.classList.remove("streaming");
    node.classList.add("md");
    renderAnswer(node, split ? own : String(ev.text || own));
  }
  current = null; split = false;
  busy = false;
}

// Events of rex web itself (not from rex). "state" comes first on every connect: it is the truth even when the
// buffered events are gone; "chat" is a turn (drawn from the server so a reload or a second window shows it too).
function onWeb(ev) {
  if (ev.kind === "starting") { running = false; sys(t("starting", { workspace: ev.workspace, model: ev.model })); }
  else if (ev.kind === "failed") { starting = false; sys(t("failed", { message: ev.message || "" }), "err"); }
  else if (ev.kind === "state") {
    const alive = ev.running === true;
    running = alive && ev.ready === true; busy = running && ev.busy === true;
    starting = alive && ev.ready !== true;          // still coming up: the Start guard stays until "ready"
    if (alive) {                                   // a reload: the fields show what this session runs with
      if (ev.workspace) $("workspace").value = ev.workspace;
      if (ev.endpoint) $("endpoint").value = ev.endpoint;
      startedWith = { endpoint: $("endpoint").value.trim(), workspace: $("workspace").value.trim() };
    }
  } else if (ev.kind === "chat") { add(el("div", "block user", String(ev.text || ""))); busy = true; }
}

// ---- events from rex (and from rex web) -------------------------------------------------------------------
function onEvent(ev) {
  switch (ev.type) {
    case "ready":
      running = true; starting = false;
      sys(t("ready", { model: ev.model || "" }));
      if (Array.isArray(ev.instructions) && ev.instructions.length) sys(t("instructions", { list: ev.instructions.join(", ") }));
      if (waitingText !== null) { const w = waitingText; waitingText = null; sendText(w); }
      break;
    case "token":
      if (!current) { current = { node: add(el("div", "block assistant streaming")), text: "" }; }
      current.text += ev.text || "";
      current.node.textContent = current.text;
      if (nearBottom()) current.node.scrollIntoView({ block: "end" });
      break;
    case "final":
      finishAnswer(ev);
      break;
    case "error":
      if (current) { current.node.classList.remove("streaming"); current = null; }
      split = false;
      sys(t("error", { message: ev.message || "" }), "err");
      busy = false;
      break;
    case "tool_start":
      endSegment();
      toolRow = add(buildToolRow(ev, t));              // one collapsible row in the transcript
      break;
    case "tool_end":
      if (!toolRow) toolRow = add(buildToolRow({ name: ev.name, args: {} }, t));
      finishToolRow(toolRow, ev, t);
      toolRow = null;
      break;
    case "permission":
      showCard(ev);
      break;
    case "permission_done":
      closeCard(ev.id, ev.decision);
      break;
    case "context": setCtx(ev); break;
    case "reset_ok": sys(t("resetOk")); $("ctx").hidden = true; break;
    case "model_ok": sys(t("modelOk", { model: ev.model || "" })); break;
    case "log": paneLine(ev.text || "", "logline"); break;
    case "bye":
    case "exit":
      if (running || ev.type === "exit") sys(ev.type === "exit" ? t("exit", { code: ev.code }) : t("bye"));
      running = false; starting = false; busy = false; current = null; split = false; toolRow = null; endCards();
      if (ev.type === "exit" && ev.code) togglePane(true);   // why it ended is in the stderr lines
      break;
    case "web":
      onWeb(ev);
      break;
    default: break;
  }
  setStatus();
}

function openStream() {
  if (es) return;
  es = new EventSource("/api/events?sid=" + encodeURIComponent(sid));
  es.onmessage = (m) => { try { onEvent(JSON.parse(m.data)); } catch (e) { console.error("rex web: bad event", e); } };
  es.onerror = () => {
    if (es && es.readyState === EventSource.CLOSED) {      // the session is gone (closed or reaped): forget it
      es = null; running = false; sid = null; sessionStorage.removeItem("rexweb.sid"); setStatus();
    }
  };
}

// ---- actions ---------------------------------------------------------------------------------------------
async function start() {
  if (starting) return false;   // a second click while rex is coming up
  const body = { sid, endpoint: $("endpoint").value.trim(), model: getModel(), workspace: $("workspace").value.trim() };
  running = false; starting = true; setStatus();
  const r = await post("start", body);
  if (r.data && r.data.sid) { sid = r.data.sid; sessionStorage.setItem("rexweb.sid", sid); openStream(); }
  if (!r.ok) {   // with a session the reason also arrives as an event: show it once
    starting = false; waitingText = null;
    if (!(r.data && r.data.sid)) sys(t("failed", { message: (r.data && r.data.error) || r.status }), "err");
    setStatus(); return false;
  }
  startedWith = { endpoint: body.endpoint, workspace: body.workspace };
  if (r.data.workspace) { $("workspace").value = r.data.workspace; startedWith.workspace = r.data.workspace; }
  setStatus();
  return true;
}

async function sendText(text) {
  busy = true; setStatus();                     // the user block is drawn from the server's "chat" event
  const r = await post("chat", { sid, text });
  if (!r.ok) {
    busy = false;
    if (r.data && r.data.error === "not running") { setStatus(); return; }   // the server drew the turn and pushed the error
    if (!$("input").value) $("input").value = text;   // nothing was sent: give the text back
    sys(r.data && r.data.error === "busy" ? t("busy") : t("failed", { message: (r.data && r.data.error) || r.status }), "err");
    setStatus();
  }
}

async function send() {
  const text = $("input").value;
  if (!text.trim() || busy) return;
  $("input").value = "";
  if (!running) {
    waitingText = text;   // rex is not up: start it with the current fields, the text goes out on "ready"
    if (!starting && !(await start())) $("input").value = text;
    return;
  }
  sendText(text);
}

async function stop() { if (sid) await post("stop", { sid }); }
async function reset() { if (sid && running && !busy) await post("reset", { sid }); }

// The Model field: a <select> of the known models plus "other..." (value "") that shows a text input.
function getModel() { const v = $("model").value; return (v === "" ? $("modelcustom").value : v).trim(); }

function fillModels(models, keep) {
  const sel = $("model"), other = sel.querySelector('option[value=""]');
  const list = [...new Set([...(models || []), ...(keep ? [keep] : [])])];
  for (const o of [...sel.options]) if (o !== other) o.remove();
  for (const m of list) { const o = el("option", null, m); o.value = m; sel.insertBefore(o, other); }
  sel.value = keep || (list.length ? list[0] : "");
  showCustom();
}

function showCustom() {
  const custom = $("model").value === "";
  $("modelcustom").hidden = !custom;
  if (custom) $("modelcustom").focus();
}

async function loadModels() {
  const ep = $("endpoint").value.trim();
  const data = await get("models?endpoint=" + encodeURIComponent(ep));
  fillModels(data.models || [], getModel());
  sys(data.error ? t("failed", { message: data.error }) : (data.models || []).length ? t("modelsFound", { n: data.models.length }) : t("modelsNone"),
    data.error ? "err" : "");
}

// Enter sends (like the Send button), Shift+Enter is a new line, Ctrl+Enter sends too; nothing during an IME
// composition. It never touches a permission card (cards answer only by their own buttons and Esc).
function inputKey(e) {
  if (e.key !== "Enter" || e.isComposing || e.keyCode === 229) return;
  if (e.shiftKey && !e.ctrlKey) return;               // a new line
  e.preventDefault();
  send();                                             // send() ignores an empty or blank prompt
}

// ---- wiring ----------------------------------------------------------------------------------------------
function keys(e) {
  if (e.key === "Escape" && !e.isComposing && e.keyCode !== 229) {
    if (denyOldest($("log"))) { e.preventDefault(); setStatus(); return; }   // Esc = Deny (after the grace)
    if (busy && !pendingCount()) { e.preventDefault(); stop(); return; }        // no card open: Esc stops the run
  }
  if (!e.altKey || e.ctrlKey || e.metaKey) return;
  const k = e.key.toLowerCase();
  const act = { s: send, t: stop, r: reset, e: () => $("endpoint").focus(), m: () => ($("model").value === "" ? $("modelcustom") : $("model")).focus(), w: () => $("workspace").focus() }[k];
  if (act) { e.preventDefault(); act(); }
}

// ---- login: the start link has a one-time code in the fragment (#c=...); a reload uses the token kept in
// sessionStorage (per origin including the port; the cookie never gives the token back) ------------------------------
async function login() {
  const m = /^#c=([A-Za-z0-9_-]+)$/.exec(location.hash);
  history.replaceState(null, "", "/");   // the code is single use: do not leave it in the address bar or the history
  if (!m) {
    TOKEN = sessionStorage.getItem("rexweb.token") || "";
    if (TOKEN) { try { const r = await fetch("/api/state", { headers: { "X-Rex-Token": TOKEN } }); if (r.ok) return true; } catch (e) { /* gone */ } }
    sessionStorage.removeItem("rexweb.token"); sessionStorage.removeItem("rexweb.sid"); sid = null; TOKEN = "";
    return false;
  }
  try {
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
                                          body: JSON.stringify({ code: m[1] }) });
    if (r.ok) {
      TOKEN = (await r.json()).token || "";
      if (TOKEN) { sessionStorage.setItem("rexweb.token", TOKEN); sessionStorage.removeItem("rexweb.sid"); sid = null; }   // a new login = a new page
      return TOKEN !== "";
    }
  } catch (e) { /* server gone */ }
  return false;
}

async function init() {
  if (!(await login())) {
    await loadLang(pickLang(""));
    sys(t("loginFailed"), "err");        // no token: nothing else works, so nothing else is wired
    return;
  }
  let state = {};
  try { state = await get("state"); } catch (e) { /* server gone */ }
  $("skipbanner").hidden = !state.skip_permissions;
  $("endpoint").value = state.endpoint || "";
  fillModels([], state.model || "");
  $("workspace").value = state.workspace || "";
  await loadLang(pickLang(state.language));
  $("send").addEventListener("click", () => (busy ? stop() : send()));
  $("reset").addEventListener("click", reset);
  $("start").addEventListener("click", start);
  $("getmodels").addEventListener("click", loadModels);
  $("plus").addEventListener("click", () => togglePane());
  $("paneclear").addEventListener("click", () => $("panelog").replaceChildren());
  $("waiting").addEventListener("click", () => { const c = pendingCards($("log"))[0]; if (c) c.scrollIntoView({ block: "center" }); });
  $("lang").addEventListener("change", () => { localStorage.setItem("rexweb.lang", $("lang").value); loadLang($("lang").value); });
  const modelChanged = () => { const m = getModel(); if (sid && running && m) post("model", { sid, model: m }); };   // rex switches live
  $("model").addEventListener("change", () => { showCustom(); if ($("model").value !== "") modelChanged(); });
  $("modelcustom").addEventListener("change", modelChanged);
  for (const id of ["endpoint", "workspace"]) $(id).addEventListener("input", setStatus);
  $("input").addEventListener("keydown", inputKey);
  document.addEventListener("keydown", keys);
  // No close when the page is hidden or left (that happens on a reload too): a page that is really gone is closed by the server after 120 s.
  if (sid) openStream();                          // a reload: the state event, then the replay
  setStatus();
  $("input").focus();
}

init();
