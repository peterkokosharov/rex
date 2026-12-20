// rex web - permission cards and tool rows, built inline in the transcript
// Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
// AI models: claude-sonnet-5-5
// SPDX-License-Identifier: MIT
// Rules (design D3a): buttons Allow once / Allow for this session / Always for <folder> / Deny; the folder button only
// when the card has remember_folder; "Always remembers: ..." names what an "always" answer keeps; NO button is
// pre-selected (nothing is focused); clicks and Esc are ignored for GRACE_MS after a card appears; Esc means Deny;
// a deny-only card (truncated, encoded, decoded) has no Allow button at all. Every text goes in through textContent.

export const GRACE_MS = 400;

// card flag -> string key (the server sets a flag only when it is true; see core/cli/jsonl_card.py)
const FLAG_LINES = [
  ["has_secret", "permSecret"], ["has_hidden", "permHidden"], ["truncated", "permLong"],
  ["nonascii_command", "permCmdName"], ["long_command", "permLongCmd"], ["inner_shell", "permInner"],
  ["encoded_command", "permEncoded"], ["decoded_exec", "permDecode"], ["downloads_code", "permDownload"],
];
const ANSWER_KEYS = {
  allow_once: "answeredAllowOnce", allow_always: "answeredAllowAlways", allow_always_folder: "answeredAllowFolder",
  deny: "answeredDeny", ended: "cardEnded",
};

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
}

// ---- diff colouring ---------------------------------------------------------------------------------------
export function looksLikeDiff(text) { return /^(@@|\+\+\+ |--- )/m.test(text); }

export function fillDiff(pre, text) {
  pre.replaceChildren();
  if (!looksLikeDiff(text)) { pre.textContent = text; return; }
  for (const line of text.split("\n")) {
    const cls = line.startsWith("@@") ? "hunk" : line.startsWith("+++") || line.startsWith("---") ? "file"
      : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : null;
    pre.appendChild(el("span", cls ? "d-" + cls : null, line + "\n"));
  }
}

// ---- permission cards -------------------------------------------------------------------------------------
function flagVars(ev) {
  return { lines: ev.command_lines, chars: ev.command_chars, parts: ev.command_segments };
}

function buttons(ev, denyOnly, t) {
  const list = [];
  if (!denyOnly) {
    list.push(["allow_once", t("allowOnce")], ["allow_always", t("allowAlways")]);
    if (ev.remember_folder) list.push(["allow_always_folder", t("allowFolder", { folder: ev.remember_folder })]);
  }
  list.push(["deny", t("deny")]);
  return list;
}

// ctx: { t(key, vars), now(), answer(id, decision) }. The card stays "open" until markDone().
export function buildPermissionCard(ev, ctx) {
  const t = ctx.t;
  const card = el("div", "card perm");
  card.dataset.id = ev.id;
  card.rexShownAt = ctx.now();
  card.appendChild(el("div", "card-title", ev.summary || ev.tool || ""));
  const meta = [ev.tool || "", ev.kind ? "(" + ev.kind + ")" : "", ev.rule ? t("permRule", { rule: ev.rule }) : ""];
  card.appendChild(el("div", "meta", meta.filter(Boolean).join(" ")));
  if (ev.reason) card.appendChild(el("div", "meta", ev.reason));
  for (const [flag, key] of FLAG_LINES) if (ev[flag]) card.appendChild(el("div", "flag", t(key, flagVars(ev))));
  const pre = el("pre", "detail");
  fillDiff(pre, String(ev.detail || ""));
  card.appendChild(pre);
  if (ev.remember) card.appendChild(el("div", "meta", t("remembers", { what: ev.remember })));
  const row = el("div", "buttons");
  const denyOnly = Boolean(ev.deny_only || ev.truncated);
  const made = [];
  for (const [decision, label] of buttons(ev, denyOnly, t)) {
    const b = el("button", decision === "deny" ? "deny" : "", label);
    b.type = "button";
    b.disabled = true;                                   // ignored for the grace period
    b.addEventListener("click", () => card.rexAnswer(decision));
    made.push(b);
    row.appendChild(b);
  }
  setTimeout(() => { for (const b of made) if (!card.classList.contains("done")) b.disabled = false; }, GRACE_MS);
  card.appendChild(row);
  card.rexAnswer = (decision) => {
    if (card.classList.contains("done") || card.rexSending || ctx.now() - card.rexShownAt < GRACE_MS) return false;   // one answer, not early
    card.rexHere = true;
    ctx.answer(ev.id, decision);
    return true;
  };
  return card;
}

