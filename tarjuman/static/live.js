// Attendee phone page.
"use strict";

const I18N = {
  ar: { title: "ترجمة مباشرة", waiting: "في انتظار بدء الخطبة…\nستظهر الترجمة هنا تلقائيًا.", showAr: "إظهار العربية", live: "↓ مباشر", note: "ترجمة بالذكاء الاصطناعي وقد تحتوي أخطاء.", listen: "استمع", stop: "إيقاف", earphones: "يُرجى استعمال سماعات الأذن", next: "يبدأ الصوت مع الجملة التالية…", resume: "اضغط للمتابعة" },
  en: { title: "Live translation", waiting: "Waiting for the khutbah to start…\nThe translation appears here automatically.", showAr: "Show Arabic", live: "↓ Live", note: "AI translation — may contain mistakes. 📖 = published Quran translation.", listen: "Listen", stop: "Stop", earphones: "Please use earphones", next: "The voice starts with the next sentence…", resume: "Tap to continue" },
  de: { title: "Live-Übersetzung", waiting: "Warten auf den Beginn der Khutba…\nDie Übersetzung erscheint hier automatisch.", showAr: "Arabisch anzeigen", live: "↓ Live", note: "KI-Übersetzung – kann Fehler enthalten. 📖 = veröffentlichte Koranübersetzung.", listen: "Anhören", stop: "Stopp", earphones: "Bitte Kopfhörer benutzen", next: "Die Stimme beginnt mit dem nächsten Satz…", resume: "Zum Fortsetzen tippen" },
  fr: { title: "Traduction en direct", waiting: "En attente du début du sermon…\nLa traduction s'affichera ici automatiquement.", showAr: "Afficher l'arabe", live: "↓ Direct", note: "Traduction par IA — peut contenir des erreurs. 📖 = traduction publiée du Coran.", listen: "Écouter", stop: "Arrêter", earphones: "Utilisez des écouteurs, s'il vous plaît", next: "La voix commence à la prochaine phrase…", resume: "Touchez pour reprendre" },
  es: { title: "Traducción en directo", waiting: "Esperando a que empiece el sermón…\nLa traducción aparecerá aquí automáticamente.", showAr: "Mostrar árabe", live: "↓ Directo", note: "Traducción por IA: puede contener errores. 📖 = traducción publicada del Corán.", listen: "Escuchar", stop: "Parar", earphones: "Usa auriculares, por favor", next: "La voz empieza con la próxima frase…", resume: "Toca para continuar" },
  nl: { title: "Live vertaling", waiting: "Wachten tot de khutbah begint…\nDe vertaling verschijnt hier automatisch.", showAr: "Arabisch tonen", live: "↓ Live", note: "AI-vertaling – kan fouten bevatten. 📖 = gepubliceerde Koranvertaling.", listen: "Luisteren", stop: "Stop", earphones: "Gebruik a.u.b. oortjes", next: "De stem begint bij de volgende zin…", resume: "Tik om door te gaan" },
  tr: { title: "Canlı çeviri", waiting: "Hutbenin başlaması bekleniyor…\nÇeviri burada otomatik olarak görünecek.", showAr: "Arapçayı göster", live: "↓ Canlı", note: "Yapay zekâ çevirisi — hata içerebilir. 📖 = yayımlanmış Kur'an meali.", listen: "Dinle", stop: "Durdur", earphones: "Lütfen kulaklık kullanın", next: "Ses bir sonraki cümleyle başlayacak…", resume: "Devam etmek için dokunun" },
  bs: { title: "Prijevod uživo", waiting: "Čeka se početak hutbe…\nPrijevod će se ovdje pojaviti automatski.", showAr: "Prikaži arapski", live: "↓ Uživo", note: "AI prijevod – može sadržavati greške. 📖 = objavljeni prijevod Kur'ana.", listen: "Slušaj", stop: "Zaustavi", earphones: "Molimo koristite slušalice", next: "Glas počinje sa sljedećom rečenicom…", resume: "Dodirnite za nastavak" },
  sq: { title: "Përkthim i drejtpërdrejtë", waiting: "Në pritje të fillimit të hutbes…\nPërkthimi do të shfaqet këtu automatikisht.", showAr: "Shfaq arabishten", live: "↓ Live", note: "Përkthim me AI – mund të ketë gabime. 📖 = përkthim i botuar i Kuranit.", listen: "Dëgjo", stop: "Ndalo", earphones: "Ju lutemi përdorni kufje", next: "Zëri fillon me fjalinë tjetër…", resume: "Prekni për të vazhduar" },
  ur: { title: "براہِ راست ترجمہ", waiting: "خطبہ شروع ہونے کا انتظار…\nترجمہ یہاں خود بخود ظاہر ہوگا۔", showAr: "عربی دکھائیں", live: "↓ براہِ راست", note: "اے آئی ترجمہ — غلطیاں ہو سکتی ہیں۔ 📖 = شائع شدہ ترجمۂ قرآن", listen: "سنیں", stop: "بند کریں", earphones: "براہِ کرم ایئرفون استعمال کریں", next: "آواز اگلے جملے سے شروع ہوگی…", resume: "جاری رکھنے کے لیے دبائیں" },
  fa: { title: "ترجمه زنده", waiting: "در انتظار شروع خطبه…\nترجمه به‌طور خودکار اینجا نمایش داده می‌شود.", showAr: "نمایش عربی", live: "↓ زنده", note: "ترجمه هوش مصنوعی — ممکن است اشتباه داشته باشد. 📖 = ترجمه منتشرشده قرآن", listen: "گوش دادن", stop: "توقف", earphones: "لطفاً از هدفون استفاده کنید", next: "صدا از جمله بعدی شروع می‌شود…", resume: "برای ادامه لمس کنید" },
  id: { title: "Terjemahan langsung", waiting: "Menunggu khutbah dimulai…\nTerjemahan akan muncul di sini secara otomatis.", showAr: "Tampilkan bahasa Arab", live: "↓ Langsung", note: "Terjemahan AI — mungkin ada kesalahan. 📖 = terjemahan Al-Qur'an yang diterbitkan.", listen: "Dengarkan", stop: "Berhenti", earphones: "Mohon gunakan earphone", next: "Suara dimulai pada kalimat berikutnya…", resume: "Ketuk untuk melanjutkan" },
  ms: { title: "Terjemahan langsung", waiting: "Menunggu khutbah bermula…\nTerjemahan akan muncul di sini secara automatik.", showAr: "Tunjuk bahasa Arab", live: "↓ Langsung", note: "Terjemahan AI — mungkin terdapat kesilapan. 📖 = terjemahan al-Quran yang diterbitkan.", listen: "Dengar", stop: "Berhenti", earphones: "Sila gunakan fon telinga", next: "Suara bermula pada ayat seterusnya…", resume: "Ketik untuk sambung" },
  ru: { title: "Перевод в реальном времени", waiting: "Ожидание начала хутбы…\nПеревод появится здесь автоматически.", showAr: "Показать арабский", live: "↓ Сейчас", note: "Перевод ИИ — возможны ошибки. 📖 = опубликованный перевод Корана.", listen: "Слушать", stop: "Стоп", earphones: "Пожалуйста, используйте наушники", next: "Голос начнётся со следующего предложения…", resume: "Нажмите, чтобы продолжить" },
  bn: { title: "সরাসরি অনুবাদ", waiting: "খুতবা শুরু হওয়ার অপেক্ষায়…\nঅনুবাদ এখানে স্বয়ংক্রিয়ভাবে দেখা যাবে।", showAr: "আরবি দেখান", live: "↓ লাইভ", note: "এআই অনুবাদ — ভুল থাকতে পারে। 📖 = প্রকাশিত কুরআন অনুবাদ", listen: "শুনুন", stop: "থামান", earphones: "অনুগ্রহ করে ইয়ারফোন ব্যবহার করুন", next: "পরের বাক্য থেকে কণ্ঠ শুরু হবে…", resume: "চালিয়ে যেতে চাপুন" },
  so: { title: "Turjumaad toos ah", waiting: "Sugitaanka bilowga khudbada…\nTurjumaaddu halkan ayay si toos ah uga muuqan doontaa.", showAr: "Muuji Carabiga", live: "↓ Toos", note: "Turjumaad AI — waxaa ku jiri kara khaladaad. 📖 = turjumaadda Quraanka ee la daabacay.", listen: "Dhageyso", stop: "Jooji", earphones: "Fadlan isticmaal dhego-gashi", next: "Codku wuxuu ka bilaabmayaa jumlada xigta…", resume: "Taabo si aad u sii waddo" },
};

