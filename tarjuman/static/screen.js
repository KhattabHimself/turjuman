// Projector page: the newest lines, big, in the projector languages.
"use strict";

const $ = (id) => document.getElementById(id);
const store = new LineStore(40);
let cfg = null;
let announceTimer = null;
let qrUrl = null;

function screenCfg() {
  return (cfg && cfg.screen) || { languages: ["en"], show_arabic: true, font_px: 54, lines: 3, theme: "dark", show_qr: false };
}

function render() {
  const sc = screenCfg();
  document.body.classList.toggle("light", sc.theme === "light");
  document.documentElement.classList.toggle("light", sc.theme === "light");
  const box = $("lines");
  box.style.fontSize = sc.font_px + "px";
  // Only lines that have something to show; the newest N.
  const lines = store.list().filter((l) => l.ar).slice(-sc.lines);
  box.replaceChildren();
  lines.forEach((ln, i) => {
    const age = lines.length - 1 - i;
    const div = el("div", { class: "sline" + (age ? ` fade${Math.min(age, 3)}` : "") });
    if (sc.show_arabic) div.append(el("div", { class: "ar", dir: !cfg || !cfg.spoken || cfg.spoken.rtl ? "rtl" : "ltr", lang: cfg && cfg.spoken ? cfg.spoken.code : "ar", text: ln.ar }));
    let any = false;
    for (const code of sc.languages) {
      const tr = ln.tr && ln.tr[code];
      if (tr && tr.text && tr.text !== "⚠") {
        any = true;
        div.append(el("div", { class: "tr", dir: RTL_LANGS.has(code) ? "rtl" : "ltr", lang: code, text: tr.text }));
      }
    }
    if (!any) div.append(el("div", { class: "tr" }, pendingDots()));
    if (ln.refs && ln.refs.length) {
      const chips = el("div");
      for (const r of ln.refs) chips.append(refChip(r, sc.languages[0] || "en"));
      div.append(chips);
    }
    box.append(div);
  });
  $("idle").textContent = cfg && !cfg.running && !lines.length ? "Waiting for the khutbah…" : "";
  // QR code for phones
  const showQr = sc.show_qr && cfg && cfg.public_url;
  document.body.classList.toggle("with-qr", !!showQr);
  $("qr").hidden = !showQr;
  if (showQr && qrUrl !== cfg.public_url) {
    qrUrl = cfg.public_url;
    $("qrimg").src = "/api/qr.svg?u=" + encodeURIComponent(qrUrl);
    $("qrurl").textContent = qrUrl.replace(/^https?:\/\//, "");
  }
}

let queued = false;
function queueRender() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => { queued = false; render(); });
}

connectWS("/ws/screen", {
  onMessage(msg) {
    if (msg.t === "snapshot" || msg.t === "config") { cfg = msg.config || cfg; queueRender(); }
    if (msg.t === "announce") {
      const a = $("announce");
      clearTimeout(announceTimer);
      if (!msg.text) { a.classList.remove("show"); return; }
      a.textContent = msg.text;
      a.classList.add("show");
      if (msg.seconds > 0) announceTimer = setTimeout(() => a.classList.remove("show"), msg.seconds * 1000);
      return;
    }
    if (store.apply(msg)) queueRender();
  },
});

document.addEventListener("click", () => {
  if (!document.fullscreenElement) document.documentElement.requestFullscreen().catch(() => {});
});
document.addEventListener("fullscreenchange", () => { $("hint").hidden = !!document.fullscreenElement; });
setTimeout(() => { $("hint").hidden = true; }, 15000);
