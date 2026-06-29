// Data-source seam for the shared dashboard UI.
//
// The dashboard render functions never talk to the network — they receive a
// `Source` and the data it returns. This is what lets the *same* UI run on the
// public demo (FakeSource, client-side fakes) and on the real van (ApiSource,
// the FastAPI /api/* endpoints). See plan KTD4 / requirement R17.
//
// Source interface (duck-typed; both classes below implement it):
//   getTelemetry() -> Promise<{ battery, solar, ... }>   // null fields when no data
//   getLights()    -> Promise<Array<{ name, on, level }>>// level is 0..1
//   setLight(name, level) -> Promise<{ name, on, level }>// level normalized 0..1
//   getLocation()  -> Promise<{ available, lat, lon, satellites, ... }>
//   getVoice()     -> Promise<{ transcription: {text}|null, reply: {text}|null }>
//   getHistory(metric, range) -> Promise<{ metric, points: [[ts, value], ...] }>
//   getLayout(surface)        -> Promise<Array<tile>>   // saved or surface default
//   saveLayout(surface, layout) -> Promise<Array<tile>>
//   sleepScreen()             -> Promise<{ ok }>         // kiosk only

import { defaultLayout } from "./layout.js";
import { generateHistory, DEMO_NETWORK, DEMO_SMS, DEMO_VOICE } from "./fake-data.js";

/** Talks to the real van over its JSON API. Used by the admin /van view. */
export class ApiSource {
  constructor(base = "") {
    this.base = base; // "" = same origin; the van serves the dashboard itself
  }
  async _json(path, init) {
    const res = await fetch(`${this.base}${path}`, init);
    if (!res.ok) throw new Error(`${path} -> ${res.status}`);
    return res.json();
  }
  getTelemetry() { return this._json("/api/telemetry"); }
  getLights() { return this._json("/api/lights"); }
  setLight(name, level) {
    return this._json(`/api/lights/${encodeURIComponent(name)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ level: Number(level) }),
    });
  }
  getLocation() { return this._json("/api/location"); }
  getVoice() { return this._json("/api/voice"); }
  getHistory(metric, range = "24h") {
    return this._json(
      `/api/history?metric=${encodeURIComponent(metric)}&range=${encodeURIComponent(range)}`
    );
  }
  getLayout(surface) {
    return this._json(`/api/layout/${encodeURIComponent(surface)}`);
  }
  saveLayout(surface, layout) {
    return this._json(`/api/layout/${encodeURIComponent(surface)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(layout),
    });
  }
  sleepScreen() {
    return this._json("/api/screen/sleep", { method: "POST" });
  }
  getNetwork() { return this._json("/api/network"); }
  getSms() { return this._json("/api/network/sms"); }
  restartModem() {
    return this._json("/api/network/modem-restart", { method: "POST" });
  }
  rebootRouter() {
    return this._json("/api/network/reboot", { method: "POST" });
  }
}

/**
 * In-memory source for the public demo. Telemetry comes from an injected
 * generator (the ported demo.py model, supplied in fake-data.js); lights are an
 * in-memory model whose toggles/levels persist for the life of the page. No
 * network access of any kind, so the demo works regardless of van state (AE1).
 */
export class FakeSource {
  constructor({ sample, lights = [], location, layouts = {}, network, sms } = {}) {
    this._sample = sample;                         // () => ({ battery, solar })
    this._lights = lights.map((l) => ({ ...l }));  // own copy
    this._location = location || { available: false };
    this._layouts = { ...layouts };                // in-memory per-surface layouts
    this._network = network || DEMO_NETWORK;       // network status sample
    this._sms = sms || DEMO_SMS;                   // fake inbox, newest first
  }
  async getTelemetry() {
    return this._sample ? this._sample() : { battery: null, solar: null };
  }
  async getLights() {
    return this._lights.map((l) => ({ ...l }));
  }
  async setLight(name, level) {
    const light = this._lights.find((l) => l.name === name);
    if (!light) throw new Error(`unknown light: ${name}`);
    light.level = Math.max(0, Math.min(1, Number(level)));
    light.on = light.level > 0;
    return { name, ...light };
  }
  async getLocation() {
    return this._location;
  }
  async getVoice() {
    return { transcription: { ...DEMO_VOICE.transcription }, reply: { ...DEMO_VOICE.reply } };
  }
  async getHistory(metric, range = "24h") {
    return generateHistory(metric, range);
  }
  async getLayout(surface) {
    const saved = this._layouts[surface];
    return saved ? saved.map((t) => ({ ...t })) : defaultLayout(surface);
  }
  async saveLayout(surface, layout) {
    this._layouts[surface] = layout.map((t) => ({ ...t }));
    return this._layouts[surface].map((t) => ({ ...t }));
  }
  async sleepScreen() {
    return { ok: true }; // no display in the browser demo
  }
  async getNetwork() {
    return { ...this._network };
  }
  async getSms() {
    return { messages: this._sms.map((m) => ({ ...m })) };
  }
  async restartModem() {
    return { ok: true }; // no router in the browser demo
  }
  async rebootRouter() {
    return { ok: true };
  }
}