const $ = (id) => document.getElementById(id);
const store = new LineStore(250);
let config = null;
const params = new URLSearchParams(location.search);
const prefs = JSON.parse(localStorage.getItem("tarjuman") || "{}");
let lang = params.get("lang") || prefs.lang || (navigator.language || "en").slice(0, 2);
let showAr = prefs.showAr ?? false;
let fontPx = prefs.fontPx || 21;
let theme = prefs.theme || "dark";
let follow = true;
let announceTimer = null;

function save() { localStorage.setItem("tarjuman", JSON.stringify({ lang, showAr, fontPx, theme })); }
function t(key) { return (I18N[lang] || I18N.en)[key] || I18N.en[key]; }

function applyPrefs() {
  document.documentElement.classList.toggle("light", theme === "light");
  $("main").style.fontSize = fontPx + "px";
  $("showAr").checked = showAr;
  const rtl = RTL_LANGS.has(lang);
  document.documentElement.lang = lang;
  $("title").textContent = t("title");
  $("lblAr").textContent = spoken().code === "ar" ? t("showAr") : spoken().native;
  $("jump").textContent = t("live");
  $("footer").textContent = t("note");
  $("footer").dir = rtl ? "rtl" : "ltr";
  renderListen();
  document.querySelector('meta[name="theme-color"]').content = theme === "light" ? "#f6f4ee" : "#0e1513";
}

