// Control panel.
"use strict";

const $ = (id) => document.getElementById(id);
const store = new LineStore(300);
let S = null;          // last state snapshot
let options = null;    // models + languages
let feedFollow = true;
let costs = null;
let lastLevel = 0;

// ------------------------------------------------------------ helpers
async function api(path, { method = "GET", body, form } = {}) {
  const init = { method, headers: { "X-Tarjuman": "1" } };
  if (form) init.body = form;
  else if (body !== undefined) { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, init);
  let data = null;
  try { data = await r.json(); } catch {}
  if (!r.ok) throw new Error((data && (data.error || data.detail)) || `HTTP ${r.status}`);
  return data;
}

function showError(msg) {
  const box = $("errBox");
  box.textContent = msg || "";
  box.classList.toggle("show", !!msg);
}

async function act(fn) {
  try { showError(""); return await fn(); }
  catch (e) { showError(e.message); switchPage("live"); }
}

function money(x) { return "$" + (x || 0).toFixed(x >= 1 ? 2 : 3); }

function switchPage(name) {
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.page === name));
  document.querySelectorAll(".page").forEach((p) => p.classList.toggle("active", p.id === "page-" + name));
  if (name === "history") loadSessions();
  history.replaceState(null, "", "#" + name);
}
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => switchPage(b.dataset.page)));
window.addEventListener("hashchange", () => { const p = location.hash.slice(1); if ($("page-" + p)) switchPage(p); });

// ------------------------------------------------------------- state
function applyState(st) {
  // An older Tarjuman still running after an update does not send these.
  st.outdated ??= !st.main_languages; // kept: the same state can be applied twice
  st.main_languages ??= st.settings.languages;
  st.screen_languages ??= st.settings.screen_languages;
  S = st;
  $("version").textContent = "v" + st.version;
  const running = st.state === "running";
  const busy = st.state === "starting" || st.state === "stopping";
  const pill = $("statePill");
  pill.textContent = { idle: "Idle", starting: "Starting…", running: "● Live", stopping: "Stopping…" }[st.state] || st.state;
  pill.className = "pill" + (running ? " on" : busy ? " warn" : "");
  const btn = $("startBtn");
  btn.textContent = running ? "■ Stop" : "▶ Start";
  btn.className = "btn big " + (running ? "danger" : "primary");
  btn.disabled = busy;
  $("device").disabled = running || busy;
  $("testBtn").textContent = st.mic_test ? "■ Stop test" : "🎤 Test level";
  $("testBtn").disabled = running || busy;
  if (st.costs) { costs = st.costs; renderCost(); }
  renderViewers(st.viewers, st.listeners);
  if (st.error) showError(st.error);

  // setup hints
  const hints = [];
  if (st.outdated) hints.push("Tarjuman was updated. To finish, close its black window and start it again.");
  if (!st.key.set) hints.push("① Add your OpenRouter key on the Settings tab.");
  if (st.references && st.references !== "ready") hints.push("Quran/hadith data: " + st.references);
  $("setupBox").textContent = hints.join("  ");
  $("setupBox").classList.toggle("show", hints.length > 0);

  // key
  const k = st.key;
  let ktxt = k.set ? `Saved: ${k.masked}` : "No key saved yet.";
  if (k.info) {
    const i = k.info;
    if (i.limit_remaining !== undefined && i.limit_remaining !== null) ktxt += ` · remaining on this key: $${Number(i.limit_remaining).toFixed(2)}`;
    if (i.usage !== undefined) ktxt += ` · used so far: $${Number(i.usage).toFixed(3)}`;
  }
  if (k.error) ktxt += ` · ⚠ ${k.error}`;
  $("keyState").textContent = ktxt;

  // settings → form (don't clobber the field being edited)
  fillSettings(st.settings);
  renderShare(st.share);
  renderJobs(st.jobs || []);
  $("refStatus").textContent = st.references === "ready" ? "Quran and hadith data loaded." : "Data: " + st.references;
}

