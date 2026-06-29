// Tap-to-drill-in detail view (plan KTD-drilldown, R7/R9/R10).
//
// Pure render: renderDrilldown returns the overlay markup. All of a domain's
// series are graphed with a min/max for the current range, a 1h/24h/7d range
// switch, and checkboxes selecting which series the hero tile graphs (R7). When
// energy data is supplied (battery/solar), the authored energy view is shown
// (R10). The browser orchestrator (dashboard.js) wires the controls; this
// module is source-agnostic and never touches the network (R17).

import { lineChart, energyChart, minMax } from "./charts.js";

export const RANGES = ["1h", "24h", "7d"];

// Display labels for the range buttons (F6.2). The data-range keys stay
// 1h/24h/7d (the API contract); only the visible text is relabelled.
const RANGE_LABELS = { "1h": "1h", "24h": "1d", "7d": "1w" };

const esc = (s) =>
  String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const fmt = (v) => (v == null ? "–" : Math.round(v * 10) / 10);

/**
 * Turn the per-poll byte deltas the history stores (network.data_used) into a
 * running cumulative total in MB, so the consumption graph climbs steadily
 * (total used over the window) instead of showing the noisy per-sample spikes.
 * @param {Array} points [[ts, bytesDelta], ...] ascending by ts
 * @returns {Array} [[ts, cumulativeMB], ...]
 */
function cumulativeMb(points) {
  let total = 0;
  return (points || []).map(([ts, v]) => {
    total += Number(v) || 0;
    return [ts, total / 1e6];
  });
}

/** Add a metric to the selection if absent, remove it if present (R7). */
export function toggleSeries(selected, metric) {
  return selected.includes(metric)
    ? selected.filter((m) => m !== metric)
    : [...selected, metric];
}

function rangeSwitch(current) {
  const buttons = RANGES.map(
    (r) =>
      `<button class="btn" data-range="${r}" aria-pressed="${r === current}">${RANGE_LABELS[r] || r}</button>`
  ).join("");
  return `<div class="range-switch">${buttons}</div>`;
}

function seriesPanel(metric, points, selected) {
  const { min, max } = minMax(points);
  const checked = selected.includes(metric) ? " checked" : "";
  return (
    `<section class="series">` +
    `<h3>${esc(metric)}</h3>` +
    lineChart(points) +
    `<div class="chart__minmax">min ${fmt(min)} / max ${fmt(max)}</div>` +
    `<label class="series-toggle__item">` +
    `<input type="checkbox" class="series-toggle__cb" data-series="${esc(metric)}"${checked}> graph on tile</label>` +
    `</section>`
  );
}

/**
 * Camera drill-in (R9, F5): a larger live view, no charts. Driven from the
 * proven same-origin snapshot path (the one camera path that survives the
 * Cloudflare tunnel), refreshed in place by the orchestrator while open and
 * visible. The addressable `cam-drill` id lets the orchestrator swap the src
 * and replace it with an "unavailable" placeholder on a 503. The MJPEG stream
 * is deliberately not used here (it buffers rather than streams through the
 * tunnel — ADR-028 / KTD5).
 */
export function renderCameraDrilldown() {
  return (
    `<div class="drilldown" role="dialog" aria-label="camera">` +
    `<button class="btn drilldown__close" data-action="close-drilldown">close</button>` +
    `<h2>camera</h2>` +
    `<img class="frame frame--large" id="cam-drill" src="/api/camera/snapshot" alt="live camera">` +
    `</div>`
  );
}

/**
 * Location drill-in (R22, U7): a fullscreen interactive map. The orchestrator
 * mounts Leaflet into the `#map-drilldown` container centered on the van's live
 * position and wires pan/zoom (Leaflet default) plus the recenter control; close
 * tears the map down. With no Leaflet the mount degrades to coordinates text
 * (AE8). Pure render — no map work happens here.
 */
export function renderLocationDrilldown() {
  return (
    `<div class="drilldown drilldown--map" role="dialog" aria-label="location">` +
    `<button class="btn drilldown__close" data-action="close-drilldown">close</button>` +
    `<button class="btn drilldown__recenter" data-action="recenter-map">recenter</button>` +
    `<h2>location</h2>` +
    `<div class="map-drilldown" id="map-drilldown"></div>` +
    `</div>`
  );
}

