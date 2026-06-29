// The Gridstack boundary adapter (plan 2026-06-24-001 KTD4).
//
// Gridstack speaks a node model { id, x, y, w, h }; our persisted tile model is
// { id, type, size, col, row } where `size` is one of the four named presets.
// This is the ONLY module that knows both shapes — it keeps the engine swap from
// leaking Gridstack's coordinate model into the stored layout (so no migration
// of already-saved layouts is needed) and makes the preset constraint provable:
// arbitrary dimensions can never round-trip into a stored `size`.
//
// Pure and DOM-free, like layout.js, so the mapping is unit-tested without a
// browser. Reuses the single preset table from layout.js.

import { presets } from "./layout.js";

/** {w, h} grid span for a preset name (KTD4). Unknown -> compact (safe). */
export function presetToDims(size) {
  const dims = presets[size] || presets.compact;
  return { w: dims.w, h: dims.h };
}

/** The nearest preset name for a {w, h} span. Never returns an arbitrary size:
 *  an exact match wins; anything else clamps to the closest preset by span
 *  distance (R4). This is what makes a free-resize impossible to persist.
 *
 *  A missing w/h defaults to 1: Gridstack's save() strips gs-w / gs-h whenever
 *  they equal the default of 1, so a wide tile round-trips as {w:2} (no h) and a
 *  tall as {h:2} (no w). Without this guard the distance below is NaN for every
 *  preset, the loop never updates `best`, and the tile silently collapses to
 *  "compact" on read-back — the bug where a resized tile reverts the moment the
 *  grid re-renders. */
export function dimsToPreset({ w, h }) {
  const cw = w ?? 1;
  const ch = h ?? 1;
  let best = "compact";
  let bestDist = Infinity;
  for (const [name, dims] of Object.entries(presets)) {
    const dist = (dims.w - cw) ** 2 + (dims.h - ch) ** 2;
    if (dist < bestDist) {
      bestDist = dist;
      best = name;
    }
  }
  return best;
}

/** Tile model -> Gridstack node list (col->x, row->y, size->{w,h}). `type` is
 *  carried on the node so a round-trip is lossless even with no external lookup;
 *  Gridstack ignores the extra field. */
export function toGridstackNodes(layout) {
  return layout.map((tile) => {
    const { w, h } = presetToDims(tile.size);
    return { id: tile.id, type: tile.type, x: tile.col, y: tile.row, w, h };
  });
}

/** Gridstack node list -> tile model (x->col, y->row).
 *
 *  Position (col/row) is read live from Gridstack — drag and reflow are its job.
 *  `size` and `type` are taken from the prior layout by id, NOT re-derived from
 *  the node's {w,h}: free-resize is disabled, so our model is the sole authority
 *  on size. Reading w/h back here would let a destroy+init reflow snap an
 *  untouched tile's reported dims to a different preset (the "first landscape
 *  tile reverts to small" bug) and prevents sizes sticking past `wide`.
 *
 *  Only a tile with no prior entry (a genuinely new id, not produced by edits
 *  today) falls back to mapping its dims to the nearest preset (KTD4, R10). */
export function fromGridstackNodes(nodes, prevLayout = []) {
  const prevById = new Map(prevLayout.map((t) => [t.id, t]));
  return nodes.map((node) => {
    const prev = prevById.get(node.id);
    return {
      id: node.id,
      type: node.type ?? prev?.type,
      size: prev ? prev.size : dimsToPreset({ w: node.w, h: node.h }),
      col: node.x,
      row: node.y,
    };
  });
}
