// Hand-rolled SVG charts for the drill-in (plan KTD9, R13/R14/R15).
//
// No chart library — matches the lightweight, no-runtime-dependency ethos. Pure
// functions: they take series data ([[ts, value], ...]) and return inline SVG
// markup with labelled axes (and a legend for multi-series). Empty series render
// a calm empty state (AE5), never an error.

// Plot area plus gutters for the axes. preserveAspectRatio="none" used to stretch
// the SVG to its box, which distorts axis ticks; it is dropped, so the gutters
// are part of the viewBox and the chart scales uniformly.
const PLOT_W = 300;
const PLOT_H = 120;
const M = { top: 8, right: 40, bottom: 20, left: 36 };
const VIEW_W = PLOT_W + M.left + M.right;
const VIEW_H = PLOT_H + M.top + M.bottom;

const round = (x) => Math.round(x * 100) / 100;
const fmtVal = (v) => Math.round(v * 10) / 10;

const esc = (s) =>
  String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/** Normalize either [[ts, value], ...] or { points: [...] } to a points array. */
function toPoints(series) {
  if (!series) return [];
  return Array.isArray(series) ? series : series.points || [];
}

/** {min, max} of the values in a (already range-filtered) points array. */
export function minMax(points) {
  const pts = toPoints(points);
  if (pts.length === 0) return { min: null, max: null };
  let min = Infinity;
  let max = -Infinity;
  for (const [, v] of pts) {
    if (v < min) min = v;
    if (v > max) max = v;
  }
  return { min, max };
}

// ---- plot-space mapping ----------------------------------------------------

// X is mapped from the sample's timestamp across the chart's time domain (not
// from its array index), so the axis is true-to-time: a powered-off gap leaves a
// proportional blank instead of being collapsed to a single sample's width.
const plotX = (ts, t0, t1) => M.left + (t1 <= t0 ? 0 : ((ts - t0) / (t1 - t0)) * PLOT_W);
const plotY = (v, lo, hi) => {
  const range = hi - lo || 1; // guard all-equal values
  return M.top + PLOT_H - ((v - lo) / range) * PLOT_H;
};

// A line breaks where two consecutive samples are more than GAP_FACTOR times the
// series' typical spacing apart: that is a powered-off period, not one late
// sample. Floored at GAP_FLOOR_S so high-rate data (seconds apart) never
// fragments on minor jitter, and scaled to the data so the coarse rollup series
// (hourly) work too without a per-range magic constant.
const GAP_FACTOR = 4;
const GAP_FLOOR_S = 180;

/** Median spacing between consecutive timestamps; Infinity for fewer than 2. */
function medianStep(points) {
  if (points.length < 2) return Infinity;
  const deltas = [];
  for (let i = 1; i < points.length; i++) deltas.push(points[i][0] - points[i - 1][0]);
  deltas.sort((a, b) => a - b);
  return deltas[Math.floor(deltas.length / 2)];
}

/** Split points into contiguous runs, breaking wherever the gap to the previous
 *  sample exceeds `threshold` (a powered-off period). */
function splitOnGaps(points, threshold) {
  const runs = [];
  let run = [];
  for (let i = 0; i < points.length; i++) {
    if (run.length && points[i][0] - points[i - 1][0] > threshold) {
      runs.push(run);
      run = [];
    }
    run.push(points[i]);
  }
  if (run.length) runs.push(run);
  return runs;
}

/** [t0, t1] time domain spanning one or more series, so overlaid lines share an
 *  X scale and align in time. Falls back to [0, 1] when there are no points. */
function timeDomain(seriesList) {
  let t0 = Infinity;
  let t1 = -Infinity;
  for (const pts of seriesList) {
    for (const [ts] of pts) {
      if (ts < t0) t0 = ts;
      if (ts > t1) t1 = ts;
    }
  }
  return t0 <= t1 ? [t0, t1] : [0, 1];
}

/**
 * One or more polylines for a series on value scale [lo, hi] and time domain
 * [t0, t1]. The line is broken at powered-off gaps; an isolated sample stranded
 * between two gaps is drawn as a dot, since a polyline needs two points to show.
 */
function polyline(points, lo, hi, t0, t1, className) {
  if (points.length === 0) return "";
  const cls = className ? ` ${className}` : "";
  const threshold = Math.max(medianStep(points) * GAP_FACTOR, GAP_FLOOR_S);
  return splitOnGaps(points, threshold)
    .map((run) => {
      const coords = run.map(
        ([ts, v]) => `${round(plotX(ts, t0, t1))},${round(plotY(v, lo, hi))}`
      );
      if (coords.length === 1) {
        const [cx, cy] = coords[0].split(",");
        return `<circle class="chart__dot${cls}" cx="${cx}" cy="${cy}" r="1.5"/>`;
      }
      return `<polyline class="chart__line${cls}" points="${coords.join(" ")}"/>`;
    })
    .join("");
}

// ---- axes ------------------------------------------------------------------

// Axis labels render in the van's home timezone (Europe/London), so they read as
// UK local time — BST in summer, GMT in winter, DST handled by Intl. Fixed to
// Europe/London rather than the viewer's zone, so the axis is identical on the
// in-van kiosk and a remote browser in another timezone (still deterministic).
const _UK_TIME = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/London",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  month: "numeric",
  day: "numeric",
});

/** Time-axis label for a timestamp in UK local time, granularity following the range. */
function timeLabel(ts, range) {
  const p = {};
  for (const part of _UK_TIME.formatToParts(new Date(ts * 1000))) p[part.type] = part.value;
  return range === "7d" ? `${p.month}/${p.day}` : `${p.hour}:${p.minute}`;
}

