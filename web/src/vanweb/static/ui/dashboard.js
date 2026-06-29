// Shared dashboard widgets. Pure render functions (return HTML strings) plus a
// browser-only `mountDashboard` orchestrator. The render functions are
// source-agnostic and never call fetch — they only format the data they are
// given, so they unit-test in Node with no DOM (plan KTD4/KTD6, requirement R17).
//
// Field names mirror the real API exactly (smart-van web/src/vanweb/app.py and
// demo.py) so the same markup serves the demo and the van:
//   battery: { soc, voltage, power, stale }
//   solar:   { solar_power, charge_state, yield_today, stale }
//   light:   { name, on, level (0..1) }
//   voice:   { transcription: {text}|null, reply: {text}|null }
//   location:{ available, lat, lon, satellites }

import { columnsFor, defaultLayout, nextSize } from "./layout.js";
import { presetToDims, fromGridstackNodes } from "./gridstack-adapter.js";
import { renderTile, tileBody } from "./tiles.js";
import { renderDrilldown, renderCameraDrilldown, renderNetworkDrilldown, renderLocationDrilldown, toggleSeries } from "./drilldown.js";
import { lineChart, energyChart } from "./charts.js";
import { mountMap } from "./map.js";

const DASH = "–"; // en dash placeholder for missing values

/** Format a number with a unit; null/undefined -> placeholder dash. */
export function fmt(v, unit = "") {
  if (v == null || Number.isNaN(v)) return DASH;
  return `${Math.round(v * 10) / 10}${unit}`;
}

const esc = (s) =>
  String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/** A numeric readout in the pixel display font (KTD-2). Pixel font is chosen by
 *  markup convention (`.num`), not element type, so a value reads as a readout
 *  while its label/prose sibling stays body font. */
export function num(v, unit = "") {
  return `<span class="num">${fmt(v, unit)}</span>`;
}

/** Shared button component (KTD-3). When `inert` is true the data-* attributes
 *  the delegated handlers key on are omitted, so a click matches no handler —
 *  the control is present and styled but wires to nothing (no dead listeners,
 *  no no-op stubs). Active buttons carry data-action/data-light/data-on so the
 *  existing toggle wiring still fires. */
export function actionButton({ label, inert = false, action, light, on, variant } = {}) {
  const cls = `btn${variant ? ` ${esc(variant)}` : ""}`;
  if (inert) return `<button type="button" class="${cls}">${esc(label)}</button>`;
  const attrs = [
    action ? `data-action="${esc(action)}"` : "",
    light != null ? `data-light="${esc(light)}"` : "",
    on != null ? `data-on="${on ? 1 : 0}"` : "",
  ].filter(Boolean).join(" ");
  return `<button type="button" class="${cls}"${attrs ? ` ${attrs}` : ""}>${esc(label)}</button>`;
}

const staleFlag = (stale) =>
  stale ? `<span class="stale-flag">stale</span>` : "";

/** Battery widget body (medium/hero stat tier). Numeric values use the pixel
 *  font via `.num`; the voltage/power labels stay body font (KTD-2). */
export function batteryHTML(b) {
  if (!b) return `<div class="empty">no data yet</div>`;
  return `
    <div class="widget__big">${fmt(b.soc, "%")}</div>
    <div class="kv"><span>voltage</span><span>${num(b.voltage, " V")}</span></div>
    <div class="kv"><span>power</span><span>${num(b.power, " W")}</span></div>
    ${staleFlag(b.stale)}`;
}

/** Solar widget body. `charge_state` is prose (body font); the numerics use
 *  `.num` (KTD-2). */
export function solarHTML(s) {
  if (!s) return `<div class="empty">no data yet</div>`;
  return `
    <div class="widget__big">${fmt(s.solar_power, " W")}</div>
    <div class="kv"><span>charge state</span><span>${s.charge_state ? esc(s.charge_state) : DASH}</span></div>
    <div class="kv"><span>yield today</span><span>${num(s.yield_today, " kWh")}</span></div>
    ${staleFlag(s.stale)}`;
}

/** Inert 24h schedule strip for the lights hero (KTD-3). Reserves layout for the
 *  future scheduling engine; carries no data-action, so a click matches no
 *  handler. The 24 hour cells are presentational only. */
function scheduleStrip() {
  const hours = Array.from({ length: 24 }, () => `<span class="sched__hour"></span>`).join("");
  return (
    `<div class="lights-sched" aria-label="light schedule (coming soon)">` +
    `<div class="sched__track">${hours}</div>` +
    `<div class="sched__note">schedule · coming soon</div>` +
    `</div>`
  );
}

/** Lights stat tier (medium/hero): each light is a named on/off toggle — no
 *  dimmer at any size (R12). Hero adds the inert schedule strip. The active
 *  toggle keeps data-light/data-action="toggle" so existing wiring fires (F1). */