/** SMS inbox list, newest-first as supplied; bodies are escaped. Empty inbox
 *  renders a calm empty state rather than an error (AE5). */
function smsList(messages) {
  if (!messages || messages.length === 0) {
    return `<div class="empty">no messages</div>`;
  }
  return messages
    .map(
      (m) =>
        `<div class="sms">` +
        `<div class="sms__head"><span class="sms__sender">${esc(m.sender)}</span>` +
        `<span class="sms__time">${esc(m.ts)}</span></div>` +
        `<div class="sms__body">${esc(m.text)}</div>` +
        `</div>`
    )
    .join("");
}

/** Band + radio channel (EARFCN) the modem is camped on, for the info block.
 *  Read-only display; null when the router didn't report a serving cell. */
function channelLabel(c) {
  if (!c) return null;
  const ch = c.earfcn != null ? `ch ${c.earfcn}` : null;
  return [c.band || null, ch].filter(Boolean).join(" · ") || null;
}

/** Diagnostic info block (operator, network type, identifiers — R8). */
function networkInfo(n) {
  const rows = [
    ["operator", n.operator],
    ["network", n.conn_type],
    ["channel", channelLabel(n.channel)],
    ["signal", n.signal_dbm != null ? `${n.signal_dbm} dBm` : null],
    ["SIM (ICCID)", n.iccid],
    ["IMEI", n.imei],
  ];
  return rows
    .map(
      ([k, v]) =>
        `<div class="kv"><span>${k}</span><span>${v != null ? esc(String(v)) : "–"}</span></div>`
    )
    .join("");
}

/**
 * Network drill-in (R6-R10): a bespoke view (like the camera one) composing the
 * consumption chart, the diagnostic info block, the two confirm-gated controls,
 * and the full SMS inbox. Static-on-open — the orchestrator fetches once and the
 * collapsed tile carries the live glance (KTD5). The reboot control carries the
 * remote-view-loss warning (R10); the orchestrator confirm-gates both (U9).
 *
 * @param {object} network status from getNetwork()
 * @param {Array}  sms      inbox from getSms(), newest first
 * @param {Array}  usagePoints [[ts, bytes], ...] for network.data_used
 */
export function renderNetworkDrilldown(network, sms, usagePoints) {
  const n = network || {};
  return (
    `<div class="drilldown" role="dialog" aria-label="network">` +
    `<button class="btn drilldown__close" data-action="close-drilldown">close</button>` +
    `<h2>network</h2>` +
    `<section class="series"><h3>data used (cumulative, MB)</h3>${lineChart(cumulativeMb(usagePoints))}</section>` +
    `<section class="net-info"><h3>info</h3>${networkInfo(n)}</section>` +
    `<section class="sms-list"><h3>messages</h3>${smsList(sms)}</section>` +
    // Controls live at the bottom: they're the destructive actions, kept out of
    // the way of the at-a-glance status and inbox above (per request).
    `<section class="net-controls"><h3>controls</h3>` +
    `<button class="btn" data-action="modem-restart">restart modem</button>` +
    `<button class="btn btn--warn" data-action="reboot">reboot router</button>` +
    `<p class="net-controls__warn">Reboot drops the connection. The remote view will be lost for about 1-2 minutes.</p>` +
    `</section>` +
    `</div>`
  );
}

/**
 * @param {string} domain e.g. "battery"
 * @param {object} seriesByMetric { "battery.soc": [[ts,value],...], ... }
 * @param {object} opts { range, selected: string[], energy?: {solarIn, loadOut, soc} }
 */
export function renderDrilldown(domain, seriesByMetric, opts = {}) {
  const range = opts.range || "24h";
  const selected = opts.selected || [];
  const panels = Object.entries(seriesByMetric)
    .map(([metric, points]) => seriesPanel(metric, points, selected))
    .join("");
  const energySection = opts.energy
    ? `<section class="energy"><h3>energy</h3>${energyChart(opts.energy)}</section>`
    : "";
  return (
    `<div class="drilldown" role="dialog" aria-label="${esc(domain)} history">` +
    `<button class="btn drilldown__close" data-action="close-drilldown">close</button>` +
    `<h2>${esc(domain)} history</h2>` +
    rangeSwitch(range) +
    `<div class="series-toggle">${panels}</div>` +
    energySection +
    `</div>`
  );
}
