// Client-side port of smart-van web/src/vanweb/demo.py.
//
// Generates live-looking telemetry entirely in the browser so the public demo
// is a true demo of the real dashboard UI with no backend (requirement R9).
// Payload field names match the real API exactly (see app.py /api/telemetry).

const round = (x, n) => {
  const f = 10 ** n;
  return Math.round(x * f) / f;
};

/** The deterministic part of the solar curve (no jitter): 140 ± 60 over ~12.5 min. */
export function solarBase(now) {
  return 140 + 60 * Math.sin(now / 120);
}

/**
 * Build a telemetry generator with its own integrated state-of-charge.
 * @param {object} [opts]
 * @param {() => number} [opts.random=Math.random] injectable RNG for tests
 * @param {number} [opts.soc0=87] starting state-of-charge
 * @returns {(now?: number) => {battery: object, solar: object}} sample()
 */
export function createDemoGenerator({ random = Math.random, soc0 = 87.0 } = {}) {
  let soc = soc0;
  return function sample(now = Date.now() / 1000) {
    const solar = Math.max(0, solarBase(now) + (random() * 20 - 10));
    const current = round(solar / 13.2 - 4.5, 1);
    soc = Math.min(100.0, Math.max(20.0, soc + (current > 0 ? 0.02 : -0.03)));
    return {
      battery: {
        soc: round(soc, 1),
        voltage: round(13.0 + soc / 200, 2),
        current,
        power: round(13.2 * current, 1),
        consumed_ah: -12.0,
        remaining_mins: 1240,
        ts: now,
        stale: false,
      },
      solar: {
        solar_power: round(solar, 1),
        battery_charging_current: round(solar / 13.2, 1),
        battery_voltage: 13.4,
        yield_today: 0.41,
        charge_state: "bulk",
        ts: now,
        stale: false,
      },
    };
  };
}

const RANGE_SECONDS = { "1h": 3600, "24h": 86400, "7d": 604800 };

/**
 * Generate a plausible history series for the public demo (R8/R9 backing data
 * with no backend). Returns the same shape as /api/history:
 *   { metric, points: [[ts, value], ...] }
 */
export function generateHistory(metric, range = "24h", now = Date.now() / 1000) {
  const windowS = RANGE_SECONDS[range] ?? RANGE_SECONDS["24h"];
  const n = 60;
  const step = windowS / n;
  // pick a believable centre + swing for the common metrics
  const m = String(metric);
  // network.data_used is per-sample bytes burned; centre it in the MB range so
  // the demo consumption graph reads like real cellular usage.
  const isData = m.includes("data_used");
  const center = isData ? 4_000_000 : m.includes("soc") ? 80 : m.includes("solar") ? 140 : m.includes("power") ? 0 : 13;
  const swing = isData ? 2_500_000 : m.includes("soc") ? 12 : m.includes("solar") ? 70 : m.includes("power") ? 40 : 0.6;
  const points = [];
  for (let i = 0; i <= n; i++) {
    const ts = now - windowS + i * step;
    points.push([ts, round(center + swing * Math.sin(i / 6), 2)]);
  }
  return { metric, points };
}

/** Initial in-memory lights for the demo (FakeSource owns the live copy). */
export const DEMO_LIGHTS = [
  { name: "spotlights", on: true, level: 0.6 },
  { name: "rear", on: false, level: 0.0 },
];

/** Canned voice exchange so the public demo's voice tile shows the AI tier
 *  without audio — mirrors the agent's voice/transcription + voice/reply topics
 *  and the templated confirmation a real "turn the lights on" produces. */
export const DEMO_VOICE = {
  transcription: { text: "turn the lights on" },
  reply: { text: "Lights on." },
};

/** Fixed demo location — DemoGPS in demo.py: parked outside the Crozier Campers yard. */
export const DEMO_LOCATION = {
  available: true,
  lat: 55.9533,
  lon: -3.1883,
  speed: 0,
  satellites: 11,
};

/** Demo network status — mirrors the telemetry/network shape from demo.py. */
export const DEMO_NETWORK = {
  available: true,
  link_up: true,
  conn_type: "LTE",
  operator: "vodafone UK (demo)",
  signal_dbm: -66,
  rsrp: -99.0,
  sinr: 12.0,
  rsrq: -11.0,
  iccid: "8944100000000000000",
  imei: "860000000000000",
  channel: { band: "LTE BAND 20", earfcn: 6300 },
  cycle_used_bytes: 81_500_000_000, // ~81.5 GB of a 100 GB plan -> >80% warning
  allowance_gb: 100,
  cycle_start_day: 24,
};

/** Demo SMS inbox — DemoNetwork in demo.py, newest first. */
export const DEMO_SMS = [
  { index: 3, sender: "2READ", ts: "2026-06-23 09:30:00", text: "Your verification code is 563394." },
  { index: 2, sender: "Talkmobile", ts: "2026-05-09 11:15:00", text: "It's great to do friends a favour. Refer a friend and earn vouchers." },
  { index: 1, sender: "Talkmobile", ts: "2026-05-01 14:08:13", text: "Welcome to Talkmobile. Download My Talkmobile from the App Store." },
];
