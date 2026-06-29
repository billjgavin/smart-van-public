// Browser-only Leaflet map widget for the location tile (plan KTD8, R11/R12).
//
// Mounted once by the dashboard orchestrator; `update()` moves the marker
// without rebuilding the map node, so the map survives the refresh tick. If
// Leaflet is not loaded (offline, or the vendored assets are unavailable) it
// degrades to coords text and never throws (AE7).
//
// Leaflet (`L`) is read from the global by default and injectable for tests, so
// this module needs no DOM and no network to unit-test the fallback path.

import { locationText } from "./dashboard.js";

const OSM_TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";

export function mountMap(
  el,
  loc,
  { L = typeof window !== "undefined" ? window.L : undefined, zoom } = {}
) {
  // No Leaflet (or no element) -> coords-text fallback, with no-throw methods so
  // the fullscreen drill-in degrades to coordinates rather than erroring (AE8).
  if (!L || !el) {
    if (el) el.textContent = locationText(loc);
    return {
      leaflet: false,
      update(next) {
        if (el) el.textContent = locationText(next);
      },
      recenter(next) {
        if (el) el.textContent = locationText(next);
      },
      remove() {},
    };
  }

  const fixed = loc && loc.available;
  const start = fixed ? [loc.lat, loc.lon] : [0, 0];
  const fixedZoom = zoom || 13;
  const map = L.map(el).setView(start, fixed ? fixedZoom : 2);
  L.tileLayer(OSM_TILES, { attribution: "© OpenStreetMap", maxZoom: 19 }).addTo(map);
  let marker = fixed ? L.marker(start).addTo(map) : null;

  // Leaflet measures its container at construction; inside a flex tile the box
  // may still be 0px then, so recompute once layout has settled (F4.1). A
  // double-rAF waits for the laid-out frame; in Node (tests) it runs inline.
  const raf = typeof requestAnimationFrame !== "undefined" ? requestAnimationFrame : (fn) => fn();
  if (typeof map.invalidateSize === "function") raf(() => raf(() => map.invalidateSize()));

  return {
    leaflet: true,
    update(next) {
      if (!next || !next.available) return;
      const at = [next.lat, next.lon];
      if (marker) marker.setLatLng(at);
      else marker = L.marker(at).addTo(map);
      map.panTo(at);
    },
    // Re-center the view on the current position (the drill-in recenter control,
    // U7). Falls back to the existing marker when no fresh fix is supplied.
    recenter(next) {
      const at =
        next && next.available
          ? [next.lat, next.lon]
          : marker
          ? marker.getLatLng()
          : null;
      if (!at) return;
      if (next && next.available) {
        if (marker) marker.setLatLng(at);
        else marker = L.marker(at).addTo(map);
      }
      map.setView(at, fixedZoom);
    },
    // Tear the Leaflet instance down so an open/close cycle never leaks a map.
    remove() {
      if (typeof map.remove === "function") map.remove();
    },
  };
}