export function lightsHTML(lights, { hero = false } = {}) {
  if (!lights || lights.length === 0) return `<div class="empty">no lights</div>`;
  const rows = lights
    .map(
      (l) => `
      <div class="light">
        <div class="light__head">
          <span class="light__name">${esc(l.name)}</span>
          ${actionButton({ label: l.on ? "off" : "on", action: "toggle", light: l.name, on: l.on })}
        </div>
      </div>`
    )
    .join("");
  return `<div class="lights">${rows}</div>${hero ? scheduleStrip() : ""}`;
}

/** Lights compact tier: a single master on/off button reflecting aggregate
 *  state (R11). */
export function lightsMaster(lights) {
  const arr = lights || [];
  if (arr.length === 0) return `<div class="empty">no lights</div>`;
  const anyOn = arr.some((l) => l.on);
  return `<div class="lights-master">${actionButton({ label: anyOn ? "all off" : "all on", action: "lights-all", on: anyOn })}</div>`;
}

/** Voice text pair (heard / reply). Returns strings, not markup. */
export function voiceText(v) {
  return {
    heard: v && v.transcription ? v.transcription.text : DASH,
    reply: v && v.reply ? v.reply.text : DASH,
  };
}

/** Voice stat tier (medium/hero): an inert speak button + the reply area, with
 *  an inert text input at hero. The speak button and input carry no data-action,
 *  reserving layout for the future browser-voice path (R15-R17, KTD-3). The
 *  reply text is escaped (XSS guard). */
export function voiceBody(v, { hero = false } = {}) {
  const { reply } = voiceText(v);
  const hasReply = reply != null && reply !== DASH;
  const speak = actionButton({ label: "speak", inert: true, variant: "voice-speak" });
  const replyArea = `<div class="voice-reply">${hasReply ? esc(reply) : `<span class="empty">no reply yet</span>`}</div>`;
  const input = hero
    ? `<input type="text" class="voice-input" placeholder="type a message" disabled aria-label="message (coming soon)">`
    : "";
  return `<div class="voice">${speak}${replyArea}${input}</div>`;
}

/** Human-readable location line. */
export function locationText(loc) {
  if (!loc || !loc.available) return "GPS unavailable";
  const sats = loc.satellites ?? "?";
  return `${loc.lat.toFixed(5)}, ${loc.lon.toFixed(5)} (${sats} sats)`;
}

// ---- Network tile (U7, R1-R5) ----------------------------------------------

const BYTES_PER_GB = 1_000_000_000; // decimal GB, as MVNO plans bill

/** GB used this cycle from the byte odometer. */
export function usedGb(n) {
  return (n?.cycle_used_bytes ?? 0) / BYTES_PER_GB;
}

/** True when an allowance is set and cycle use has reached 80% of it (R4). */
export function networkWarning(n) {
  if (!n || !n.allowance_gb) return false;
  return usedGb(n) >= 0.8 * n.allowance_gb;
}

/** Usage figure with allowance, e.g. "6.2/15 GB" (medium/hero); falls back to
 *  status when no plan. */
export function networkUsageLabel(n) {
  if (!n || !n.available) return "offline";
  if (!n.allowance_gb) return n.conn_type || "online";
  return `${usedGb(n).toFixed(1)}/${n.allowance_gb} GB`;
}

/** Compact usage figure — the value only, no `/100GB` allowance suffix (R18). */
export function networkUsageCompact(n) {
  if (!n || !n.available) return "offline";
  if (!n.allowance_gb) return n.conn_type || "online";
  return `${usedGb(n).toFixed(1)} GB`;
}

/** Coarse signal strength band from dBm, or null when unknown. */
export function signalBand(dbm) {
  if (dbm == null || Number.isNaN(dbm)) return null;
  return dbm >= -70 ? "good" : dbm >= -85 ? "ok" : "weak";
}

/** Signal line with a coarse strength band; never renders NaN. */
export function signalText(dbm) {
  if (dbm == null || Number.isNaN(dbm)) return DASH;
  return `${dbm} dBm (${signalBand(dbm)})`;
}

/** %-allowance fill bar — the network hero centerpiece that replaces the
 *  time-series chart (KTD-5). Reuses the 80% warning threshold colour. */
function networkFillBar(n) {
  if (!n.allowance_gb) return "";
  const used = usedGb(n);
  const pct = Math.max(0, Math.min(100, Math.round((used / n.allowance_gb) * 100)));
  const warn = networkWarning(n);
  return (
    `<div class="fillbar${warn ? " fillbar--warn" : ""}">` +
    `<div class="fillbar__track"><div class="fillbar__fill" style="width:${pct}%"></div></div>` +
    `<div class="fillbar__label">${num(pct, "%")} of ${n.allowance_gb} GB used</div>` +
    `</div>`
  );
}

/** Network stat tier (medium/hero): usage, signal, and band; hero adds the
 *  %-allowance fill bar in place of a chart (R19/R20). Degrades to a calm
 *  unavailable panel rather than zeros/NaN (R5). */