// ------------------------------------------------------------- listen
const player = new VoicePlayer(() => { renderListen(); queueRender(); });

function renderListen() {
  const on = player.on, blocked = player.state === "blocked";
  $("listenBar").hidden = !(config && config.voice);
  $("listenBar").dir = RTL_LANGS.has(lang) ? "rtl" : "ltr";
  $("listen").textContent = blocked ? "▶ " + t("resume") : on ? "■ " + t("stop") : "🎧 " + t("listen");
  $("listen").classList.toggle("on", on && !blocked);
  $("listenHint").textContent = on && !blocked && !player.heard ? t("next") : t("earphones");
}

function tellListening() { conn.send({ t: "listen", on: player.on }); }

$("listen").addEventListener("click", () => {
  if (player.state === "on") player.stop(); else player.start();
  tellListening();
});

// The speaker's own words (Arabic unless another spoken language is set).
function spoken() { return (config && config.spoken) || { code: "ar", native: "العربية", rtl: true }; }
function original(ln) { return el("div", { class: "ar", dir: spoken().rtl ? "rtl" : "ltr", lang: spoken().code, text: ln.ar }); }

let serverLang = null; // the language the server is sending us

function fillLanguages() {
  const sel = $("lang");
  sel.replaceChildren();
  let divided = false;
  for (const l of config.languages) {
    // main languages first, then a divider, then every other language
    if (!l.main && !divided && sel.options.length) {
      sel.append(el("option", { disabled: true, text: "──────────" }));
      divided = true;
    }
    sel.append(el("option", { value: l.code, text: l.native }));
  }
  const codes = config.language_codes;
  if (!codes.includes(lang)) lang = codes[0] || "en";
  sel.value = lang;
  if (serverLang !== null && serverLang !== lang) { serverLang = lang; conn.send({ t: "lang", lang }); }
}