/** A labelled value axis on the left or right edge (left=power, right=percent). */
function yAxis(lo, hi, { side = "left", unit = "" } = {}) {
  const x = side === "left" ? M.left : M.left + PLOT_W;
  const anchor = side === "left" ? "end" : "start";
  const dx = side === "left" ? -4 : 4;
  const ticks = [lo, (lo + hi) / 2, hi];
  const labels = ticks
    .map((v) => {
      const y = plotY(v, lo, hi);
      return `<text class="chart__tick" x="${round(x + dx)}" y="${round(y + 3)}" text-anchor="${anchor}">${esc(fmtVal(v) + unit)}</text>`;
    })
    .join("");
  const axisLine = `<line class="chart__axis" x1="${x}" y1="${M.top}" x2="${x}" y2="${M.top + PLOT_H}"/>`;
  return `<g class="chart__y-axis chart__y-axis--${side}">${axisLine}${labels}</g>`;
}

/** A labelled time axis along the bottom: ticks at the start, middle, and end of
 *  the [t0, t1] time domain, positioned true-to-time so an off-period reads as a
 *  wider blank between samples. */
function xAxis(t0, t1, range) {
  const ticks = t1 <= t0 ? [t0] : [t0, (t0 + t1) / 2, t1];
  const y = M.top + PLOT_H;
  const labels = ticks
    .map(
      (ts) =>
        `<text class="chart__tick" x="${round(plotX(ts, t0, t1))}" y="${VIEW_H - 6}" text-anchor="middle">${esc(timeLabel(ts, range))}</text>`
    )
    .join("");
  const axisLine = `<line class="chart__axis" x1="${M.left}" y1="${y}" x2="${M.left + PLOT_W}" y2="${y}"/>`;
  return `<g class="chart__x-axis">${axisLine}${labels}</g>`;
}

/** A legend listing named series with a colour swatch each (R14). */
function legend(items) {
  if (items.length === 0) return "";
  const lis = items
    .map(
      (it) =>
        `<li class="chart__legend-item"><span class="chart__legend-swatch ${it.className}"></span>${esc(it.label)}</li>`
    )
    .join("");
  return `<ul class="chart__legend">${lis}</ul>`;
}

const emptyChart = (msg = "no history yet") => `<div class="chart__empty">${msg}</div>`;

function svg(inner) {
  return `<svg class="chart" viewBox="0 0 ${VIEW_W} ${VIEW_H}" role="img">${inner}</svg>`;
}

// ---- public chart renderers ------------------------------------------------

/** Single-series line chart with labelled value/time axes (R13). */
export function lineChart(series, opts = {}) {
  const points = toPoints(series);
  if (points.length === 0) return emptyChart(opts.empty);
  const { min, max } = minMax(points);
  const [t0, t1] = timeDomain([points]);
  const axes = yAxis(min, max, { unit: opts.unit || "" }) + xAxis(t0, t1, opts.range || "24h");
  return svg(axes + polyline(points, min, max, t0, t1, opts.className));
}

/**
 * Authored energy view (R15): solar-in and load-out on a left power (W) scale,
 * SoC on an independent right percent (%) scale so it is never squashed onto the
 * watt range. Each series is optional; a missing one is skipped (the chart
 * degrades to the others rather than erroring). A legend names every series (R14).
 */
export function energyChart({ solarIn, loadOut, soc } = {}, opts = {}) {
  const power = [
    { points: toPoints(solarIn), className: "", label: "solar in" },
    { points: toPoints(loadOut), className: "chart__line--2", label: "load out" },
  ].filter((s) => s.points.length > 0);
  const socPoints = toPoints(soc);
  const hasSoc = socPoints.length > 0;

  if (power.length === 0 && !hasSoc) return emptyChart("no energy history yet");

  // Left scale: power (W) shared by solar-in and load-out.
  let plo = Infinity;
  let phi = -Infinity;
  for (const s of power) {
    const mm = minMax(s.points);
    plo = Math.min(plo, mm.min);
    phi = Math.max(phi, mm.max);
  }
  if (power.length === 0) {
    plo = 0;
    phi = 1;
  }

  // Right scale: SoC (%) on its own range (KTD9).
  const socMM = hasSoc ? minMax(socPoints) : { min: 0, max: 100 };

  // Shared time domain across every present series so the overlaid lines align
  // in time and the same off-period gap lands at the same X on each.
  const [t0, t1] = timeDomain([
    ...power.map((s) => s.points),
    ...(hasSoc ? [socPoints] : []),
  ]);

  const lines =
    power.map((s) => polyline(s.points, plo, phi, t0, t1, s.className)).join("") +
    (hasSoc ? polyline(socPoints, socMM.min, socMM.max, t0, t1, "chart__line--3") : "");

  const range = opts.range || "24h";
  const axes =
    yAxis(plo, phi, { side: "left", unit: "" }) +
    (hasSoc ? yAxis(socMM.min, socMM.max, { side: "right", unit: "%" }) : "") +
    xAxis(t0, t1, range);

  const legendItems = [
    ...power.map((s) => ({ label: s.label, className: s.className || "chart__line" })),
    ...(hasSoc ? [{ label: "SoC", className: "chart__line--3" }] : []),
  ];

  return `<div class="chart-wrap">${svg(axes + lines)}${legend(legendItems)}</div>`;
}