export function networkHTML(n, { hero = false } = {}) {
  if (!n || !n.available) return offgridHTML("network unavailable");
  const warn = networkWarning(n);
  const label = esc(networkUsageLabel(n));
  const usage = `<div class="widget__big">${warn ? `<span class="net--warn">${label}</span>` : label}</div>`;
  const band = signalBand(n.signal_dbm);
  const signalVal =
    n.signal_dbm == null || Number.isNaN(n.signal_dbm)
      ? DASH
      : `${num(n.signal_dbm, " dBm")}${band ? ` <span class="muted">(${band})</span>` : ""}`;
  // The band slot also carries the link state: a reachable-but-dropped uplink
  // (link_up === false) reads "down" with the warning colour, so a dead 4G link
  // is not mistaken for a healthy one at a glance.
  const bandVal =
    n.link_up === false
      ? `<span class="net--warn">down</span>`
      : n.conn_type
      ? esc(n.conn_type)
      : DASH;
  const stats =
    `<div class="kv"><span>signal</span><span>${signalVal}</span></div>` +
    `<div class="kv"><span>band</span><span>${bandVal}</span></div>`;
  return `${usage}${stats}${hero ? networkFillBar(n) : ""}${staleFlag(n.stale)}`;
}

// ---- Level normalizers (pure; keep the 0..1 contract for setLight) ---------

/** Slider value (0..100) -> level (0..1). */
export function sliderToLevel(value) {
  return Math.max(0, Math.min(1, Number(value) / 100));
}

/** Toggle: currently-on -> 0 (turn off), currently-off -> 1 (turn on). */
export function toggleLevel(isOn) {
  return isOn ? 0 : 1;
}

/** Off-grid panel body for when the van is asleep or a source call fails (R13). */
export function offgridHTML(message = "van is off grid") {
  return `<div class="offgrid"><span class="offgrid__icon">zzz</span>${esc(message)}</div>`;
}

// ---------------------------------------------------------------------------
// Browser-only orchestrator. Not imported by the Node tests (it only touches
// `document` when called). Wires the render functions to a Source and ticks.
// ---------------------------------------------------------------------------

/**
 * Mount the dashboard against a Source.
 * @param {object} opts
 * @param {Document|HTMLElement} [opts.root=document] element/document to query within
 * @param {object} opts.source a Source (FakeSource or ApiSource)
 * @param {object} [opts.intervals] ms: { telemetry, lights, voice, location }
 * @param {(loc:object)=>void} [opts.onLocation] optional map hook (Leaflet, van only)
 * @returns {{stop: () => void}} handle to clear the timers
 */
export function mountDashboard(opts) {
  const root = opts.root || document;
  const source = opts.source;
  const intervals = Object.assign(
    { telemetry: 5000, lights: 0, voice: 2000, location: 30000 },
    opts.intervals || {}
  );
  const $ = (id) => (root.getElementById ? root.getElementById(id) : root.querySelector("#" + id));
  const timers = [];

  const setHTML = (id, html) => { const el = $(id); if (el) el.innerHTML = html; };
  const setText = (id, text) => { const el = $(id); if (el) el.textContent = text; };

  async function refreshTelemetry() {
    try {
      const t = await source.getTelemetry();
      setHTML("battery", batteryHTML(t.battery));
      setHTML("solar", solarHTML(t.solar));
    } catch {
      setHTML("battery", offgridHTML("telemetry off grid"));
      setHTML("solar", offgridHTML("telemetry off grid"));
    }
  }

  async function refreshLights() {
    try {
      const lights = await source.getLights();
      setHTML("lights", lightsHTML(lights));
    } catch {
      setHTML("lights", offgridHTML("lights off grid"));
    }
  }

  async function refreshVoice() {
    try {
      const { heard, reply } = voiceText(await source.getVoice());
      setText("voice-heard", heard);
      setText("voice-reply", reply);
    } catch { /* leave last-known */ }
  }

  async function refreshLocation() {
    try {
      const loc = await source.getLocation();
      setText("loc", locationText(loc));
      if (loc.available && opts.onLocation) opts.onLocation(loc);
    } catch { setText("loc", "location off grid"); }
  }

  // Event delegation for light controls.
  const lightsEl = $("lights");
  if (lightsEl) {
    lightsEl.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-action='toggle']");
      if (!btn) return;
      await source.setLight(btn.dataset.light, toggleLevel(btn.dataset.on === "1"));
      refreshLights();
    });
    lightsEl.addEventListener("change", async (e) => {
      const sl = e.target.closest("[data-action='level']");
      if (!sl) return;
      await source.setLight(sl.dataset.light, sliderToLevel(sl.value));
      refreshLights();
    });
  }

  // Initial paint + intervals.
  refreshTelemetry(); if (intervals.telemetry) timers.push(setInterval(refreshTelemetry, intervals.telemetry));
  refreshLights(); if (intervals.lights) timers.push(setInterval(refreshLights, intervals.lights));
  refreshVoice(); if (intervals.voice) timers.push(setInterval(refreshVoice, intervals.voice));
  refreshLocation(); if (intervals.location) timers.push(setInterval(refreshLocation, intervals.location));

  return { stop: () => timers.forEach(clearInterval) };
}