function renderCost() {
  if (!costs) return;
  $("costPill").textContent = money(costs.total);
  $("costPill").title = `Speech recognition ${money(costs.stt)} · translation ${money(costs.translation)} · voice ${money(costs.voice)} · ${fmtDuration(costs.audio_s)} of speech`;
}

let viewersNow = {};
function langNames() { return Object.fromEntries([{ code: "ar", name: "Arabic" }].concat(options ? options.languages : []).map((l) => [l.code, l.name])); }

// The languages new sentences are translated into (mirrors the server).
function activeLangs() {
  if (!S) return [];
  const s = S.settings;
  if (s.language_mode === "fixed") return S.main_languages;
  const watched = Object.entries(viewersNow).filter(([, n]) => n > 0).map(([c]) => c).sort();
  return [...new Set([...S.main_languages, ...S.screen_languages, ...watched])];
}

function renderLangSummary() {
  if (!S || !options) return;
  const s = S.settings, names = langNames();
  const list = (codes, sep = " · ") => codes.map((c) => names[c] || c).join(sep);
  let txt = s.language_mode === "fixed"
    ? `Phones can choose: ${list(S.main_languages)}`
    : `Speaker talks in: ${names[s.spoken_language] || "Arabic"}\nAlways translated: ${list(S.main_languages)}\nPhones can choose any of the 35 languages.`;
  const extra = activeLangs().filter((c) => !S.main_languages.includes(c));
  if (extra.length) txt += "\nAlso translating now: " + extra.map((c) => `${names[c] || c} (📱 ${viewersNow[c] || 0})`).join(" · ");
  txt += `\nProjector: ${list(S.screen_languages, " + ")}`;
  $("langSummary").textContent = txt;
}

function renderViewers(v, listening) {
  v = v || {};
  listening = listening || {};
  viewersNow = v;
  renderLangSummary();
  const total = Object.values(v).reduce((a, b) => a + b, 0);
  const ears = Object.values(listening).reduce((a, b) => a + b, 0);
  $("viewersPill").textContent = "📱 " + total + (ears ? "  🎧 " + ears : "");
  const box = $("viewers");
  box.replaceChildren();
  if (!total) { box.textContent = "Nobody yet."; return; }
  const names = Object.fromEntries((options ? options.languages : []).map((l) => [l.code, l.name]));
  for (const [code, n] of Object.entries(v).sort((a, b) => b[1] - a[1]))
    box.append(el("div", { text: `${names[code] || code}: ${n}` + (listening[code] ? ` (🎧 ${listening[code]} listening)` : "") }));
}

// ---------------------------------------------------------- settings
let settingsFilled = false;
function fillSettings(s) {
  if (!options) return;
  fillVoices(s);
  for (const input of document.querySelectorAll("[data-setting]")) {
    if (document.activeElement === input) continue;
    const v = s[input.id];
    if (input.type === "checkbox") input.checked = !!v;
    else input.value = v ?? "";
  }
  $("fontVal").textContent = s.screen_font_px;
  $("linesVal").textContent = s.screen_lines;
  $("pauseVal").textContent = s.pause_ms;
  $("maxVal").textContent = s.max_segment_s;
  for (const cb of $("langGrid").querySelectorAll("input")) cb.checked = s.languages.includes(cb.value);
  renderScreenLangs(s);
  renderBatchLangs(s);
  for (const r of document.querySelectorAll('input[name="langmode"]')) r.checked = r.value === s.language_mode;
  $("langGridLabel").textContent = s.language_mode === "fixed"
    ? "Languages phones can choose:"
    : "Always translated, even when nobody is reading them (they come first on phones, and are saved in History):";
  renderLangSummary();
  for (const r of document.querySelectorAll('input[name="share"]')) r.checked = r.value === s.share_mode;
  settingsFilled = true;
}

