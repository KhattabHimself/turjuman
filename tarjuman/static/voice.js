// Plays the spoken translation, one sentence after another.
"use strict";

// One <audio> element does everything: phones only allow sound that starts
// from a tap, and that permission stays with the element that was tapped.
// Between sentences it loops silence, so the phone keeps the page alive.
class VoicePlayer {
  constructor(onChange) {
    this.onChange = onChange;   // called whenever state or speaking changes
    this.state = "off";         // off | on | blocked (needs another tap)
    this.speaking = null;       // id of the sentence being read
    this.heard = false;         // anything played since switching on?
    this.queue = [];
    this.last = -1;             // newest sentence id queued
    this.current = null;
    this.swapping = false;
    this.lock = null;
    this.audio = new Audio();
    this.audio.preload = "auto";
    this.audio.addEventListener("ended", () => this._next());
    this.audio.addEventListener("error", () => { if (this.current) this._next(); });
    this.audio.addEventListener("pause", () => {
      // Paused by a phone call, unplugged earphones or the lock screen.
      if (this.state === "on" && !this.swapping && !this.audio.ended) this._set("blocked");
    });
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") this._keepAwake(); });
    if ("mediaSession" in navigator) {
      try {
        navigator.mediaSession.setActionHandler("play", () => this.start());
        navigator.mediaSession.setActionHandler("pause", () => this.audio.pause());
      } catch {}
    }
  }

  get on() { return this.state !== "off"; }

  // Must be called from a tap.
  start() {
    if (this.state === "off") { this.heard = false; this.reset(); }
    this.state = "on";
    if (this.current && this.audio.src) this._play();
    else this._silence();
    this._keepAwake();
    this._pump();
    this.onChange();
  }

  stop() {
    this.state = "off";
    this.reset();
    this.audio.pause();
    if (this.lock) { this.lock.release().catch(() => {}); this.lock = null; }
    this.onChange();
  }

  // Forget everything queued (another language, new session).
  reset() {
    for (const q of this.queue) q.abort.abort();
    this.queue = [];
    this.last = -1;
    this._release();
    if (this.state === "on") this._silence();
  }

  push({ id, url, seconds }) {
    if (!this.on || id <= this.last) return;
    this.last = id;
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 12000);
    const blob = fetch(url, { signal: abort.signal })
      .then((r) => (r.ok ? r.blob() : null)).catch(() => null).finally(() => clearTimeout(timer));
    this.queue.push({ id, seconds, blob, abort });
    // Hopelessly behind (bad connection, long pause): jump closer to now.
    if (this._waiting() > 60) while (this.queue.length > 1 && this._waiting() > 20) this.queue.shift().abort.abort();
    this._setRate();
    this._pump();
  }

  // ------------------------------------------------------------ inside
  _set(state) { if (this.state !== state) { this.state = state; this.onChange(); } }
  _waiting() { return this.queue.reduce((s, q) => s + q.seconds, 0); }

  // A translation is often longer than the Arabic: read faster to keep up.
  _setRate() {
    const w = this._waiting();
    this.audio.playbackRate = !this.current ? 1 : w > 20 ? 1.35 : w > 6 ? 1.2 : 1.05;
  }

  _pump() { if (this.state === "on" && !this.current) this._next(); }

  async _next() {
    this._release();
    const item = this.queue.shift();
    if (!item) { this._silence(); this.onChange(); return; }
    this.current = item;
    const blob = await item.blob;
    if (this.current !== item) return; // reset meanwhile
    if (!blob) return this._next();
    item.objectUrl = URL.createObjectURL(blob);
    this._load(item.objectUrl, false);
    this.heard = true;
    this.speaking = item.id;
    this.onChange();
  }

  _release() {
    if (this.current && this.current.objectUrl) URL.revokeObjectURL(this.current.objectUrl);
    this.current = null;
    this.speaking = null;
  }

  _silence() {
    if (!VoicePlayer.silence) VoicePlayer.silence = URL.createObjectURL(silentWav(2));
    if (this.audio.src !== VoicePlayer.silence || this.audio.paused) this._load(VoicePlayer.silence, true);
  }

  _load(src, loop) {
    this.swapping = true;
    this.audio.loop = loop;
    this.audio.src = src;
    this._setRate(); // loading resets the speed on some phones
    if (this.state === "on") this._play();
  }

  _play() {
    this.swapping = true;
    this.audio.play().then(
      () => { this.swapping = false; this._setRate(); },
      (e) => {
        if (e.name === "AbortError") return; // replaced by the next sound
        this.swapping = false;
        if (e.name === "NotAllowedError" && this.state === "on") this._set("blocked");
      },
    );
  }

  async _keepAwake() {
    if (!this.on || !navigator.wakeLock || (this.lock && !this.lock.released)) return;
    try {
      this.lock = await navigator.wakeLock.request("screen");
      if (!this.on) { this.lock.release(); this.lock = null; }
    } catch {}
  }
}

function silentWav(seconds) {
  const rate = 8000, n = rate * seconds, b = new DataView(new ArrayBuffer(44 + n * 2));
  const str = (o, s) => [...s].forEach((c, i) => b.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); b.setUint32(4, 36 + n * 2, true); str(8, "WAVEfmt "); b.setUint32(16, 16, true);
  b.setUint16(20, 1, true); b.setUint16(22, 1, true); b.setUint32(24, rate, true); b.setUint32(28, rate * 2, true);
  b.setUint16(32, 2, true); b.setUint16(34, 16, true); str(36, "data"); b.setUint32(40, n * 2, true);
  return new Blob([b], { type: "audio/wav" });
}
