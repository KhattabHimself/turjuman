// Shared by the admin, projector and phone pages.
"use strict";

const RTL_LANGS = new Set(["ar", "ur", "fa", "ps"]);

function connectWS(path, { onMessage, onState }) {
  let ws = null;
  let retry = 500;
  let closed = false;
  function open() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}${path}`);
    ws.onopen = () => { retry = 500; onState && onState(true); };
    ws.onmessage = (e) => {
      let msg;
      try { msg = JSON.parse(e.data); } catch { return; }
      try { onMessage(msg); } catch (err) { console.error(err); }
    };
    ws.onclose = () => {
      onState && onState(false);
      if (!closed) setTimeout(open, retry);
      retry = Math.min(retry * 2, 8000);
    };
    ws.onerror = () => { try { ws.close(); } catch {} };
  }
  open();
  // Phones sleep and lose the socket silently: reconnect when the page is shown again.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && ws && ws.readyState > 1) { retry = 300; open(); }
  });
  return {
    send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); },
    close() { closed = true; if (ws) ws.close(); },
  };
}

// Ordered store of subtitle lines, fed by hub events.
class LineStore {
  constructor(max = 200) { this.lines = new Map(); this.max = max; }
  apply(msg) {
    switch (msg.t) {
      case "snapshot":
        this.lines.clear();
        for (const ln of msg.lines || []) this.lines.set(ln.id, { ...ln, tr: ln.tr || {} });
        return true;
      case "pending":
        if (!this.lines.has(msg.id)) this.lines.set(msg.id, { id: msg.id, pending: true, tr: {}, refs: [] });
        this._trim();
        return true;
      case "line": {
        const prev = this.lines.get(msg.id) || { tr: {} };
        const { t, ...rest } = msg;
        this.lines.set(msg.id, { ...prev, ...rest, pending: false, tr: prev.tr || {}, receivedAt: Date.now() });
        this._sort();
        this._trim();
        return true;
      }
      case "tr": {
        const ln = this.lines.get(msg.id);
        if (!ln) return false;
        ln.tr[msg.lang] = { text: msg.text, official: msg.official };
        return true;
      }
      case "drop": return this.lines.delete(msg.id);
      case "clear": this.lines.clear(); return true;
    }
    return false;
  }
  _sort() {
    if (this.lines.size < 2) return;
    const ids = [...this.lines.keys()];
    for (let i = 1; i < ids.length; i++) if (ids[i] < ids[i - 1]) {
      this.lines = new Map([...this.lines.entries()].sort((a, b) => a[0] - b[0]));
      return;
    }
  }
  _trim() { while (this.lines.size > this.max) this.lines.delete(this.lines.keys().next().value); }
  list() { return [...this.lines.values()]; }
}

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children) if (c !== null && c !== undefined && c !== false) e.append(c);
  return e;
}

function refChip(ref, lang) {
  const icon = ref.kind === "quran" ? "📖" : "📜";
  const rtl = RTL_LANGS.has(lang);
  const label = rtl ? ref.label_ar : ref.label;
  const title = ref.kind === "hadith" && ref.grade ? `${ref.label} — ${ref.grade}` : ref.label;
  return el("span", { class: `chip chip-${ref.kind}`, title, dir: rtl ? "rtl" : "ltr" }, `${icon} ${label}`);
}

function pendingDots() {
  return el("span", { class: "dots", "aria-label": "listening" }, el("i"), el("i"), el("i"));
}

function fmtDuration(s) {
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(sec).padStart(2, "0");
}