// ---------------------------------------------------------------------------
// Tile dashboard (U7). The decision logic lives in the pure helpers below so it
// is covered without a DOM (plan KTD4); mountTileDashboard is thin glue that
// wires those helpers to a Source and the grid element. Source-agnostic — it
// only ever talks through the injected Source, never the network directly (R17).
// ---------------------------------------------------------------------------

// Which numeric metrics back each domain's drill-in graphs.
const DOMAIN_METRICS = {
  battery: ["battery.soc", "battery.voltage", "battery.power"],
  solar: ["solar.solar_power", "solar.yield_today"],
  dcdc: ["dcdc.input_voltage", "dcdc.output_voltage"],
};

/** Use a saved layout when present, otherwise the surface's authored default. */
export function layoutOrDefault(maybeLayout, surface) {
  return Array.isArray(maybeLayout) ? maybeLayout : defaultLayout(surface);
}

/** Cache-busted snapshot src, or null when the tab is hidden so the poll is a
 *  no-op and no cellular data is spent in the background (R8). Pure/testable. */
export function nextSnapshotSrc(visibilityState, now) {
  if (visibilityState && visibilityState !== "visible") return null;
  return `/api/camera/snapshot?t=${now}`;
}

/** Gather a domain's series through the Source and render the drill-in (R9, R10). */
export async function buildDrilldown(source, domain, { range = "24h", selected = [] } = {}) {
  const metrics = DOMAIN_METRICS[domain] || [];
  const seriesByMetric = {};
  for (const metric of metrics) {
    const res = await source.getHistory(metric, range);
    seriesByMetric[metric] = (res && res.points) || [];
  }
  // Authored energy view for the electrical domains (R10): solar in, load out
  // (derived from battery discharge), and SoC on one timeline.
  let energy;
  if (domain === "battery" || domain === "solar") {
    const solar = await source.getHistory("solar.solar_power", range);
    const power = await source.getHistory("battery.power", range);
    const soc = await source.getHistory("battery.soc", range);
    energy = {
      solarIn: (solar && solar.points) || [],
      loadOut: ((power && power.points) || []).map(([ts, w]) => [ts, Math.max(0, -w)]),
      soc: (soc && soc.points) || [],
    };
  }
  return renderDrilldown(domain, seriesByMetric, { range, selected, energy });
}

/**
 * Mount the tile dashboard against a Source for one surface ("web" | "kiosk").
 * Renders from the persisted (or default) layout, opens the drill-in on tile
 * tap, and exposes refresh/stop. Drag/move/reflow is owned by Gridstack (the
 * vendored engine, injectable as opts.GridStack / window.GridStack); a tap
 * cycles a tile through the four presets. With no GridStack (the Node tests)
 * the orchestrator renders headless so the non-grid behaviour stays testable.
 */