function renderScreenLangs(s) {
  const box = $("screenLangs");
  const names = Object.fromEntries(options.languages.map((l) => [l.code, l.name]));
  box.replaceChildren();
  for (const code of s.languages) {
    const cb = el("input", { type: "checkbox", value: code });
    cb.checked = s.screen_languages.includes(code);
    cb.addEventListener("change", () => {
      let sel = [...box.querySelectorAll("input:checked")].map((i) => i.value);
      if (sel.length > 2) { cb.checked = false; return; }
      if (!sel.length) { cb.checked = true; return; }
      save({ screen_languages: sel });
    });
    box.append(el("label", { class: "check" }, cb, " " + (names[code] || code)));
  }
}

function renderBatchLangs(s) {
  const box = $("batchLangs");
  if (box.dataset.filled) return;
  const names = Object.fromEntries(options.languages.map((l) => [l.code, l.name]));
  for (const code of s.languages) {
    const cb = el("input", { type: "checkbox", value: code });
    cb.checked = true;
    box.append(el("label", { class: "check" }, cb, " " + (names[code] || code)));
  }
  box.dataset.filled = "1";
}

let saveTimer = null;
let pending = {};
function save(patch, delay = 0) {
  Object.assign(pending, patch);
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    const p = pending; pending = {};
    await act(async () => applyState(await api("/api/settings", { method: "POST", body: p })));
  }, delay);
}

function fillSelect(sel, list) {
  sel.replaceChildren();
  for (const m of list) sel.append(el("option", { value: m.id, text: m.label }));
}

// Models: the built-in ones plus those added by name.
function fillModels() {
  const lists = { stt_model: options.stt_models, translation_model: options.translation_models, voice_model: options.voice_models };
  const box = $("customModels");
  box.replaceChildren();
  for (const [id, list] of Object.entries(lists)) {
    fillSelect($(id), list);
    for (const m of list.filter((x) => x.custom))
      box.append(el("div", { class: "row", style: "margin-top:6px" }, el("span", { text: m.label }),
        el("button", { class: "btn small", text: "Remove", "aria-label": `Remove ${m.label}`, onclick: () => changeModels("/api/models/remove", { id: m.id }) })));
  }
}

// A voice model added by name has its own list of voices.
function fillVoices(s) {
  const m = options.voice_models.find((x) => x.id === s.voice_model);
  const own = !!(m && m.custom);
  $("voiceGenderField").hidden = own;
  $("voiceNameField").hidden = !own || !m.voices.length;
  const sel = $("voice_name");
  if (own && sel.dataset.model !== m.id) {
    fillSelect(sel, [{ id: "", label: "Default" }, ...m.voices.map((v) => ({ id: v, label: v }))]);
    sel.dataset.model = m.id;
  }
}

async function changeModels(path, body) {
  const msg = $("modelMsg");
  $("addModel").disabled = true;
  msg.textContent = "Checking with OpenRouter…";
  try {
    const r = await api(path, { method: "POST", body });
    options = { ...options, ...r.options };
    fillModels();
    applyState(await api("/api/state"));
    msg.textContent = r.message;
    $("modelName").value = "";
  } catch (e) { msg.textContent = "⚠ " + e.message; }
  finally { $("addModel").disabled = false; }
}
$("addModel").addEventListener("click", () => changeModels("/api/models", { name: $("modelName").value }));
$("modelName").addEventListener("keydown", (e) => { if (e.key === "Enter") $("addModel").click(); });
$("modelName").addEventListener("focus", async () => {
  if ($("modelCatalog").childElementCount) return;
  const { models } = await api("/api/models/catalog");
  $("modelCatalog").replaceChildren(...models.map((m) => el("option", { value: m.id, text: `${m.label} (${m.kind})` })));
});

