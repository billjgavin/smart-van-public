// Typed, size-responsive tiles for the Metro dashboard (plan KTD8, R4/R5/R6).
//
// Pure render functions: renderTile(tile, data) returns an HTML string and is
// source-agnostic — it never touches the network (preserves the R17 contract).
// Stat tiles (battery, solar, lights,
// voice) scale their content with size — compact shows the one headline, wider
// sizes show a few stats, hero adds a history chart slot. Media tiles (camera,
// location) only resize their feed; they have no stat modes.

import {
  fmt,
  actionButton,
  batteryHTML,
  solarHTML,
  lightsHTML,
  lightsMaster,
  voiceBody,
  locationText,
  networkHTML,
  networkUsageCompact,
  networkWarning,
} from "./dashboard.js";
import { presets, span } from "./layout.js";

const STAT_TYPES = new Set(["battery", "solar", "lights", "voice", "network"]);

const esc = (s) =>
  String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/** The compact tier: one deliberately-designed glance per type (KTD-1). Most
 *  tiles show a single display-font headline; lights show a master toggle and
 *  voice an inert speak button (their compact "headline" is a control). */
function compactBody(type, data) {
  switch (type) {
    case "battery":
      return `<div class="widget__big">${fmt(data?.soc, "%")}</div>`;
    case "solar":
      return `<div class="widget__big">${fmt(data?.solar_power, " W")}</div>`;
    case "network": {
      const label = esc(networkUsageCompact(data));
      return `<div class="widget__big">${networkWarning(data) ? `<span class="net--warn">${label}</span>` : label}</div>`;
    }
    case "lights":
      return lightsMaster(data);
    case "voice":
      return actionButton({ label: "speak", inert: true, variant: "voice-speak" });
    default:
      return "";
  }
}

/** The medium/hero stat tier. `opts.orient` only sets the container modifier
 *  (applied by the caller); `opts.hero` lets a tile add its hero-only extra
 *  (lights schedule strip, voice input, network fill bar). */
function statBody(type, data, opts = {}) {
  switch (type) {
    case "battery":
      return batteryHTML(data);
    case "solar":
      return solarHTML(data);
    case "lights":
      return lightsHTML(data, opts);
    case "voice":
      return voiceBody(data, opts);
    case "network":
      return networkHTML(data, opts);
    default:
      return "";
  }
}

/** Media feed body — identical at every size (R6). `opts.surface`/`opts.tileId`
 *  decide whether location is a live Leaflet map (web/desktop) or coords text. */
function mediaBody(type, data, opts = {}) {
  if (type === "camera") {
    // Same-origin snapshot proxied by the app (R7/R10); the orchestrator refreshes
    // the src in place while the tab is visible (R8). The live stream is the
    // drill-in only. id makes the tile addressable for that in-place refresh.
    const id = opts.tileId ? ` id="cam-${esc(opts.tileId)}"` : "";
    return `<img class="frame"${id} src="/api/camera/snapshot" alt="camera">`;
  }
  // location: kiosk keeps coords text (no cellular tile-fetch). web/desktop get a
  // map container the orchestrator mounts Leaflet onto (R11); the coords text is
  // the offline fallback shown until/unless the map mounts (AE7).
  const coords = esc(locationText(data));
  if (opts.surface === "kiosk") {
    return `<div class="tile__map" data-loc>${coords}</div>`;
  }
  const id = opts.tileId ? ` id="map-${esc(opts.tileId)}"` : "";
  return `<div class="tile__map" data-loc${id}>${coords}</div>`;
}

/** The inner body for one tile (exported so the orchestrator can patch a tile's
 *  contents in place during a data poll without rebuilding the tile). */
export function tileBody(tile, data, opts = {}) {
  if (STAT_TYPES.has(tile.type)) {
    if (tile.size === "compact") {
      return compactBody(tile.type, data);
    }
    // Medium (wide/tall) and hero share one stat set; the size resolves to an
    // orientation token that only flips the container modifier (KTD-1).
    const hero = tile.size === "hero";
    const orient = tile.size === "tall" ? "col" : "row";
    let body =
      `<div class="tile__stats tile__stats--${orient}">` +
      statBody(tile.type, data, { orient, hero }) +
      `</div>`;
    if (hero && tile.type !== "network") {
      // graph mount for the tile's selected hero series (filled by the
      // orchestrator). id-addressable like the other in-tile mounts (F6.3).
      // Network skips this mount — its hero centerpiece is the fill bar (KTD-5).
      body += `<div class="tile__chart" id="chart-${esc(tile.id)}" data-chart="${esc(tile.type)}"></div>`;
    }
    return body;
  }
  return mediaBody(tile.type, data, { ...opts, tileId: tile.id });
}

/** Render one placed tile (wrapper + size class + grid placement + body). */
export function renderTile(tile, data, opts = {}) {
  const { w, h } = span(tile) || presets.compact;
  const placement = `grid-column: ${tile.col + 1} / span ${w}; grid-row: ${tile.row + 1} / span ${h};`;
  return (
    `<div class="tile tile--${tile.size}" data-tile-id="${esc(tile.id)}" ` +
    `data-type="${esc(tile.type)}" style="${placement}">` +
    `<div class="tile__label">${esc(tile.type)}</div>` +
    `<div class="tile__body" id="tilebody-${esc(tile.id)}">${tileBody(tile, data, opts)}</div>` +
    `</div>`
  );
}