function render() {
  const main = $("main");
  const lines = store.list().filter((l) => l.pending || l.ar);
  main.replaceChildren();
  if (!lines.length) {
    main.append(el("div", { class: "empty", text: config && config.running ? "…" : t("waiting") }));
    return;
  }
  const rtl = RTL_LANGS.has(lang);
  const now = Date.now();
  lines.forEach((ln, i) => {
    const recent = i >= lines.length - 4;
    const box = el("div", { class: "line" + (recent ? "" : " old") + (ln.id === player.speaking ? " speaking" : "") });
    if (showAr && ln.ar && lang !== spoken().code) box.append(original(ln));
    const tr = ln.tr && ln.tr[lang];
    if (tr && tr.text) {
      box.append(el("div", { class: "tr" + (tr.official ? " official" : ""), dir: rtl ? "rtl" : "ltr", text: tr.text }));
    } else if (ln.pending || (recent && ((config && config.running) || now - (ln.receivedAt || 0) < 15000))) {
      box.append(pendingDots()); // translation on its way
    } else if (!showAr && ln.ar) {
      // said before anyone picked this language: show the Arabic instead
      box.append(original(ln));
    }
    if (ln.refs && ln.refs.length) {
      const chips = el("div");
      for (const r of ln.refs) chips.append(refChip(r, lang));
      box.append(chips);
    }
    main.append(box);
  });
  if (follow) window.scrollTo({ top: document.body.scrollHeight });
}

let renderQueued = false;
function queueRender() {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => { renderQueued = false; render(); });
}

function showAnnouncement(text, seconds) {
  const b = $("announce");
  clearTimeout(announceTimer);
  if (!text) { b.classList.remove("show"); return; }
  b.textContent = text;
  b.classList.add("show");
  if (seconds > 0) announceTimer = setTimeout(() => b.classList.remove("show"), seconds * 1000);
}

const wsPath = location.pathname.startsWith("/preview") ? "/ws/preview" : "/ws/live";
const conn = connectWS(`${wsPath}?lang=${encodeURIComponent(lang)}`, {
  onState(on) { $("conn").classList.toggle("on", on); },
  onMessage(msg) {
    if (msg.t === "voice") { if (msg.lang === lang) player.push(msg); return; }
    if (msg.t === "snapshot") { serverLang = msg.lang; if (player.on) tellListening(); } // also after a reconnect
    if (msg.t === "clear") player.reset();
    if (msg.t === "snapshot" || msg.t === "config") {
      config = msg.config || config;
      if (config) fillLanguages();
      if (config && !config.voice && player.on) player.stop();
      applyPrefs();
    }
    if (msg.t === "announce") { showAnnouncement(msg.text, msg.seconds); return; }
    if (store.apply(msg) || msg.t === "config") queueRender();
  },
});

$("lang").addEventListener("change", (e) => {
  lang = e.target.value; save(); player.reset(); applyPrefs();
  serverLang = lang;
  conn.send({ t: "lang", lang });
});
$("gear").addEventListener("click", () => $("settings").classList.toggle("open"));
$("showAr").addEventListener("change", (e) => { showAr = e.target.checked; save(); queueRender(); });
$("smaller").addEventListener("click", () => { fontPx = Math.max(14, fontPx - 2); save(); applyPrefs(); });
$("bigger").addEventListener("click", () => { fontPx = Math.min(40, fontPx + 2); save(); applyPrefs(); });
$("theme").addEventListener("click", () => { theme = theme === "light" ? "dark" : "light"; save(); applyPrefs(); });
window.addEventListener("scroll", () => {
  const atBottom = window.innerHeight + window.scrollY >= document.body.scrollHeight - 80;
  follow = atBottom;
  $("jump").classList.toggle("show", !atBottom);
}, { passive: true });
$("jump").addEventListener("click", () => { follow = true; window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" }); });
applyPrefs();