function buildSettingsForm() {
  fillModels();
  fillSelect($("spoken_language"), [{ id: "ar", label: "Arabic" }, ...options.languages.map((l) => ({ id: l.code, label: l.name }))]);
  const grid = $("langGrid");
  for (const l of options.languages) {
    const cb = el("input", { type: "checkbox", value: l.code });
    cb.addEventListener("change", () => {
      const sel = [...grid.querySelectorAll("input:checked")].map((i) => i.value);
      if (!sel.length) { cb.checked = true; return; }
      save({ languages: sel });
    });
    grid.append(el("label", { class: "check" }, cb, ` ${l.name} `, el("small", { text: (l.native !== l.name ? l.native : "") + (l.quran ? " 📖" : "") })));
  }
  for (const input of document.querySelectorAll("[data-setting]")) {
    const ev = input.type === "range" || input.type === "text" ? "input" : "change";
    input.addEventListener(ev, () => {
      let v = input.type === "checkbox" ? input.checked : input.value;
      if (input.type === "range" || input.type === "number") v = Number(v);
      if (input.id === "screen_font_px") $("fontVal").textContent = v;
      if (input.id === "screen_lines") $("linesVal").textContent = v;
      if (input.id === "pause_ms") $("pauseVal").textContent = v;
      if (input.id === "max_segment_s") $("maxVal").textContent = v;
      save({ [input.id]: v }, ev === "input" ? 400 : 0);
    });
  }
  for (const r of document.querySelectorAll('input[name="share"]'))
    r.addEventListener("change", () => save({ share_mode: r.value }));
  for (const r of document.querySelectorAll('input[name="langmode"]'))
    r.addEventListener("change", () => save({ language_mode: r.value }));
}

// ------------------------------------------------------------ devices
async function loadDevices() {
  const d = await api("/api/devices");
  const sel = $("device");
  sel.replaceChildren();
  const mics = d.devices.filter((x) => x.kind === "mic");
  const loops = d.devices.filter((x) => x.kind === "loopback");
  const group = (label, list) => {
    if (!list.length) return;
    const g = el("optgroup", { label });
    for (const x of list) g.append(el("option", { value: x.id, text: x.name + (x.default ? "  (default)" : "") }));
    sel.append(g);
  };
  group("Microphones", mics);
  group("This computer's sound (for testing with videos)", loops);
  const fallback = (mics.find((m) => m.default) || mics[0] || {}).id;
  const selected = d.devices.some((x) => x.id === d.selected) ? d.selected : fallback;
  if (selected) sel.value = selected;
}
$("device").addEventListener("change", (e) => save({ input_device: e.target.value }));
$("refreshDevices").addEventListener("click", () => act(loadDevices));

// ----------------------------------------------------------- controls
$("startBtn").addEventListener("click", () => act(async () => {
  if (S && S.state === "running") applyState(await api("/api/stop", { method: "POST" }));
  else {
    if ($("device").value && S && $("device").value !== S.settings.input_device)
      await api("/api/settings", { method: "POST", body: { input_device: $("device").value } });
    applyState(await api("/api/start", { method: "POST" }));
  }
}));
$("testBtn").addEventListener("click", () => act(async () => {
  applyState(await api(S && S.mic_test ? "/api/mictest/stop" : "/api/mictest/start", { method: "POST" }));
}));
$("annShow").addEventListener("click", () => act(() => api("/api/announce", { method: "POST", body: { text: $("annText").value, seconds: Number($("annSecs").value) } })));
$("annClear").addEventListener("click", () => act(() => api("/api/announce", { method: "POST", body: { text: "", seconds: 0 } })));
$("clearScreen").addEventListener("click", () => act(() => api("/api/clear", { method: "POST" })));
$("demoBtn").addEventListener("click", () => act(() => api("/api/demo", { method: "POST" })));

// --------------------------------------------------------------- key
$("saveKey").addEventListener("click", () => act(async () => {
  const key = $("keyInput").value.trim();
  if (!key) return;
  $("saveKey").disabled = true;
  try { applyState(await api("/api/key", { method: "POST", body: { key } })); $("keyInput").value = ""; }
  finally { $("saveKey").disabled = false; }
}));
$("refreshKey").addEventListener("click", () => act(async () => applyState(await api("/api/key/refresh", { method: "POST" }))));
$("removeKey").addEventListener("click", () => act(async () => applyState(await api("/api/key", { method: "DELETE" }))));