export async function mountTileDashboard(opts) {
  const root = opts.root || document;
  const source = opts.source;
  const surface = opts.surface || "web";
  const grid = root.getElementById ? root.getElementById("tile-grid") : root.querySelector("#tile-grid");
  const drill = root.getElementById ? root.getElementById("drilldown-root") : root.querySelector("#drilldown-root");
  let layout = [];
  let pending = Promise.resolve();
  const track = (p) => { pending = p; return p; };

  // Drill-in state (F6): the open domain, its time window, and the per-domain
  // set of metrics the matching hero stat tile graphs. `selected` is held here
  // (not per-render) so a chosen series persists across data polls (F6.3).
  let drillDomain = null;
  let drillRange = "24h";
  let selected = Array.isArray(opts.selected) ? [...opts.selected] : [];
  // Stable window for the always-on hero-tile mini charts, independent of the
  // transient drill-in range.
  const HERO_RANGE = "24h";

  const safe = async (fn, fallback) => { try { return await fn(); } catch { return fallback; } };

  async function fetchData() {
    const [t, lights, voice, location, network] = await Promise.all([
      safe(() => source.getTelemetry(), {}),
      safe(() => source.getLights(), []),
      safe(() => source.getVoice(), { transcription: null, reply: null }),
      safe(() => source.getLocation(), { available: false }),
      safe(() => (source.getNetwork ? source.getNetwork() : { available: false }), { available: false }),
    ]);
    return { battery: t.battery, solar: t.solar, lights, voice, location, network, camera: opts.cameraUrl };
  }

  const dataFor = (tile, b) =>
    ({ battery: b.battery, solar: b.solar, lights: b.lights, voice: b.voice, location: b.location, network: b.network, camera: b.camera }[tile.type] ?? null);

  // Router controls are confirm-gated; the confirm fn is injected so tests can
  // assert the gated POST fires only after confirmation (KTD5). Defaults to
  // window.confirm in the browser.
  const confirmFn =
    opts.confirm ||
    (typeof window !== "undefined" && window.confirm ? window.confirm.bind(window) : () => false);

  // Gridstack engine (plan 2026-06-24-001). Injectable for tests; in the browser
  // it is the vendored global. Null in the Node tests, where the orchestrator
  // renders headless and the grid-interaction proofs move to the Chrome pass (U7).
  const GridStackCtor =
    opts.GridStack || (typeof window !== "undefined" ? window.GridStack : null);
  // A real GridStack needs a real DOM node; the test fakes have no appendChild.
  const useGrid = () => !!(GridStackCtor && grid && typeof grid.appendChild === "function");
  let gs = null;
  // Guards the change handler so a programmatic load/reflow during render does
  // not echo back as a redundant save.
  let suppressSave = false;
  // Set briefly after a real Gridstack drag so the trailing click is not mistaken
  // for a tap-to-cycle (Gridstack consumes the pointer events; the click still
  // fires, so this flag is how a drag-end is told apart from a genuine tap).
  let justDragged = false;

  // Per-surface cell height (KTD7): desktop fills a wide viewport with square-ish
  // cells; web/kiosk keep today's proportions. Tuned live in the U7 Chrome pass.
  const cellHeightFor = (s) => (s === "desktop" ? 160 : s === "kiosk" ? 150 : 120);
  // Gap between cells, matching --s2 in design-system.css. Gridstack applies it
  // as a margin (half each side) so the rendered gutter is the same 16px.
  const GRID_GAP_PX = 16;

  const isEditing = () => !!(grid && grid.classList && grid.classList.contains("is-editing"));
  const STAT = new Set(["battery", "solar", "lights", "voice", "network"]);
  const mountMapFn = opts.mountMap || mountMap;

  const byId = (id) => (root.getElementById ? root.getElementById(id) : root.querySelector("#" + id));
  const setHTML = (id, html) => { const el = byId(id); if (el) el.innerHTML = html; };

  // Live widgets persist across polls (KTD7): the map is mounted once here and
  // only has its marker moved by updateData, never re-created.
  let mapWidget = null;
  // The fullscreen location drill-in's Leaflet instance (U7); torn down on close
  // so an open/close cycle never leaks a map.
  let drillMap = null;

  /** Wrap one tile as a Gridstack item: the gs-* attributes carry the placement
   *  Gridstack reads on init, the inner `.tile` is the unchanged tiles.js body. */
  function itemHTML(tile, data) {
    const { w, h } = presetToDims(tile.size);
    return (
      `<div class="grid-stack-item" gs-id="${esc(tile.id)}" ` +
      `gs-x="${tile.col}" gs-y="${tile.row}" gs-w="${w}" gs-h="${h}">` +
      `<div class="grid-stack-item-content">` +
      renderTile(tile, data, { surface }) +
      `</div></div>`
    );
  }

  /** Serialize Gridstack's live nodes back to the tile model and persist. Fired
   *  by Gridstack after a drag settles (R3/R10); guarded against programmatic
   *  reflows during render so only user moves save. */
  function onGridChange() {
    if (suppressSave || !gs) return;
    layout = fromGridstackNodes(gs.save(false), layout);
    persistLayout();
  }

  /** (Re)attach Gridstack to the freshly rendered items. Gridstack owns position,
   *  drag, live placeholder, and reflow; free resize is always off and drag is
   *  gated on edit mode (tap-to-cycle is the only resize, KTD3). Destroy+init
   *  keeps the swap simple — drags never call this (Gridstack moves in place);
   *  only a structural render does. */
  function initGrid() {
    if (!useGrid()) return; // headless (tests): nothing to attach
    suppressSave = true;
    if (gs) gs.destroy(false); // keep the DOM; drop stale bindings
    gs = GridStackCtor.init(
      {
        column: columnsFor(surface),
        cellHeight: cellHeightFor(surface),
        margin: GRID_GAP_PX / 2,
        float: false,
      },
      grid
    );
    gs.enableResize(false); // KTD3 — presets only; resize handles never shown
    gs.enableMove(isEditing()); // drag only in edit mode
    gs.on("change", onGridChange);
    // Tell a real drag (position actually changed) apart from a plain click, so
    // the trailing click is only suppressed when a move happened — a zero-move
    // click still cycles the preset (KTD3 tap-to-cycle).
    let dragFrom = null;
    gs.on("dragstart", (_e, el) => {
      const n = el && el.gridstackNode;
      dragFrom = n ? { x: n.x, y: n.y } : null;
    });
    gs.on("dragstop", (_e, el) => {
      const n = el && el.gridstackNode;
      if (dragFrom && n && (n.x !== dragFrom.x || n.y !== dragFrom.y)) {
        justDragged = true;
        setTimeout(() => { justDragged = false; }, 60);
      }
    });
    // Gridstack emits its load/compact `change` burst on a later tick, so clear
    // the guard on a macrotask — otherwise that burst would echo back as a save
    // and (re)persist the just-loaded layout, drifting the store over reloads.
    setTimeout(() => { suppressSave = false; }, 0);
  }

  /** Render the grid + live widgets from the current in-memory `layout`. No
   *  server round-trip — an optimistic edit re-renders through here so the
   *  screen never waits on (or is reverted by) a layout save (KTD3 / F1.3). */
  async function renderStructure() {
    const b = await fetchData();
    if (!grid) return;
    grid.innerHTML = layout.map((t) => itemHTML(t, dataFor(t, b))).join("");
    // Gridstack takes ownership of positioning once the items are in the DOM.
    initGrid();
    // Mount the live map onto its container (web/desktop only; kiosk = coords).
    mapWidget = null;
    if (surface !== "kiosk") {
      const locTile = layout.find((t) => t.type === "location");
      const el = locTile && byId(`map-${locTile.id}`);
      if (el) mapWidget = mountMapFn(el, b.location);
    }
    // Re-apply any selected hero-tile charts onto the fresh mounts (F6.3).
    await applyHeroCharts();
  }

  /** Full (re)build: load the layout from the Source, then render. Runs on
   *  mount and on a surface switch — never on a data poll or an optimistic edit. */
  async function buildStructure() {
    layout = layoutOrDefault(await safe(() => source.getLayout(surface), null), surface);
    return renderStructure();
  }

  /** Persist the current in-memory layout in the background (KTD3 / F2.3). A
   *  save failure logs but never blocks or reverts the on-screen change, so a
   *  flaky /api/layout can never freeze editing again (the F1 failure mode). */
  function persistLayout() {
    try {
      Promise.resolve(source.saveLayout(surface, layout)).catch((err) =>
        console.warn("layout save failed; keeping optimistic view", err)
      );
    } catch (err) {
      console.warn("layout save failed; keeping optimistic view", err);
    }
  }

  // Tab visibility, injectable for tests. A hidden tab gates every snapshot
  // refresh to a no-op so no cellular data is spent in the background (R8/F5.2).
  const visibilityState = () =>
    opts.visibility
      ? opts.visibility()
      : (typeof document !== "undefined" ? document.visibilityState : "visible");

  // Placeholder swapped in for a camera frame that 503s (F5.3).
  const CAMERA_UNAVAILABLE = `<div class="placeholder">camera unavailable</div>`;

  /** Data-only refresh (KTD7): patch tile bodies and the map marker in place so
   *  live widgets survive the poll. Never touches grid.innerHTML. */
  /** Refresh the camera snapshot in place, only while the tab is visible (R8). */
  function refreshCamera(id) {
    const src = nextSnapshotSrc(visibilityState(), Date.now());
    if (!src) return;
    const el = byId(`cam-${id}`);
    if (el) el.src = src;
  }

  // Which energy-chart line each electrical metric drives (KTD-4). A selected
  // battery/solar series only graphs on the hero if it maps to one of these.
  const ENERGY_SERIES = {
    "solar.solar_power": "solarIn",
    "battery.power": "loadOut",
    "battery.soc": "soc",
  };

  /** Build the combined energy view for a battery/solar hero from the selected
   *  metrics that map to an energy line (KTD-4). Returns "" when none map, so the
   *  mount falls back to the empty-slot state. */
  async function heroEnergyChart(metrics) {
    const energy = {};
    for (const m of metrics) {
      const key = ENERGY_SERIES[m];
      if (!key) continue;
      const res = await safe(() => source.getHistory(m, HERO_RANGE), { points: [] });
      let pts = (res && res.points) || [];
      // load out is the discharge half of battery power (KTD-4 / buildDrilldown).
      if (key === "loadOut") pts = pts.map(([ts, w]) => [ts, Math.max(0, -w)]);
      energy[key] = pts;
    }
    if (!energy.solarIn && !energy.loadOut && !energy.soc) return "";
    return energyChart(energy);
  }

  /** Fill a domain's hero stat tile chart mount from the selected metrics for
   *  that domain (F6.3). Empty selection clears the mount. Re-applied after every
   *  body patch so the selection survives a data poll. Battery/solar render the
   *  combined energy view (KTD-4); other domains graph each series on its own. */
  async function renderHeroChart(domain) {
    const tile = layout.find((t) => t.type === domain && t.size === "hero");
    if (!tile) return;
    const el = byId(`chart-${tile.id}`);
    if (!el) return;
    const metrics = selected.filter((m) => m.split(".")[0] === domain);
    if (metrics.length === 0) { el.innerHTML = ""; return; }
    if (domain === "battery" || domain === "solar") {
      el.innerHTML = await heroEnergyChart(metrics);
      return;
    }
    let html = "";
    for (const m of metrics) {
      const res = await safe(() => source.getHistory(m, HERO_RANGE), { points: [] });
      html += lineChart((res && res.points) || []);
    }
    el.innerHTML = html;
  }

  /** Re-apply every selected hero chart (after a structural render or a poll). */
  async function applyHeroCharts() {
    const domains = new Set(selected.map((m) => m.split(".")[0]));
    for (const d of domains) await renderHeroChart(d);
  }

  async function updateData() {
    const b = await fetchData();
    for (const t of layout) {
      if (STAT.has(t.type)) {
        setHTML(`tilebody-${t.id}`, tileBody(t, dataFor(t, b), { surface }));
      } else if (t.type === "location" && mapWidget) {
        mapWidget.update(b.location);
      } else if (t.type === "camera") {
        refreshCamera(t.id);
      }
    }
    // A body patch rewrites the (empty) hero chart mount; refill from selection.
    await applyHeroCharts();
  }

  // Camera drill-in snapshot refresh (F5). Injectable timers keep it testable
  // without a real clock; the interval no-ops while hidden (R8) and is cleared
  // when the drill closes so no cellular data is spent in the background.
  const setIv = opts.setInterval || (typeof setInterval !== "undefined" ? setInterval : null);
  const clearIv = opts.clearInterval || (typeof clearInterval !== "undefined" ? clearInterval : null);
  let camTimer = null;
  let camVisHandler = null;

  function refreshCamDrill() {
    const src = nextSnapshotSrc(visibilityState(), Date.now());
    if (!src) return; // hidden -> no request, no background data (F5.2)
    const el = byId("cam-drill");
    if (el) el.src = src;
  }

  function stopCameraDrill() {
    if (camTimer != null && clearIv) clearIv(camTimer);
    camTimer = null;
    if (camVisHandler && typeof document !== "undefined" && document.removeEventListener) {
      document.removeEventListener("visibilitychange", camVisHandler);
    }
    camVisHandler = null;
  }

  function startCameraDrill() {
    stopCameraDrill();
    refreshCamDrill();
    if (setIv) {
      camTimer = setIv(refreshCamDrill, opts.cameraInterval || 1000);
      if (camTimer && typeof camTimer.unref === "function") camTimer.unref();
    }
    // Repaint the instant the tab comes back; stays a no-op while hidden.
    if (typeof document !== "undefined" && document.addEventListener) {
      camVisHandler = () => refreshCamDrill();
      document.addEventListener("visibilitychange", camVisHandler);
    }
  }

  async function openDrill(type) {
    if (!drill) return;
    // Media tiles get their own drill-in (R9): camera = live snapshot refresh,
    // no charts (F5). Starting the refresh is what makes the view show frames.
    if (type === "camera") { drill.innerHTML = renderCameraDrilldown(); startCameraDrill(); return; }
    // Network drill-in (R6-R10): bespoke, fetched once on open (KTD5) — the
    // consumption chart, the SMS inbox, the info block, and the two controls.
    if (type === "network") {
      stopCameraDrill();
      drillDomain = null; // not a charted-series domain; controls handle clicks
      const [net, smsRes, hist] = await Promise.all([
        safe(() => source.getNetwork(), { available: false }),
        safe(() => source.getSms(), { messages: [] }),
        safe(() => source.getHistory("network.data_used", drillRange), { points: [] }),
      ]);
      drill.innerHTML = renderNetworkDrilldown(
        net, (smsRes && smsRes.messages) || [], (hist && hist.points) || []
      );
      return;
    }
    // Location drill-in (R22, U7): a fullscreen interactive Leaflet map centered
    // on the live position, with pan/zoom and a recenter control. Mounted once on
    // open; torn down on close. Degrades to coords text with no Leaflet (AE8).
    if (type === "location") {
      stopCameraDrill();
      drillDomain = null;
      if (drillMap) { drillMap.remove(); drillMap = null; }
      drill.innerHTML = renderLocationDrilldown();
      const loc = await safe(() => source.getLocation(), { available: false });
      const el = byId("map-drilldown");
      if (el) drillMap = mountMapFn(el, loc, { zoom: 15 });
      return;
    }
    drillDomain = type;
    drill.innerHTML = await buildDrilldown(source, type, { range: drillRange, selected });
  }

  /** Cycle a tile to its next preset size; render optimistically, then persist
   *  in the background (R4/R6, F2.3). The visual change never waits on the save.
   *  Gridstack reflows the new span on the re-render; the settled layout is read
   *  back so the saved positions match what is on screen (R3). */
  async function cycleSize(id) {
    layout = layout.map((t) => (t.id === id ? { ...t, size: nextSize(t.size) } : t));
    await renderStructure();
    if (gs) layout = fromGridstackNodes(gs.save(false), layout);
    persistLayout();
  }

  if (grid) {
    // Tap-to-cycle is the only resize gesture (KTD3). Gridstack consumes the
    // pointer events on draggable items, so the tap is read off the trailing
    // `click`: in edit mode a click that is not the tail of a drag cycles the
    // tile's preset; outside edit mode a tap drills in. A real drag is owned by
    // Gridstack (live placeholder) and persists through its `change` handler.
    grid.addEventListener("click", (e) => {
      const el = e.target.closest && e.target.closest("[data-tile-id]");
      if (!el) return;
      if (isEditing()) {
        if (!justDragged) track(cycleSize(el.dataset.tileId));
        return;
      }
      track(openDrill(el.dataset.type));
    });
  }
  // A camera frame that 503s fires an `error` on the <img>. error does not
  // bubble, so listen in the capture phase and swap the deliberate placeholder
  // in for both the in-tile (cam-*) and drill-in (cam-drill) frames (F5.3).
  const onImgError = (e) => {
    const img = e.target;
    if (!img || (img.tagName && img.tagName !== "IMG")) return;
    const id = img.id || "";
    if (id !== "cam-drill" && id.indexOf("cam-") !== 0) return;
    if ("outerHTML" in img) img.outerHTML = CAMERA_UNAVAILABLE;
  };
  if (grid) grid.addEventListener("error", onImgError, true);

  if (drill) {
    drill.addEventListener("click", (e) => {
      const close = e.target.closest && e.target.closest("[data-action='close-drilldown']");
      if (close) {
        stopCameraDrill();
        if (drillMap) { drillMap.remove(); drillMap = null; }
        drill.innerHTML = "";
        drillDomain = null;
        return;
      }
      // Recenter the location drill-in map on the current position (U7). Re-fetch
      // so a moved van re-centers on its latest fix, not a stale one.
      const recenter = e.target.closest && e.target.closest("[data-action='recenter-map']");
      if (recenter) {
        if (drillMap) {
          track((async () => {
            const loc = await safe(() => source.getLocation(), { available: false });
            drillMap.recenter(loc);
          })());
        }
        return;
      }
      // Range switch (F6.1): re-fetch the open domain at the new window and
      // replace the overlay, preserving the series selection. rangeSwitch marks
      // the active range via aria-pressed on re-render.
      const rangeBtn = e.target.closest && e.target.closest("[data-range]");
      if (rangeBtn && rangeBtn.dataset && drillDomain) {
        drillRange = rangeBtn.dataset.range;
        track((async () => {
          drill.innerHTML = await buildDrilldown(source, drillDomain, { range: drillRange, selected });
        })());
        return;
      }
      // Confirm-gated router controls (R9/R10). The POST fires only after the
      // injected confirm returns truthy; the reboot warning names the loss of
      // the remote view (it drops the uplink the dashboard rides on).
      if (e.target.closest && e.target.closest("[data-action='modem-restart']")) {
        if (confirmFn("Restart the modem? The 4G connection will briefly drop.")) {
          track(Promise.resolve(source.restartModem()).catch((err) => console.warn("modem restart failed", err)));
        }
        return;
      }
      if (e.target.closest && e.target.closest("[data-action='reboot']")) {
        if (confirmFn("Reboot the router? The remote view will be lost for about 1-2 minutes.")) {
          track(Promise.resolve(source.rebootRouter()).catch((err) => console.warn("reboot failed", err)));
        }
        return;
      }
    });
    // Series checkbox (F6.3): toggle which series the matching hero tile graphs.
    drill.addEventListener("change", (e) => {
      const cb = e.target.closest && e.target.closest(".series-toggle__cb");
      if (!cb || !cb.dataset) return;
      const metric = cb.dataset.series;
      if (!metric) return;
      selected = toggleSeries(selected, metric);
      track(renderHeroChart(metric.split(".")[0]));
    });
    drill.addEventListener("error", onImgError, true);
  }

  // Cell sizing is Gridstack's job now (per-surface cellHeight); the media-query
  // remount in the template handles the web<->desktop surface switch.

  await buildStructure();

  // Optional idle refresh: patch data in place only when not editing and no
  // drill-in is open, so polling never clobbers an interaction or a live widget.
  const timers = [];
  if (opts.interval) {
    timers.push(setInterval(() => {
      const editing = grid && grid.classList && grid.classList.contains("is-editing");
      const drilledIn = drill && drill.innerHTML;
      if (!editing && !drilledIn) track(updateData());
    }, opts.interval));
  }

  return {
    settled: () => pending,
    refresh: updateData,
    rebuild: buildStructure,
    toggleEdit: () => {
      if (grid && grid.classList) grid.classList.toggle("is-editing");
      const editing = isEditing();
      if (gs) gs.enableMove(editing); // toggle drag only; resize stays disabled
      return editing;
    },
    stop: () => {
      timers.forEach(clearInterval);
      stopCameraDrill();
      if (drillMap) { drillMap.remove(); drillMap = null; }
      if (gs) gs.destroy(false);
    },
  };
}
