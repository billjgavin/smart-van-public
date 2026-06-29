// Pure tile-model helpers for the Metro dashboard (plan 2026-06-24-001).
//
// No DOM here. Placement, drag, and reflow are owned by Gridstack now (U3/U4);
// what remains is the preset table, per-surface column counts, surface/viewport
// selection, the tap-to-cycle order, and the authored default layouts — all
// pure and unit-tested. Tiles are { id, type, size, col, row }; `size` is one
// of the four presets below.

/** The fixed preset sizes and their grid spans (KTD9 / brainstorm working set). */
export const presets = {
  compact: { w: 1, h: 1 },
  wide: { w: 2, h: 1 },
  tall: { w: 1, h: 2 },
  hero: { w: 2, h: 2 },
};

/** Logical column count per surface. The orchestrator drives the CSS grid from
 *  this single source (KTD2) so JS placement and rendered columns can never
 *  disagree. `web` is the narrow (phone) surface, `desktop` the wide one. */
const COLUMNS = { web: 4, desktop: 6, kiosk: 4 };

export function columnsFor(surface) {
  return COLUMNS[surface] ?? 4;
}

/** Pure viewport -> surface selection (KTD3). The web client mounts `desktop`
 *  at/above the breakpoint and `web` below it; the same 720px number lives in
 *  the CSS so JS and CSS agree. The `/van` kiosk picks its surface separately. */
export function pickSurface(width, { breakpoint = 720 } = {}) {
  return width >= breakpoint ? "desktop" : "web";
}

/** The order a tap cycles tile sizes in edit mode (KTD4). */
const SIZE_CYCLE = ["compact", "wide", "tall", "hero"];

/** Next preset in the resize cycle: compact -> wide -> tall -> hero -> compact.
 *  Total over the preset set; an unknown size restarts at the first preset. */
export function nextSize(size) {
  const i = SIZE_CYCLE.indexOf(size);
  return SIZE_CYCLE[(i + 1) % SIZE_CYCLE.length];
}

/** Tap vs drag from a single pointer's start->end delta (KTD4, F2.2). A
 *  movement below the threshold (in px) is a tap (cycle size); at or above it
 *  is a drag (move). Pure and DOM-free: the orchestrator's pointer handlers are
 *  thin glue over this one discriminator, so a plain tap never moves a tile. */
export function classifyPointer(start, end, { threshold = 6 } = {}) {
  const dist = Math.hypot(end.x - start.x, end.y - start.y);
  return dist < threshold ? "tap" : "drag";
}

/** The {w, h} span of a tile, from its preset size. Still used by tiles.js to
 *  render a tile's content and by the Gridstack adapter's preset mapping. */
export function span(tile) {
  return presets[tile.size] || presets.compact;
}

const tile = (id, type, size, col, row) => ({ id, type, size, col, row });

// Authored defaults — mirror smart-van web/src/vanweb/layout_store.py so the
// client fallback matches what the API serves when no layout is saved.
const DEFAULTS = {
  web: [
    tile("camera", "camera", "hero", 0, 0),
    tile("location", "location", "hero", 2, 0),
    tile("battery", "battery", "wide", 0, 2),
    tile("solar", "solar", "wide", 2, 2),
    tile("lights", "lights", "compact", 0, 3),
    tile("voice", "voice", "compact", 1, 3),
    tile("network", "network", "compact", 2, 3),
  ],
  // Desktop (wide, 6 logical columns): security-first like web, but spread out
  // so tiles render at their designed aspect instead of cramming (R1, R3).
  desktop: [
    tile("camera", "camera", "hero", 0, 0),
    tile("location", "location", "hero", 2, 0),
    tile("battery", "battery", "wide", 4, 0),
    tile("solar", "solar", "wide", 4, 1),
    tile("lights", "lights", "compact", 0, 2),
    tile("voice", "voice", "compact", 1, 2),
    tile("network", "network", "compact", 2, 2),
  ],
  kiosk: [
    tile("battery", "battery", "hero", 0, 0),
    tile("solar", "solar", "hero", 2, 0),
    tile("location", "location", "wide", 0, 2),
    tile("camera", "camera", "wide", 2, 2),
    tile("lights", "lights", "compact", 0, 3),
    tile("voice", "voice", "compact", 1, 3),
    tile("network", "network", "compact", 2, 3),
  ],
};

/** The authored default arrangement for a surface (R11). Returns fresh copies. */
export function defaultLayout(surface) {
  const layout = DEFAULTS[surface] || DEFAULTS.kiosk;
  return layout.map((t) => ({ ...t }));
}