// ------------------------------------------------------------ sharing
let qrFor = null;
function renderShare(sh) {
  $("shareUrl").textContent = sh.url || (sh.mode === "off" ? "Sharing is off." : "Preparing link…");
  const ts = $("tunnelStatus");
  if (sh.mode === "internet") {
    ts.hidden = false;
    ts.textContent = { on: "online", starting: "connecting…", error: sh.tunnel_error || "error", off: "off" }[sh.tunnel] || sh.tunnel;
    ts.className = "pill" + (sh.tunnel === "on" ? " on" : " warn");
  } else ts.hidden = true;
  $("openUrl").href = sh.url || "#";
  const img = $("qrPreview");
  if (sh.url && qrFor !== sh.url) { img.src = "/api/qr.svg?u=" + encodeURIComponent(sh.url); qrFor = sh.url; }
  img.hidden = !sh.url;
}
$("copyUrl").addEventListener("click", () => { if (S && S.share.url) navigator.clipboard.writeText(S.share.url); });

// --------------------------------------------------------------- feed
function renderFeed() {
  const feed = $("feed");
  const lines = store.list();
  if (!lines.length) return;
  const always = S ? S.main_languages : [];
  feed.replaceChildren();
  for (const ln of lines.slice(-120)) {
    const box = el("div", { class: "fl" });
    if (ln.pending) { box.append(pendingDots()); feed.append(box); continue; }
    box.append(el("div", { class: "ar", dir: !S || RTL_LANGS.has(S.settings.spoken_language) ? "rtl" : "ltr", text: ln.ar }));
    if (ln.refs && ln.refs.length) {
      const chips = el("div");
      for (const r of ln.refs) chips.append(refChip(r, "en"));
      box.append(chips);
    }
    const trs = el("div", { class: "trs" });
    for (const code of [...new Set([...always, ...Object.keys(ln.tr)])]) {
      const tr = ln.tr[code];
      trs.append(el("div", { dir: RTL_LANGS.has(code) ? "rtl" : "ltr" }, el("b", { text: code }), " ", tr ? (tr.official ? "📖 " : "") + tr.text : pendingDots()));
    }
    box.append(trs);
    if (ln.stt_latency) box.append(el("div", { class: "meta", text: `${fmtDuration(ln.start_s || 0)} · heard in ${ln.stt_latency}s` }));
    feed.append(box);
  }
  if (feedFollow) feed.scrollTop = feed.scrollHeight;
  $("feedInfo").textContent = `· ${lines.filter((l) => !l.pending).length} lines`;
}
$("feed").addEventListener("scroll", () => {
  const f = $("feed");
  feedFollow = f.scrollTop + f.clientHeight >= f.scrollHeight - 40;
}, { passive: true });
let feedQueued = false;
function queueFeed() {
  if (feedQueued) return;
  feedQueued = true;
  requestAnimationFrame(() => { feedQueued = false; renderFeed(); });
}

// -------------------------------------------------------------- level
function showLevel(db, speech) {
  // -60 dB → 0 %, -6 dB → 100 %
  const pct = Math.max(0, Math.min(100, ((db + 60) / 54) * 100));
  lastLevel = pct;
  $("meter").style.width = pct + "%";
  $("meterDb").textContent = db <= -119 ? "silence" : `${db.toFixed(0)} dB`;
  $("speechInd").textContent = speech ? "● speech" : "";
}
setInterval(() => { if (S && S.state !== "running" && !S.mic_test && lastLevel) showLevel(-120, false); }, 1500);