// The answer is on its way: no second click, a grey "sending..." line. The final text comes only from the server
// (``permission_done``), so a card never claims a decision rex has not got.
export function markSending(card, t) {
  if (card.classList.contains("done")) return;
  card.rexSending = true;
  for (const b of card.querySelectorAll("button")) b.disabled = true;
  if (!card.querySelector(".sending")) card.appendChild(el("div", "answered sending", t("cardSending")));
}

// The POST failed: the card is open again (buttons back, the line gone).
export function markFailed(card) {
  if (card.classList.contains("done")) return;
  card.rexSending = false;
  card.rexHere = false;
  for (const b of card.querySelectorAll("button")) b.disabled = false;
  for (const n of card.querySelectorAll(".sending")) n.remove();
}

// The card is over: its buttons go, a grey line says how it ended. ``here`` = answered in this window.
export function markDone(card, decision, t, here) {
  if (card.classList.contains("done")) return;
  card.classList.add("done");
  for (const b of card.querySelectorAll("button, .sending")) b.remove();
  const answer = t(ANSWER_KEYS[decision] || "answeredDeny");
  const note = here || card.rexHere || decision === "ended" ? answer : t("answeredElsewhere", { answer });
  card.appendChild(el("div", "answered", note));
}

export function pendingCards(root) { return [...root.querySelectorAll(".perm:not(.done)")]; }

// Esc: deny the oldest open card (ignored during the grace period). True when a card was answered.
export function denyOldest(root) {
  const card = pendingCards(root)[0];
  return card ? card.rexAnswer("deny") : false;
}

// ---- inline tool rows -------------------------------------------------------------------------------------
function shortArgs(ev) {
  const a = ev.args || {};
  let s = typeof a.command === "string" ? a.command.split("\n")[0] : "";
  if (!s && typeof a.operation === "string") {          // file tools: "read notes.txt"
    const target = [a.path, a.file, a.file_path].find((v) => typeof v === "string");
    s = [a.operation, target].filter(Boolean).join(" ");
  }
  if (!s) { try { s = JSON.stringify(a); } catch (e) { s = ""; } }
  return s.length > 120 ? s.slice(0, 120) + "..." : (s === "{}" ? "" : s);
}

export function buildToolRow(ev, t) {
  const row = el("details", "tool");
  const head = el("summary", "tool-head");
  head.title = t("expand");
  head.appendChild(el("span", "tool-name", "→ " + (ev.name || "tool")));
  head.appendChild(el("span", "tool-args", " " + shortArgs(ev)));
  head.appendChild(el("span", "tool-status", " " + t("toolRunning")));
  row.appendChild(head);
  let text = "";
  try { text = JSON.stringify(ev.args || {}, null, 2); } catch (e) { text = ""; }
  row.appendChild(el("pre", "tool-body", text));
  return row;
}

export function finishToolRow(row, ev, t) {
  const status = row.querySelector(".tool-status");
  const denied = typeof ev.error === "string" && /^permission denied/i.test(ev.error);
  row.classList.add(ev.ok ? "ok" : "bad");
  if (status) {
    status.textContent = " " + (ev.ok ? "✓ " + (ev.ms || 0) + " ms"
      : denied ? "✗ " + t("toolDenied") : "✗ " + t("toolFailed", { error: ev.error || "" }));
  }
  if (typeof ev.preview === "string" && ev.preview) row.appendChild(el("pre", "tool-body", ev.preview));
  if (typeof ev.diff === "string" && ev.diff) {
    const pre = el("pre", "tool-body");
    fillDiff(pre, ev.diff);
    row.appendChild(pre);
  }
}