// --------------------------------------------------------------- jobs
function renderJobs(jobs) {
  const tb = $("jobs");
  tb.replaceChildren();
  if (!jobs.length) { tb.append(el("tr", {}, el("td", { colspan: 3, class: "muted", text: "No recordings processed yet." }))); return; }
  for (const j of jobs) {
    const status = el("td");
    if (j.status === "done") status.append(`✓ ${fmtDuration(j.duration_s)} · ${money(j.cost)}`);
    else if (j.status === "error") status.append(el("span", { style: "color:var(--danger)", text: "⚠ " + j.message }));
    else status.append(el("div", { text: j.message || j.status }), el("div", { class: "progress" }, el("i", { style: `width:${Math.round(j.progress * 100)}%` })));
    const files = el("td");
    for (const name of j.outputs || []) {
      const label = name.split(".").slice(-2).join(".");
      files.append(el("a", { class: "btn small", href: `/api/batch/${j.id}/${encodeURIComponent(name)}`, download: name, text: label }), " ");
    }
    tb.append(el("tr", {}, el("td", { text: j.filename }), status, files));
  }
}
function upsertJob(job) {
  if (!S) return;
  const jobs = (S.jobs || []).filter((j) => j.id !== job.id);
  jobs.unshift(job);
  jobs.sort((a, b) => b.created - a.created);
  S.jobs = jobs;
  renderJobs(jobs);
}
$("batchStart").addEventListener("click", () => act(async () => {
  const f = $("batchFile").files[0];
  if (!f) throw new Error("Choose an audio or video file first.");
  const langs = [...$("batchLangs").querySelectorAll("input:checked")].map((i) => i.value);
  const form = new FormData();
  form.append("file", f);
  form.append("langs", langs.join(","));
  $("batchStart").disabled = true;
  try { upsertJob(await api("/api/batch", { method: "POST", form })); $("batchFile").value = ""; }
  finally { $("batchStart").disabled = false; }
}));

// ------------------------------------------------------------ history
async function loadSessions() {
  const { sessions } = await api("/api/sessions");
  const tb = $("sessions");
  tb.replaceChildren();
  if (!sessions.length) { tb.append(el("tr", {}, el("td", { colspan: 5, class: "muted", text: "No sessions yet." }))); return; }
  for (const s of sessions) {
    const exp = el("td");
    for (const code of [...new Set([s.spoken || "ar", ...s.languages])]) {
      exp.append(
        el("a", { class: "btn small", href: `/api/sessions/${s.id}/export?lang=${code}&fmt=txt`, text: `${code} .txt` }), " ",
        el("a", { class: "btn small", href: `/api/sessions/${s.id}/export?lang=${code}&fmt=srt`, text: `.srt` }), "  ",
      );
    }
    const d = new Date(s.started * 1000);
    tb.append(el("tr", {},
      el("td", { text: d.toLocaleString() }),
      el("td", { text: fmtDuration(s.duration_s) }),
      el("td", { text: String(s.lines) }),
      el("td", { text: money(s.cost) }),
      exp));
  }
}

// ---------------------------------------------------------- websocket
connectWS("/ws/admin", {
  onState(on) { if (!on) { const p = $("statePill"); p.textContent = "Disconnected — is Tarjuman still running?"; p.className = "pill warn"; } },
  onMessage(msg) {
    switch (msg.t) {
      case "state": applyState(msg); return;
      case "level": showLevel(msg.db, msg.speech); return;
      case "costs": costs = msg.costs; renderCost(); return;
      case "viewers": renderViewers(msg.viewers, msg.listeners); return;
      case "error": showError(msg.msg); return;
      case "job": upsertJob(msg.job); return;
      case "config": return;
      case "announce": return;
    }
    if (store.apply(msg)) queueFeed();
  },
});

// --------------------------------------------------------------- boot
(async () => {
  options = await api("/api/options");
  buildSettingsForm();
  if (S) applyState(S);
  await act(loadDevices);
  const page = location.hash.slice(1);
  if (page && $("page-" + page)) switchPage(page);
  if (S && !S.key.set) switchPage("settings");
})();
