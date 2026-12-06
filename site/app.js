"use strict";
/* Madison degree-day & precipitation outlook: reads data.json (built by scripts/build.py) and draws everything
   client-side. Dates are handled as UTC day numbers so there is no time-zone drift. */

// acc: name in chart titles; per: "season" or "year"; more: what a positive departure means;
// ranks: words for the low/high ends; amount: precip-like (inches, no daily record lines)
const METRIC = {
  hdd: { name: "Heating degree days", short: "HDD", acc: "HDD", base: "base 65 °F", dec: 0, per: "season", more: "colder" },
  cdd: { name: "Cooling degree days", short: "CDD", acc: "CDD", base: "base 65 °F", dec: 0, per: "season", more: "warmer" },
  fdd: { name: "Freezing degree days", short: "FDD", acc: "FDD", base: "base 32 °F", dec: 0, per: "season", more: "colder" },
  pcpn: { name: "Precipitation", short: "Precip", acc: "Precipitation", unit: "in", dec: 2, per: "year", more: "wetter",
    ranks: ["driest", "wettest"], daily: "Daily precipitation (in)", amount: true },
  snow: { name: "Snowfall", short: "Snow", acc: "Snowfall", unit: "in", dec: 1, per: "season", more: "snowier",
    ranks: ["least snowy", "snowiest"], daily: "Daily snowfall (in)", amount: true },
};
const MODEL_COLOR = { gfs: "var(--series-1)", ifs: "var(--series-2)", wn3: "var(--series-3)", gefs: "var(--series-4)", ec46: "var(--series-5)" };
const MODEL_SPREAD = { gefs: "var(--spread-4)", ec46: "var(--spread-5)" }; // translucent fill for an ensemble's member range
const EXTRA_COLORS = [];
const SVGNS = "http://www.w3.org/2000/svg";
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

const state = { metric: "hdd", mode: "total", span: "focus", period: "all", gefs: "35", ec46: "on", lakes: "off" };
// GEFS length: "35" (whole run), "16" (to 384 h, the other models' horizon) or "off"; remembered per browser
const GEFS_KEY = "madison-dd:gefs";
try { const v = localStorage.getItem(GEFS_KEY); if (["35", "16", "off"].includes(v)) state.gefs = v; } catch (e) { /* storage blocked */ }
// ECMWF 46-day ensemble (S2S archive, ~3 days old): shown unless switched off; remembered per browser
const EC46_KEY = "madison-dd:ec46";
try { if (localStorage.getItem(EC46_KEY) === "off") state.ec46 = "off"; } catch (e) { /* storage blocked */ }
// Lake ice card and FDD-chart thresholds: off unless asked for; remembered per browser
const LAKES_KEY = "madison-dd:lakes";
try { if (localStorage.getItem(LAKES_KEY) === "on") state.lakes = "on"; } catch (e) { /* storage blocked */ }
let D = null;
let C = null; // climo.json: daily degree days, precipitation and snowfall for the whole period of record
let L = null; // lakes.json: Mendota/Monona freeze-over and thaw dates (State Climatology Office)
let DEC = 0; // decimals for the selected metric (set in drawAll)

// ------------------------------------------------------------------ helpers
const dn = (iso) => { const [y, m, d] = iso.split("-").map(Number); return Math.round(Date.UTC(y, m - 1, d) / 864e5); };
const dateOf = (n) => new Date(n * 864e5);
const fmtDay = (n) => { const t = dateOf(n); return `${MON[t.getUTCMonth()]} ${t.getUTCDate()}`; };
const fmtDayLong = (n) => { const t = dateOf(n); return `${WD[t.getUTCDay()]} ${MON[t.getUTCMonth()]} ${t.getUTCDate()}`; };
const NF = {};
const nf = (d) => (NF[d] ??= new Intl.NumberFormat("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }));
const rnd = (v, d) => Math.round(v * 10 ** d) / 10 ** d;
const fmtN = (v, d = DEC) => (v == null || Number.isNaN(v) ? "—" : nf(d).format(rnd(v, d) === 0 ? 0 : v));
const fmtSigned = (v, d = DEC) => { const r = rnd(v, d); return r === 0 ? "±0" : (r > 0 ? "+" : "−") + nf(d).format(Math.abs(r)); };
const ord = (n) => { const v = n % 100; return n + (["th", "st", "nd", "rd"][(v - 20) % 10] || ["th", "st", "nd", "rd"][v] || "th"); };
const dnUTC = (y, m, d) => Math.round(Date.UTC(y, m, d) / 864e5);
const isLeap = (y) => (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
const fmtInit = (iso) => { const t = new Date(iso); return `${String(t.getUTCHours()).padStart(2, "0")}Z ${MON[t.getUTCMonth()]} ${t.getUTCDate()}`; };

function el(tag, attrs = {}, parent) {
  const isSvg = ["svg", "g", "path", "line", "rect", "circle", "text", "clipPath", "title"].includes(tag);
  const e = isSvg ? document.createElementNS(SVGNS, tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null) continue;
    if (k === "text") e.textContent = v;
    else if (k === "style") Object.assign(e.style, v);
    else e.setAttribute(k, v);
  }
  if (parent) parent.appendChild(e);
  return e;
}

function niceTicks(lo, hi, n = 5) {
  if (hi === lo) { hi = lo + 1; }
  const raw = (hi - lo) / n;
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw);
  const t0 = Math.floor(lo / step) * step, t1 = Math.ceil(hi / step) * step;
  const out = [];
  for (let v = t0; v <= t1 + step / 2; v += step) out.push(Math.round(v * 1e6) / 1e6);
  return out;
}

// ------------------------------------------------------------------ data shaping
function index() {
  D.obsBy = new Map(D.obs.map((r) => [dn(r.date), r]));
  D.normBy = new Map(D.normals.map((r) => [dn(r.date), r]));
  D.lastObs = dn(D.obs[D.obs.length - 1].date);
  let extra = 0;
  for (const m of D.models) {
    m.color = MODEL_COLOR[m.id] || EXTRA_COLORS[extra++] || "var(--text-secondary)";
    m.spread = MODEL_SPREAD[m.id] || "var(--band)";
    m.by = new Map(m.days.map((r) => [dn(r.date), r]));
    // contiguous forecast run starting the day after the last observation
    m.first = D.lastObs + 1;
    let n = m.first;
    while (m.by.has(n)) n++;
    m.fullLast = n - 1;
  }
  applyView();
}

// Which runs are shown and how far: the GEFS control can cut GEFS to its first 384 h or hide it, the ECMWF 46d
// control hides that run. Every view
// reads m.last (sums and member totals stop there), D.shown (rows and tiles) and D.live (chart lines).
function applyView() {
  for (const m of D.models) {
    m.last = m.fullLast;
    m.hidden = (m.id === "gefs" && state.gefs === "off") || (m.id === "ec46" && state.ec46 === "off");
    if (m.hidden) m.last = m.first - 1;
    else if (m.id === "gefs" && state.gefs === "16" && m.init) {
      // last climate day ending (06Z next day) no later than init + 384 h
      const cut = Math.floor((Date.parse(m.init) + (384 - 6) * 36e5) / 864e5) - 1;
      m.last = Math.min(m.fullLast, cut);
    }
  }
  D.shown = D.models.filter((m) => !m.hidden);
  D.live = D.shown.filter((m) => m.last >= m.first);
  D.maxDay = Math.max(D.lastObs + 1, ...D.live.map((m) => m.last));
  const ctl = document.getElementById("gefs");
  ctl.hidden = !D.models.some((m) => m.id === "gefs" && !m.error && m.fullLast >= m.first);
  for (const b of ctl.querySelectorAll("button")) b.setAttribute("aria-checked", String(b.dataset.v === state.gefs));
  const ec = document.getElementById("ec46");
  ec.hidden = !D.models.some((m) => m.id === "ec46" && !m.error && m.fullLast >= m.first);
  for (const b of ec.querySelectorAll("button")) b.setAttribute("aria-checked", String(b.dataset.v === state.ec46));
}

function season(metric) {
  const s = D.seasons[metric];
  return { s: dn(s.start), e: dn(s.end), label: s.label };
}

function normalCum(metric, s, e) {
  const out = new Map();
  let c = 0;
  for (let d = s; d <= e; d++) { c += D.normBy.get(d)?.[metric] ?? 0; out.set(d, c); }
  return out;
}

function obsCum(metric, s) {
  const out = new Map();
  let c = 0;
  for (let d = s; d <= D.lastObs; d++) {
    const r = D.obsBy.get(d);
    if (!r) break;
    c += r[metric] ?? 0;
    out.set(d, c);
  }
  return out;
}

function sumModel(m, metric, a, b) {
  if (b > m.last) return null;
  let c = 0;
  for (let d = a; d <= b; d++) { const r = m.by.get(d); if (r?.[metric] == null) return null; c += r[metric]; }
  return c;
}
// Last day of the model's contiguous forecast that has `metric` (WN3 has no snowfall; an older run may lack precip)
function mLast(m, metric) {
  let d = m.first - 1;
  while (d < m.last && m.by.get(d + 1)?.[metric] != null) d++;
  return d;
}
const liveFor = (metric) => D.live.filter((m) => mLast(m, metric) >= m.first);
function sumNormal(metric, a, b) {
  let c = 0;
  for (let d = a; d <= b; d++) c += D.normBy.get(d)?.[metric] ?? 0;
  return c;
}
// Ensemble runs (GEFS, ECMWF 46d) carry each member's daily values in day.mem[metric]: running member totals from day a,
// as [[day, [sum per member]], ...], stopping at the first day without them.
function memberRuns(m, metric, a, b) {
  if (!m.members) return [];
  const sums = new Array(m.members).fill(0), out = [];
  for (let d = a; d <= Math.min(b, m.last); d++) {
    const v = m.by.get(d)?.mem?.[metric];
    if (!v || v.length !== m.members || v.some((x) => x == null)) break;
    for (let i = 0; i < v.length; i++) sums[i] += v[i];
    out.push([d, sums.slice()]);
  }
  return out;
}
function memberSums(m, metric, a, b) {
  const r = memberRuns(m, metric, a, b);
  return r.length === b - a + 1 ? r[r.length - 1][1] : null;
}
const sortedNum = (arr) => arr.slice().sort((x, y) => x - y);

// ------------------------------------------------------------------ history (climo.json)
const RECENT = [1991, 2020];
const inPeriod = (y) => state.period === "all" || (y >= RECENT[0] && y <= RECENT[1]);
const hcache = new Map();

function quantile(sorted, p) {
  if (!sorted.length) return null;
  const k = (sorted.length - 1) * p, i = Math.floor(k), f = k - i;
  return i + 1 < sorted.length ? sorted[i] + f * (sorted[i + 1] - sorted[i]) : sorted[i];
}

// Largest (dir = 1) or smallest (dir = -1) of [value, label] pairs; ties go to the most recent, with a count.
function extreme(pairs, dir) {
  let best = null, n = 0;
  for (const [v, lab] of pairs) {
    if (best == null || dir * (v - best[0]) > 0) { best = [v, lab]; n = 1; }
    else if (v === best[0]) { best = [v, lab]; n++; }
  }
  return best && { v: best[0], last: best[1], ties: n, label: n > 1 ? `${best[1]} & ${n - 1} more` : String(best[1]) };
}

// Every complete historical season of `metric`, re-dated onto the current season so it lines up with the chart:
// daily[i] / cum[i] belong to day s+i of the current season. A Feb 29 folds into Feb 28 when the current season
// has none; in a leap current season, non-leap years contribute 0 on Feb 29.
function seasonHistory(metric) {
  if (!C) return null;
  if (hcache.has(metric)) return hcache.get(metric);
  const { s, e } = season(metric);
  const ts = dateOf(s), te = dateOf(e), ys = ts.getUTCFullYear();
  const len = e - s + 1, seasons = [];
  for (let y = dateOf(C.s).getUTCFullYear(); ; y++) {
    const off = y - ys;
    const hs = dnUTC(y, ts.getUTCMonth(), ts.getUTCDate());
    const he = dnUTC(te.getUTCFullYear() + off, te.getUTCMonth(), te.getUTCDate());
    if (he > C.t) break;
    if (hs < C.s) continue;
    const daily = new Float64Array(len);
    let ok = true;
    for (let h = hs; h <= he && ok; h++) {
      const v = C[metric][h - C.s];
      if (v == null) { ok = false; break; }
      const t = dateOf(h), ty = t.getUTCFullYear() - off, tm = t.getUTCMonth();
      const td = tm === 1 && t.getUTCDate() === 29 && !isLeap(ty) ? 28 : t.getUTCDate();
      daily[dnUTC(ty, tm, td) - s] += v;
    }
    if (!ok) continue;
    const cum = new Float64Array(len);
    for (let i = 0, c = 0; i < len; i++) { c += daily[i]; cum[i] = c; }
    const y1 = dateOf(he).getUTCFullYear();
    seasons.push({ y, off, daily, cum, label: y1 === y ? String(y) : `${y}–${String(y1).slice(2)}` });
  }
  const H = { seasons, s, e, len };
  hcache.set(metric, H);
  return H;
}

const periodLabel = (H) => (state.period === "all" ? `since ${H.seasons[0].y}` : `${RECENT[0]}–${RECENT[1]}`);

// Per-day accumulation percentiles (selected period) and record envelopes (all seasons), indexed by day - s.
function accStats(metric) {
  const H = seasonHistory(metric);
  if (!H || !H.seasons.length) return null;
  const key = `acc:${metric}:${state.period}`;
  if (hcache.has(key)) return hcache.get(key);
  const sel = H.seasons.filter((x) => inPeriod(x.y));
  const out = { H, p10: [], p50: [], p90: [], rmax: [], rmin: [], n: sel.length, period: periodLabel(H) };
  for (let i = 0; i < H.len; i++) {
    const v = sel.map((x) => x.cum[i]).sort((a, b) => a - b);
    out.p10.push(quantile(v, 0.1)); out.p50.push(quantile(v, 0.5)); out.p90.push(quantile(v, 0.9));
    const pairs = H.seasons.map((x) => [x.cum[i], x.label]);
    out.rmax.push(extreme(pairs, 1)); out.rmin.push(extreme(pairs, -1));
  }
  hcache.set(key, out);
  return out;
}

// Daily percentiles pooled over ±7 days (selected period) and exact-date records (all years) for day number d.
function dailyStats(metric, d) {
  if (!C) return null;
  const key = `day:${metric}:${state.period}:${d}`;
  if (hcache.has(key)) return hcache.get(key);
  const t = dateOf(d), m = t.getUTCMonth(), dd = t.getUTCDate();
  const pool = [], pairs = [];
  for (let y = dateOf(C.s).getUTCFullYear(); y <= dateOf(C.t).getUTCFullYear(); y++) {
    if (m === 1 && dd === 29 && !isLeap(y)) continue;
    const h = dnUTC(y, m, dd);
    if (h < C.s || h > C.t) continue;
    const v = C[metric][h - C.s];
    if (v != null) pairs.push([v, y]);
    if (!inPeriod(y)) continue;
    for (let k = -7; k <= 7; k++) {
      const w = h + k >= C.s && h + k <= C.t ? C[metric][h + k - C.s] : null;
      if (w != null) pool.push(w);
    }
  }
  pool.sort((a, b) => a - b);
  const out = pairs.length ? { p10: quantile(pool, 0.1), p50: quantile(pool, 0.5), p90: quantile(pool, 0.9),
    rmax: extreme(pairs, 1), rmin: extreme(pairs, -1) } : null;
  hcache.set(key, out);
  return out;
}

// Rank of x among the historical values plus the current one ("6th lowest of 158"); record language included.
function rankOf(x, vals) {
  // values compared at display precision, so 0.004 in and 0 in tie the way the reader sees them
  const q = (v) => rnd(v, DEC), xq = q(x);
  let lo = 0, hi = 0;
  for (const v of vals) { const vq = q(v); if (vq < xq) lo++; else if (vq > xq) hi++; }
  const eq = vals.length - lo - hi, low = lo <= hi, r = (low ? lo : hi) + 1, n = vals.length + 1;
  if (!lo && !hi) return null; // every year has the same value (e.g. 0 CDD in November): nothing to rank
  const side = low ? "low" : "high";
  const word = (METRIC[state.metric].ranks || ["lowest", "highest"])[low ? 0 : 1];
  const text = r > 1 ? `${ord(r)} ${word}${eq ? " (tie)" : ""}`
    : eq ? `ties record ${side} (${eq + 1} years)` : `record ${side}`;
  return { text, n, r, eq, side, word, record: r === 1 && eq < 3 };
}
function rankNote(k, unit, tail) {
  if (!k) return null;
  if (k.r === 1 && k.eq) return `Tied for ${k.word} with ${k.eq} other ${unit}${tail}`;
  return `${cap(k.text)} of ${k.n} ${unit}${tail}`;
}
const windowVals = (H, a, b) => H.seasons.map((x) => { let c = 0; for (let i = a - H.s; i <= b - H.s; i++) c += x.daily[i]; return c; });
const cumVals = (H, d) => H.seasons.map((x) => x.cum[Math.max(0, Math.min(H.len - 1, d - H.s))]);
const windowRecords = (H, a, b) => {
  const vals = windowVals(H, a, b);
  const pairs = H.seasons.map((x, k) => [vals[k], dateOf(a).getUTCFullYear() + x.off]);
  return { lo: extreme(pairs, -1), hi: extreme(pairs, 1), vals };
};
const recCell = (r) => `${fmtN(r.v)} (${r.ties > 1 ? `${r.ties} yrs` : r.last})`;
const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);
const selQuantile = (H, vals, p) => quantile(vals.filter((_, k) => inPeriod(H.seasons[k].y)).sort((a, b) => a - b), p);

// ------------------------------------------------------------------ chart
function renderChart(host, cfg) {
  host.textContent = "";
  const W = Math.max(320, host.clientWidth);
  const H = cfg.height;
  const M = { l: 48, r: cfg.endLabels ? 88 : 14, t: 18, b: 26 };
  const iw = W - M.l - M.r, ih = H - M.t - M.b;
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, tabindex: 0, role: "img",
    "aria-label": cfg.aria }, host);

  let ys = [];
  for (const s of cfg.series) {
    if (s.scale === false) continue; // drawn (and clipped to the plot) but not allowed to stretch the axis
    for (const [x, y, y2] of s.points) if (x >= cfg.x0 && x <= cfg.x1) { ys.push(y); if (y2 != null) ys.push(y2); }
  }
  for (const r of cfg.refs || []) ys.push(r.y);
  if (cfg.zero) ys.push(0);
  if (!ys.length) ys = [0, 1];
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo || 1) * 0.06;
  if (!(cfg.zero && lo >= 0)) lo -= pad;
  if (cfg.floor0) lo = Math.max(0, lo); // amounts cannot go negative
  hi += pad;
  const ticks = niceTicks(lo, hi, cfg.ticks || 5);
  const y0 = ticks[0], y1 = ticks[ticks.length - 1];
  const tdec = ticks.length > 1 ? (String(rnd(ticks[1] - ticks[0], 6)).split(".")[1] || "").length : 0;
  const half = cfg.bars ? 0.5 : 0;
  const X = (x) => M.l + ((x - cfg.x0 + half) / (cfg.x1 - cfg.x0 + 2 * half || 1)) * iw;
  const Y = (y) => M.t + (1 - (y - y0) / (y1 - y0)) * ih;
  const pxDay = iw / (cfg.x1 - cfg.x0 + 2 * half || 1);

  // grid + y axis
  const g = el("g", { class: "tick" }, svg);
  for (const t of ticks) {
    el("line", { x1: M.l, x2: M.l + iw, y1: Y(t), y2: Y(t), style: { stroke: t === 0 ? "var(--axis)" : "var(--grid)", strokeWidth: 1 } }, g);
    el("text", { x: M.l - 8, y: Y(t) + 4, "text-anchor": "end", text: fmtN(t, tdec) }, g);
  }
  // x axis ticks
  const span = cfg.x1 - cfg.x0;
  const xt = el("g", { class: "axis" }, svg);
  // thin ticks so labels stay >= ~56 px apart (weekly Mondays, or month starts on long spans)
  const every = Math.max(1, Math.ceil(56 / ((span > 75 ? 30.4 : 7) * pxDay)));
  let k = 0;
  for (let d = cfg.x0; d <= cfg.x1; d++) {
    const t = dateOf(d);
    const show = span > 75 ? t.getUTCDate() === 1 : t.getUTCDay() === 1;
    if (!show) continue;
    if (k++ % every) continue;
    el("line", { x1: X(d), x2: X(d), y1: M.t + ih, y2: M.t + ih + 4, style: { stroke: "var(--axis)" } }, xt);
    el("text", { x: X(d), y: M.t + ih + 17, "text-anchor": "middle",
      text: span > 75 ? MON[t.getUTCMonth()] : fmtDay(d) }, xt);
  }
  el("line", { x1: M.l, x2: M.l + iw, y1: M.t + ih, y2: M.t + ih, style: { stroke: "var(--axis)" } }, svg);

  // forecast boundary
  if (cfg.split != null && cfg.split > cfg.x0 && cfg.split < cfg.x1) {
    const sx = X(cfg.split);
    el("line", { x1: sx, x2: sx, y1: M.t - 6, y2: M.t + ih, style: { stroke: "var(--axis)", strokeWidth: 1 } }, svg);
    el("text", { x: sx + 5, y: M.t - 6, class: "today-label", text: "Forecast →" }, svg);
    el("text", { x: sx - 5, y: M.t - 6, class: "today-label", "text-anchor": "end", text: "← Observed" }, svg);
  }

  const clipId = "clip" + Math.random().toString(36).slice(2);
  const cp = el("clipPath", { id: clipId }, svg);
  el("rect", { x: M.l - 6, y: M.t - 3, width: iw + 12, height: ih + 6 }, cp);
  const plot = el("g", { "clip-path": `url(#${clipId})` }, svg);

  // horizontal reference lines (lake freeze-over thresholds on the FDD chart), labelled at the left
  for (const r of cfg.refs || []) {
    el("line", { x1: M.l, x2: M.l + iw, y1: Y(r.y), y2: Y(r.y), style: { stroke: "var(--text-secondary)", strokeWidth: 1, strokeDasharray: "6 3" } }, plot);
    el("text", { x: M.l + 6, y: Y(r.y) - 4, class: "ref-label", text: r.label }, plot);
  }
  // bands (historical p10-p90) under everything else
  for (const s of cfg.series.filter((s) => s.type === "band")) {
    const pts = s.points.filter(([x]) => x >= cfg.x0 - 1 && x <= cfg.x1 + 1);
    if (pts.length < 2) continue;
    const top = pts.map(([x, , hi], i) => `${i ? "L" : "M"}${X(x).toFixed(1)},${Y(hi).toFixed(1)}`).join("");
    const bot = pts.slice().reverse().map(([x, lo]) => `L${X(x).toFixed(1)},${Y(lo).toFixed(1)}`).join("");
    el("path", { d: top + bot + "Z", style: { fill: s.color, stroke: "none" } }, plot);
  }
  // bars (observed daily) - 4px rounded data end, square at baseline
  for (const s of cfg.series.filter((s) => s.type === "bar")) {
    const bw = Math.max(2, Math.min(24, pxDay - 2));
    for (const [x, y] of s.points) {
      if (x < cfg.x0 || x > cfg.x1 || !y) continue;
      const x0 = X(x) - bw / 2, yb = Y(Math.max(0, y0)), yt = Y(y);
      const h = yb - yt, r = Math.min(4, h, bw / 2);
      el("path", { d: `M${x0},${yb}V${yt + r}Q${x0},${yt} ${x0 + r},${yt}H${x0 + bw - r}Q${x0 + bw},${yt} ${x0 + bw},${yt + r}V${yb}Z`,
        style: { fill: s.color } }, plot);
    }
  }
  // lines
  for (const s of cfg.series.filter((s) => s.type === "line")) {
    const pts = s.points.filter(([x]) => x >= cfg.x0 - 1 && x <= cfg.x1 + 1);
    if (!pts.length) continue;
    const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join("");
    el("path", { d, style: { fill: "none", stroke: s.color, strokeWidth: s.width || 2, strokeLinejoin: "round",
      strokeLinecap: "round", strokeDasharray: s.dash || null } }, plot);
    if (s.dots) {
      for (const [x, y] of pts) {
        if (x < cfg.x0 || x > cfg.x1) continue;
        el("circle", { cx: X(x), cy: Y(y), r: 3, style: { fill: s.color, stroke: "var(--surface-1)", strokeWidth: 1.5 } }, plot);
      }
    }
  }
  // direct end labels, only when they do not collide (legend always carries identity)
  if (cfg.endLabels) {
    const labs = [];
    for (const s of cfg.series.filter((s) => s.endLabel)) {
      const pts = s.points.filter(([x]) => x >= cfg.x0 && x <= cfg.x1);
      if (!pts.length) continue;
      const [x, y] = pts[pts.length - 1];
      labs.push({ s, x: X(x), y: Y(y), v: y });
    }
    labs.sort((a, b) => a.y - b.y);
    const clear = labs.every((l, i) => i === 0 || l.y - labs[i - 1].y >= 14);
    if (clear) {
      for (const l of labs) {
        el("circle", { cx: l.x, cy: l.y, r: 4, style: { fill: l.s.color, stroke: "var(--surface-1)", strokeWidth: 2 } }, svg);
        el("text", { x: l.x + 9, y: l.y + 4, class: "end-label", text: `${l.s.name} ${fmtN(l.v)}` }, svg);
      }
    } else {
      for (const l of labs) el("circle", { cx: l.x, cy: l.y, r: 4, style: { fill: l.s.color, stroke: "var(--surface-1)", strokeWidth: 2 } }, svg);
    }
  }

  // crosshair + tooltip (one readout, every series at that day)
  const cross = el("line", { y1: M.t, y2: M.t + ih, style: { stroke: "var(--text-muted)", strokeWidth: 1, display: "none" } }, svg);
  const marks = el("g", {}, svg);
  const hit = el("rect", { x: M.l, y: M.t, width: iw, height: ih, style: { fill: "transparent", cursor: "crosshair" } }, svg);
  const tip = document.getElementById("tip");
  let cur = null;

  function show(day, cx, cy) {
    day = Math.max(cfg.x0, Math.min(cfg.x1, day));
    cur = day;
    cross.setAttribute("x1", X(day)); cross.setAttribute("x2", X(day)); cross.style.display = "";
    marks.textContent = "";
    tip.textContent = "";
    el("div", { class: "t-date", text: fmtDayLong(day) + (day > D.lastObs ? " · forecast" : "") }, tip);
    let any = false;
    for (const s of cfg.series) {
      const p = s.points.find(([x]) => x === day);
      if (!p) continue;
      any = true;
      if (s.type === "line" && !s.quiet) el("circle", { cx: X(day), cy: Y(p[1]), r: 4, style: { fill: s.color, stroke: "var(--surface-1)", strokeWidth: 2 } }, marks);
      const row = el("div", { class: "t-row" }, tip);
      const rect = s.type === "bar" || s.type === "band";
      const key = el("span", { class: rect ? "key-rect" : "key-line" }, row);
      if (rect) key.style.background = s.color; else { key.style.borderColor = s.color; if (s.keyStyle) key.style.borderTopStyle = s.keyStyle; }
      const f = s.fmt || fmtN;
      el("b", { text: s.type === "band" ? `${f(p[1])}–${f(p[2])}` : f(p[1]) }, row);
      el("span", { class: "n", text: s.name }, row);
      const ex = "extra" in s ? s.extra?.(day) : cfg.extra?.(s, day);
      if (ex) el("span", { class: "x", text: ex }, row);
    }
    if (!any) { tip.hidden = true; return; }
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    let left = cx + 16, top = cy - r.height / 2;
    if (left + r.width > window.innerWidth - 8) left = cx - r.width - 16;
    top = Math.max(8, Math.min(window.innerHeight - r.height - 8, top));
    tip.style.left = left + "px"; tip.style.top = top + "px";
  }
  function hide() { cross.style.display = "none"; marks.textContent = ""; tip.hidden = true; }
  const dayAt = (clientX) => {
    const b = svg.getBoundingClientRect();
    const px = (clientX - b.left) * (W / b.width);
    return Math.round(cfg.x0 - half + ((px - M.l) / iw) * (cfg.x1 - cfg.x0 + 2 * half));
  };
  hit.addEventListener("pointermove", (ev) => show(dayAt(ev.clientX), ev.clientX, ev.clientY));
  hit.addEventListener("pointerleave", hide);
  svg.addEventListener("focus", () => {
    const b = svg.getBoundingClientRect();
    const d = cur ?? Math.min(cfg.x1, D.lastObs + 1);
    show(d, b.left + (X(d) / W) * b.width, b.top + b.height / 2);
  });
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (ev) => {
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    ev.preventDefault();
    const d = (cur ?? D.lastObs) + (ev.key === "ArrowRight" ? 1 : -1);
    const b = svg.getBoundingClientRect();
    const dd = Math.max(cfg.x0, Math.min(cfg.x1, d));
    show(dd, b.left + (X(dd) / W) * b.width, b.top + b.height / 2);
  });
}

function legend(host, items) {
  host.textContent = "";
  for (const it of items) {
    const s = el("span", {}, host);
    const k = el("span", { class: it.type === "bar" || it.type === "band" ? "key-rect" : it.type === "dot" ? "key-dot" : "key-line" }, s);
    if (it.type === "bar" || it.type === "band" || it.type === "dot") k.style.background = it.color;
    else { k.style.borderColor = it.color; if (it.keyStyle) k.style.borderTopStyle = it.keyStyle; }
    s.appendChild(document.createTextNode(it.name));
  }
}

// ------------------------------------------------------------------ views
function drawAccumulation() {
  const mt = state.metric, M = METRIC[mt];
  const { s, e, label } = season(mt);
  const dep = state.mode === "dep";
  const last = Math.min(e, D.maxDay);
  const nc = normalCum(mt, s, Math.max(e, D.maxDay));
  const oc = obsCum(mt, s);
  const base = oc.size ? oc.get(D.lastObs) : 0;
  const v = (d, val) => (dep ? val - nc.get(d) : val);

  const x0 = state.span === "season" ? s : Math.max(s, D.lastObs - 30);
  const x1 = state.span === "season" ? e : Math.max(last, x0 + 7);

  const series = [];
  const A = accStats(mt);
  const zoomed = state.span !== "season"; // records far from the last month would flatten it
  const days = [];
  for (let d = s; d <= e; d++) days.push(d);
  if (A) {
    series.push({ id: "rmax", name: "Record high", type: "line", color: "var(--record)", width: 1.25, dash: "1 3",
      keyStyle: "dotted", quiet: true, scale: !zoomed, points: days.map((d) => [d, v(d, A.rmax[d - s].v)]), extra: (d) => A.rmax[d - s]?.label });
    series.push({ id: "band", name: "p10–p90", type: "band", color: "var(--band)", extra: null,
      points: days.map((d) => [d, v(d, A.p10[d - s]), v(d, A.p90[d - s])]) });
    series.push({ id: "p50", name: "Median", type: "line", color: "var(--normal)", width: 1.5, dash: "5 4",
      keyStyle: "dashed", quiet: true, extra: null, points: days.map((d) => [d, v(d, A.p50[d - s])]) });
  }
  series.push({ id: "normal", name: dep ? "Normal (0)" : "Normal", type: "line", color: "var(--normal)", width: 1.5,
    points: [...nc].filter(([d]) => d <= e).map(([d, c]) => [d, v(d, c)]) });
  if (A) {
    series.push({ id: "rmin", name: "Record low", type: "line", color: "var(--record)", width: 1.25, dash: "1 3",
      keyStyle: "dotted", quiet: true, scale: !zoomed, points: days.map((d) => [d, v(d, A.rmin[d - s].v)]), extra: (d) => A.rmin[d - s]?.label });
  }
  series.push({ id: "obs", name: "Observed", type: "line", color: "var(--obs)",
    points: [...oc].map(([d, c]) => [d, v(d, c)]), endLabel: false });
  const live = liveFor(mt);
  for (const m of live) {
    const pts = [];
    if (oc.size) pts.push([D.lastObs, v(D.lastObs, base)]);
    let c = base;
    for (let d = m.first; d <= Math.min(mLast(m, mt), e); d++) { c += m.by.get(d)[mt]; pts.push([d, v(d, c)]); }
    series.push({ id: m.id, name: m.label, type: "line", color: m.color, points: pts, endLabel: true });
    if (m.members) {
      const band = oc.size ? [[D.lastObs, v(D.lastObs, base), v(D.lastObs, base)]] : [];
      for (const [d, sums] of memberRuns(m, mt, m.first, Math.min(mLast(m, mt), e))) {
        const q = sortedNum(sums);
        band.push([d, v(d, base + quantile(q, 0.1)), v(d, base + quantile(q, 0.9))]);
      }
      series.push({ id: `${m.id}-spread`, name: `${m.label} members p10–p90`, type: "band", color: m.spread, extra: null, points: band });
    }
  }
  const refs = mt === "fdd" && !dep ? lakeRefs() : [];
  renderChart(document.getElementById("acc-chart"), {
    height: 320, x0, x1, series, refs, split: D.lastObs + 0.5, zero: dep || state.span === "season", endLabels: true,
    floor0: !dep, // season totals never go below zero
    aria: `${M.name} accumulated since ${label.split(" – ")[0]}, observed, normal and model forecasts`,
    extra: (s, d) => {
      if (s.id === "normal" || dep) return null;
      const n = nc.get(d);
      return n == null ? null : `${fmtSigned(series.find((x) => x.id === s.id).points.find(([x]) => x === d)[1] - n)} vs nml`;
    },
  });
  document.getElementById("acc-title").textContent =
    `${M.acc} ${dep ? "departure from normal" : "accumulated"}, ${M.per} to date (${label})`;
  legend(document.getElementById("acc-legend"), [
    { name: "Observed", color: "var(--obs)" }, { name: "Normal 1991–2020", color: "var(--normal)" },
    ...(A ? [{ name: `Median ${A.period}`, color: "var(--normal)", keyStyle: "dashed" },
      { name: `p10–p90 ${A.period}`, color: "var(--band)", type: "band" },
      { name: `Records since ${A.H.seasons[0].y}`, color: "var(--record)", keyStyle: "dotted" }] : []),
    ...(refs.length ? [{ name: "Lake freeze-over threshold", color: "var(--text-secondary)", keyStyle: "dashed" }] : []),
    ...live.flatMap((m) => [{ name: `${m.label} ${fmtInit(m.init)}`, color: m.color },
      ...(m.members ? [{ name: `${m.label} members p10–p90`, color: m.spread, type: "band" }] : [])]),
  ]);
}

function drawDaily() {
  const mt = state.metric, M = METRIC[mt];
  const x0 = D.lastObs - 13, x1 = D.maxDay;
  const series = [];
  const obsPts = [];
  for (let d = x0; d <= D.lastObs; d++) { const r = D.obsBy.get(d); if (r) obsPts.push([d, r[mt]]); }
  series.push({ id: "obs", name: "Observed", type: "bar", color: "var(--obs-bar)", points: obsPts });
  // NCEI daily snowfall normals are rounded to 0.1 in and zigzag 0.1/0.2; the daily chart draws their 7-day mean
  const smooth = mt === "snow";
  const nAt = (d) => {
    if (!smooth) return D.normBy.get(d)?.[mt];
    const w = [];
    for (let k = -3; k <= 3; k++) { const v = D.normBy.get(d + k)?.[mt]; if (v != null) w.push(v); }
    return w.length === 7 ? w.reduce((a, b) => a + b) / 7 : null;
  };
  const nPts = [];
  for (let d = x0; d <= x1; d++) { const v = nAt(d); if (v != null) nPts.push([d, v]); }
  const nName = smooth ? "Normal (7-day mean)" : "Normal";
  series.push({ id: "normal", name: nName, type: "line", color: "var(--normal)", width: 1.5, points: nPts,
    fmt: (v) => (mt === "fdd" ? v.toFixed(1) : smooth ? fmtN(v, 2) : fmtN(v)) });
  const st = [];
  if (C) for (let d = x0; d <= x1; d++) { const q = dailyStats(mt, d); if (q) st.push([d, q]); }
  // daily precip/snow records (often 1-2 in) would flatten the bars, so those charts show the band only
  const recs = st.length && !M.amount;
  if (st.length) {
    series.push({ id: "band", name: "p10–p90", type: "band", color: "var(--band)", extra: null,
      points: st.map(([d, q]) => [d, q.p10, q.p90]) });
  }
  if (recs) {
    for (const [id, k, name] of [["rmax", "rmax", "Record high"], ["rmin", "rmin", "Record low"]]) {
      const by = new Map(st.map(([d, q]) => [d, q[k]]));
      series.push({ id, name, type: "line", color: "var(--record)", width: 1.25, dash: "1 3", keyStyle: "dotted", quiet: true,
        points: st.map(([d, q]) => [d, q[k].v]), extra: (d) => by.get(d)?.label });
    }
  }
  const live = liveFor(mt);
  for (const m of live) {
    const pts = [];
    for (let d = m.first; d <= mLast(m, mt); d++) pts.push([d, m.by.get(d)[mt]]);
    series.push({ id: m.id, name: m.label, type: "line", color: m.color, points: pts, dots: true });
  }
  renderChart(document.getElementById("daily-chart"), {
    height: 260, x0, x1, series, split: D.lastObs + 0.5, zero: true, bars: true,
    aria: `Daily ${M.name.toLowerCase()}: last two weeks observed and model forecasts`,
    extra: (s, d) => {
      const r = s.id === "obs" ? D.obsBy.get(d) : s.id === "normal" ? D.normBy.get(d) : D.models.find((m) => m.id === s.id)?.by.get(d);
      return r && r.tmax != null ? `${Math.round(r.tmax)}/${Math.round(r.tmin)}°F` : null;
    },
  });
  document.getElementById("daily-title").textContent = M.daily || `Daily ${M.short} (${M.base})`;
  const H = seasonHistory(mt);
  const hist = st.length && H?.seasons.length;
  legend(document.getElementById("daily-legend"), [
    { name: "Observed", color: "var(--obs-bar)", type: "bar" }, { name: nName, color: "var(--normal)" },
    ...(hist ? [{ name: `p10–p90 ${periodLabel(H)} (±7 days)`, color: "var(--band)", type: "band" }] : []),
    ...(hist && recs ? [{ name: "Daily records", color: "var(--record)", keyStyle: "dotted" }] : []),
    ...live.map((m) => ({ name: m.label, color: m.color })),
  ]);
}

function drawTiles() {
  const mt = state.metric, M = METRIC[mt];
  const { s, e } = season(mt);
  const host = document.getElementById("tiles");
  host.textContent = "";
  const oc = obsCum(mt, s);
  const std = oc.size ? oc.get(D.lastObs) : 0;
  const nstd = D.lastObs >= s ? sumNormal(mt, s, Math.min(D.lastObs, e)) : 0;
  const H = seasonHistory(mt);
  const has = H && H.seasons.length;
  const since = has ? H.seasons[0].y : null;
  const tile = (label, value, delta, color, note) => {
    const t = el("div", { class: "tile" }, host);
    const l = el("div", { class: "label" }, t);
    if (color) { const k = el("span", { class: "key-line" }, l); k.style.borderColor = color; }
    l.appendChild(document.createTextNode(label));
    el("div", { class: "value", text: value }, t);
    el("div", { class: "delta", text: delta }, t);
    if (note) el("div", { class: "delta rank-note", text: note }, t);
  };
  const u = M.unit ? ` ${M.unit}` : "";
  const per = M.per === "year" ? "years" : "seasons";
  const stdRank = has && D.lastObs >= s ? rankOf(std, cumVals(H, Math.min(D.lastObs, e))) : null;
  tile(`${M.short} ${M.per} to date`, fmtN(std) + u,
    `${fmtSigned(std - nstd)} vs normal (${fmtN(nstd)}) · through ${fmtDay(D.lastObs)}`, null,
    rankNote(stdRank, per, ` since ${since}`));
  const winNote = (v, x, y) => { if (!has) return null; const r = rankOf(v, windowVals(H, x, y)); return rankNote(r, "years", " for these dates"); };
  const a = D.lastObs + 1, b = Math.min(D.lastObs + 14, e);
  if (b < a) return;
  const nwin = sumNormal(mt, a, b);
  for (const m of D.shown) {
    if (m.error) { tile(`${m.label}: unavailable`, "—", m.error.slice(0, 60), m.color); continue; }
    const ml = mLast(m, mt);
    if (ml < a) {
      tile(m.label, "—", mt === "snow" && m.id === "wn3" ? "WN3 has no snowfall output" : `No ${M.name.toLowerCase()} in this run`, m.color);
      continue;
    }
    const sum = sumModel(m, mt, a, b);
    if (sum == null) {
      const part = sumModel(m, mt, a, ml);
      tile(`${m.label}, next ${ml - a + 1} days`, fmtN(part) + u, `${fmtSigned(part - sumNormal(mt, a, ml))} vs normal · run ends ${fmtDay(ml)}`, m.color,
        winNote(part, a, ml));
    } else {
      tile(`${m.label}, ${fmtDay(a)}–${fmtDay(b)}`, fmtN(sum) + u, `${fmtSigned(sum - nwin)} vs normal (${fmtN(nwin)})`, m.color, winNote(sum, a, b));
    }
  }
}

function drawSummary() {
  const mt = state.metric, M = METRIC[mt];
  const { s, e } = season(mt);
  const t = document.getElementById("summary");
  t.textContent = "";
  const a = D.lastObs + 1;
  // the longest run (GEFS 35 days, ECMWF 46d) adds weeks 3-4 (and 5-6) columns and a second season total at its last day
  const reach = Math.min(e, Math.max(a - 1, ...liveFor(mt).map((m) => mLast(m, mt))));
  const wins = [[a, a + 6, "Days 1–7"], [a + 7, a + 13, "Days 8–14"],
    ...(reach >= a + 27 ? [[a + 14, a + 27, "Weeks 3–4"]] : []), ...(reach >= a + 41 ? [[a + 28, a + 41, "Weeks 5–6"]] : []),
    [a, a + 13, "Days 1–14"]]
    .map(([x, y, n]) => [x, Math.min(y, e), n]).filter(([x, y]) => y >= x);
  const end14 = wins.length ? wins[wins.length - 1][1] : D.lastObs;
  const ends = [end14, ...(reach >= a + 27 ? [reach] : [])];
  const totName = M.per === "year" ? "Year total" : "Season total";
  const head = el("thead", {}, t);
  const hr = el("tr", {}, head);
  el("th", { text: M.unit ? `${M.short} (${M.unit})` : M.short }, hr);
  for (const [x, y, n] of wins) {
    const th = el("th", {}, hr);
    th.appendChild(document.createTextNode(n));
    el("br", {}, th);
    el("span", { class: "muted", text: `${fmtDay(x)}–${fmtDay(y)}` }, th);
  }
  for (const end of ends) {
    const th = el("th", {}, hr);
    th.appendChild(document.createTextNode(totName));
    el("br", {}, th);
    el("span", { class: "muted", text: `through ${fmtDay(end)}` }, th);
  }

  const body = el("tbody", {}, t);
  const oc = obsCum(mt, s);
  const std = oc.size ? oc.get(D.lastObs) : 0;
  const nrow = el("tr", {}, body);
  el("td", { text: "Normal 1991–2020" }, nrow);
  for (const [x, y] of wins) el("td", { text: fmtN(sumNormal(mt, x, y)) }, nrow);
  for (const end of ends) el("td", { text: fmtN(sumNormal(mt, s, end)) }, nrow);
  const H = seasonHistory(mt);
  const has = H && H.seasons.length;
  const ctx = has ? wins.map(([x, y]) => windowRecords(H, x, y)) : [];
  const sVals = has ? ends.map((end) => cumVals(H, Math.min(end, e))) : [];
  const rankDiv = (td, v, vals) => {
    if (!has) return;
    const r = rankOf(v, vals);
    if (r) el("div", { class: r.record ? "rank rec" : "rank", text: r.text }, td);
  };
  // ensemble cells: the members' p10-p90 and how many members would set a record
  const memberDiv = (td, sums, off, vals) => {
    if (!sums) return;
    const q = sortedNum(sums.map((x) => off + x));
    el("div", { class: "rank", text: `members ${fmtN(quantile(q, 0.1))}–${fmtN(quantile(q, 0.9))}` }, td);
    if (!has) return;
    const lo = rnd(Math.min(...vals), DEC), hi = rnd(Math.max(...vals), DEC);
    const nlo = q.filter((x) => rnd(x, DEC) < lo).length, nhi = q.filter((x) => rnd(x, DEC) > hi).length;
    for (const [k, w] of [[nlo, "below the record low"], [nhi, "above the record high"]]) {
      if (k) el("div", { class: "rank rec", text: `${k} of ${q.length} ${w}` }, td);
    }
  };
  for (const m of D.shown) {
    const r = el("tr", {}, body);
    const c0 = el("td", {}, r);
    const k = el("span", { class: "key-line" }, c0); k.style.borderColor = m.color; k.style.marginRight = "8px";
    c0.appendChild(document.createTextNode(m.error ? `${m.label} (unavailable)` : `${m.label} ${fmtInit(m.init)}`));
    if (!m.error && mLast(m, mt) < a) el("span", { class: "muted", text: mt === "snow" && m.id === "wn3" ? " · no snowfall output" : " · not in this run" }, c0);
    else if (!m.error && m.members) el("span", { class: "muted", text: ` · ${m.members}-member mean` }, c0);
    wins.forEach(([x, y], wi) => {
      const v = m.error ? null : sumModel(m, mt, x, y);
      const td = el("td", {}, r);
      if (v == null) { td.textContent = "—"; td.className = "muted"; return; }
      el("span", { class: "dd", text: fmtN(v) }, td);
      el("span", { class: "muted", text: `  ${fmtSigned(v - sumNormal(mt, x, y))}` }, td);
      rankDiv(td, v, ctx[wi]?.vals);
      if (m.members) memberDiv(td, memberSums(m, mt, x, y), 0, ctx[wi]?.vals);
    });
    ends.forEach((end, ei) => {
      const v = m.error || end < a ? null : sumModel(m, mt, a, end);
      const td = el("td", {}, r);
      if (v == null) { td.textContent = "—"; td.className = "muted"; return; }
      el("span", { class: "dd", text: fmtN(std + v) }, td);
      el("span", { class: "muted", text: `  ${fmtSigned(std + v - sumNormal(mt, s, end))}` }, td);
      rankDiv(td, std + v, sVals[ei]);
      if (m.members) memberDiv(td, memberSums(m, mt, a, end), std, sVals[ei]);
    });
  }
  if (has) {
    const A = accStats(mt), per = periodLabel(H);
    const row = (name, cells, first) => {
      const r = el("tr", { class: first ? "ctx first" : "ctx" }, body);
      el("td", { text: name }, r);
      for (const c of cells) el("td", { text: c }, r);
    };
    const ei = ends.map((end) => Math.min(end, e) - s);
    row(`Median ${per}`, [...ctx.map((c) => fmtN(selQuantile(H, c.vals, 0.5))), ...ei.map((i) => fmtN(A.p50[i]))], true);
    row(`p10–p90 ${per}`, [...ctx.map((c) => `${fmtN(selQuantile(H, c.vals, 0.1))}–${fmtN(selQuantile(H, c.vals, 0.9))}`),
      ...ei.map((i) => `${fmtN(A.p10[i])}–${fmtN(A.p90[i])}`)]);
    row("Record low", [...ctx.map((c) => recCell(c.lo)), ...ei.map((i) => recCell(A.rmin[i]))]);
    row("Record high", [...ctx.map((c) => recCell(c.hi)), ...ei.map((i) => recCell(A.rmax[i]))]);
  }
  const unit = M.unit ? ` ${M.unit}` : "";
  const ens = D.live.filter((m) => m.members);
  document.getElementById("summary-note").textContent =
    `Departures (small figures) are model minus normal; positive means ${M.more} than normal. ` +
    `${M.per === "year" ? "Year" : "Season"} total = observed ${fmtN(std)}${unit} through ${fmtDay(D.lastObs)} plus the model's forecast. ` +
    `"—" means the run does not cover the whole window.` +
    (has ? ` Ranks place each forecast among the same dates in every year since ${H.seasons[0].y} (${H.seasons.length} complete ${M.per === "year" ? "years" : "seasons"} plus this one); ` +
      `record rows use all years, median and p10–p90 the selected period.` : "") +
    (ens.length ? ` ${ens.map((m) => m.label).join(", ")}: the value is the member mean; "members" gives the 10th–90th percentile of the ${ens.map((m) => m.members).join(" and ")} members' own totals` +
      (has ? `, and the count is how many of them would beat the all-time record.` : ".") : "");
}

function drawDailyTable() {
  const mt = state.metric, M = METRIC[mt];
  const t = document.getElementById("daily-table");
  t.textContent = "";
  const head = el("thead", {}, t);
  const g = el("tr", { class: "group" }, head);
  el("th", {}, g);
  el("th", { colspan: 2, text: "Normal" }, g);
  for (const m of D.live) {
    const th = el("th", { colspan: 2 }, g);
    const k = el("span", { class: "key-line" }, th); k.style.borderColor = m.color; k.style.marginRight = "6px";
    th.appendChild(document.createTextNode(m.label));
  }
  const h = el("tr", {}, head);
  el("th", { text: "Date" }, h);
  el("th", { text: "Hi/Lo" }, h); el("th", { text: M.short }, h);
  for (const _ of D.live) { el("th", { text: "Hi/Lo °F" }, h); el("th", { text: M.short }, h); }
  const body = el("tbody", {}, t);
  let blended = false;
  for (let d = D.lastObs + 1; d <= D.maxDay; d++) {
    const r = el("tr", { class: [0, 6].includes(dateOf(d).getUTCDay()) ? "weekend" : null }, body);
    el("td", { text: fmtDayLong(d) }, r);
    const n = D.normBy.get(d);
    el("td", { class: "muted", text: n ? `${n.tmax}/${n.tmin}` : "—" }, r);
    el("td", { class: "muted", text: n?.[mt] != null ? (mt === "fdd" ? n.fdd.toFixed(1) : fmtN(n[mt])) : "—" }, r);
    for (const m of D.live) {
      const x = m.by.get(d);
      if (!x || d > m.last) { el("td", { class: "muted", text: "—" }, r); el("td", { class: "muted", text: "—" }, r); continue; }
      el("td", { text: `${Math.round(x.tmax)}/${Math.round(x.tmin)}${x.blend ? " †" : ""}` }, r);
      const td = el("td", { class: x[mt] == null ? "muted" : null }, r);
      el("span", { class: "dd", text: x[mt] == null ? "—" : fmtN(x[mt]) }, td);
      if (x.blend) blended = true;
    }
  }
  const notes = [];
  if (blended) notes.push("† Run starts after local midnight: the hours before its first forecast hour use observed ASOS temperatures (and hourly precipitation) at MSN.");
  notes.push("Climate day = local standard time midnight to midnight (06–06 UTC).");
  if (M.amount) notes.push("Model snowfall is liquid equivalent × 10 (10:1): GFS and each GEFS member split their precipitation by their own snow fraction, ECMWF IFS and each ECMWF 46d member use their snowfall field, WN3 has no snowfall output.");
  const ens = D.live.filter((m) => m.members);
  if (ens.length) notes.push(`${ens.map((m) => m.label).join(" and ")} columns are the mean of ${ens.length > 1 ? "their" : "its"} members' daily values.`);
  else notes.push("Degree days follow NWS rounding: whole-degree max and min, mean rounded half up.");
  document.getElementById("daily-note").textContent = notes.join(" ");
}

// ------------------------------------------------------------------ lake ice (lakes.json + climo.json)
const LAKE_SINCE = 1869; // first winter with daily FDD in climo.json

// Every winter since 1869 with a freeze-over date: FDD since Oct 1 through the day before the first freeze-over.
// The lake's threshold is the median of those; the hindcast places each past freeze-over on the day after the
// running FDD first reached it, to say how far that usually misses.
function lakeStats(lake) {
  const key = `lake:${lake.id}`;
  if (hcache.has(key)) return hcache.get(key);
  const rows = [];
  for (const [ys, w] of Object.entries(lake.winters)) {
    const y = +ys, f = w.spells[0]?.[0];
    if (!f || y < LAKE_SINCE || !C) continue;
    const s = dnUTC(y, 9, 1), fd = dn(f);
    if (s < C.s || fd - 1 > C.t) continue;
    let acc = 0;
    for (let d = s; d < fd; d++) acc += C.fdd[d - C.s];
    rows.push({ y, s, fd, acc, off: fd - dnUTC(y, 11, 1) });
  }
  let out = null;
  if (rows.length >= 30) {
    const a = sortedNum(rows.map((r) => r.acc));
    const T = quantile(a, 0.5);
    let within = 0, miss = 0;
    for (const r of rows) {
      const end = Math.min(C.t, dnUTC(r.y + 1, 3, 31));
      let c = 0, d = r.s;
      while (d <= end && c < T) { c += C.fdd[d - C.s]; d++; }
      const err = Math.abs(d - r.fd);
      miss += err; if (err <= 7) within++;
    }
    const offs = sortedNum(rows.map((r) => r.off)), mid = quantile(offs, 0.5);
    out = { rows, T, q25: quantile(a, 0.25), q75: quantile(a, 0.75), n: rows.length, y0: rows[0].y,
      y1: rows[rows.length - 1].y, within: within / rows.length, mae: miss / rows.length,
      maeClim: rows.reduce((t, r) => t + Math.abs(r.off - mid), 0) / rows.length };
  }
  hcache.set(key, out);
  return out;
}

// Lakes worth showing this season: only Oct 1 - Apr 30, and only with both history files loaded.
function lakeList() {
  const { e } = season("fdd");
  if (!L || !C || D.lastObs > e) return [];
  return L.lakes.map((lk) => ({ lk, st: lakeStats(lk) })).filter((x) => x.st);
}
const lakeShort = (lk) => lk.name.replace(/^Lake /, "");
function lakeRefs() {
  if (state.lakes !== "on") return [];
  return lakeList().map(({ lk, st }) => ({ y: st.T, label: `${lakeShort(lk)} freezes over ≈ ${fmtN(st.T, 0)}` }));
}

function drawLakes() {
  const card = document.getElementById("lakes");
  const lakes = lakeList();
  const ctl = document.getElementById("lakes-ctl");
  ctl.hidden = !lakes.length;
  for (const b of ctl.querySelectorAll("button")) b.setAttribute("aria-checked", String(b.dataset.v === state.lakes));
  card.hidden = !lakes.length || state.lakes !== "on";
  if (card.hidden) return;
  const { s, e } = season("fdd");
  const y0 = dateOf(s).getUTCFullYear();
  const oc = obsCum("fdd", s);
  const base = oc.size ? oc.get(D.lastObs) : 0;
  // each shown run's running season FDD from the last observed day, plus member totals for ensembles
  const runs = liveFor("fdd").map((m) => {
    const b = Math.min(mLast(m, "fdd"), e), pts = [];
    let c = base;
    for (let d = m.first; d <= b; d++) { c += m.by.get(d).fdd; pts.push([d, c]); }
    const mem = m.members ? memberRuns(m, "fdd", m.first, b).map(([d, v]) => [d, v.map((x) => base + x)]) : null;
    return { m, pts, mem: mem && mem.length === pts.length ? mem : null };
  }).filter((r) => r.pts.length);
  const host = document.getElementById("lake-gauges");
  host.textContent = "";
  const per = state.period === "all" ? `since ${LAKE_SINCE}` : `${RECENT[0]}–${RECENT[1]}`;
  let anyMembers = false;
  // every lake's box goes in first, so each gauge is measured at its final column width
  const boxes = lakes.map(() => el("div", { class: "lake" }, host));
  for (const [i, { lk, st }] of lakes.entries()) {
    const box = boxes[i];
    const head = el("div", { class: "lake-head" }, box);
    el("h3", { text: lk.name }, head);
    const sp = lk.winters[String(y0)]?.spells || [];
    const lastSp = sp[sp.length - 1];
    const frozen = sp.some((p) => p[0]);
    let status = base >= st.T ? `Past the usual threshold; no freeze-over reported yet` : "Not frozen over yet";
    if (lastSp && lastSp[0] && !lastSp[1]) status = `Frozen over since ${fmtDay(dn(lastSp[0]))}`;
    else if (lastSp && lastSp[1]) status = `Ice ${lastSp[0] ? fmtDay(dn(lastSp[0])) : "?"}–${fmtDay(dn(lastSp[1]))}, open now`;
    el("span", { class: "lake-status", text: status }, head);

    // gauge: track, middle half of past winters, threshold, observed so far, where each run ends
    const ends = runs.map((r) => r.pts[r.pts.length - 1][1]);
    const memEnd = runs.filter((r) => r.mem).map((r) => ({ r, q: sortedNum(r.mem[r.mem.length - 1][1]) }));
    const ticks = niceTicks(0, Math.max(st.q75 * 1.1, base, ...ends, ...memEnd.map((x) => quantile(x.q, 0.9))), 4);
    const vmax = ticks[ticks.length - 1];
    const W = Math.max(280, box.clientWidth), Hh = 62 + 6 * Math.max(0, memEnd.length - 1), P = { l: 6, r: 10 };
    const X = (v) => P.l + (Math.max(0, Math.min(v, vmax)) / vmax) * (W - P.l - P.r);
    const svg = el("svg", { viewBox: `0 0 ${W} ${Hh}`, width: W, height: Hh, role: "img",
      "aria-label": `${lk.name}: ${fmtN(base, 0)} FDD since Oct 1; freeze-over usually near ${fmtN(st.T, 0)}` }, box);
    const ty = 24, th = 8;
    el("rect", { x: X(0), y: ty, width: X(vmax) - X(0), height: th, rx: 4, style: { fill: "var(--wash)" } }, svg);
    const iqr = el("rect", { x: X(st.q25), y: ty, width: X(st.q75) - X(st.q25), height: th, style: { fill: "var(--lake-iqr)" } }, svg);
    el("title", { text: `Middle half of past winters froze over between ${fmtN(st.q25, 0)} and ${fmtN(st.q75, 0)} FDD` }, iqr);
    if (base > 0) {
      const x1 = X(base), r = Math.min(4, x1 - X(0));
      const ob = el("path", { d: `M${X(0)},${ty}H${x1 - r}Q${x1},${ty} ${x1},${ty + r}V${ty + th - r}Q${x1},${ty + th} ${x1 - r},${ty + th}H${X(0)}Z`,
        style: { fill: "var(--obs)" } }, svg);
      el("title", { text: `Observed: ${fmtN(base, 0)} FDD Oct 1 – ${fmtDay(D.lastObs)}` }, ob);
    }
    // one bar per ensemble, stacked under the track
    memEnd.forEach(({ r, q }, j) => {
      anyMembers = true;
      const a = X(quantile(q, 0.1)), b = X(quantile(q, 0.9));
      const sb = el("rect", { x: a, y: ty + th + 4 + 6 * j, width: Math.max(2, b - a), height: 4, rx: 2, style: { fill: r.m.spread } }, svg);
      el("title", { text: `${r.m.label} members p10–p90 by ${fmtDay(r.pts[r.pts.length - 1][0])}: ${fmtN(quantile(q, 0.1), 0)}–${fmtN(quantile(q, 0.9), 0)} FDD` }, sb);
    });
    el("line", { x1: X(st.T), x2: X(st.T), y1: ty - 5, y2: ty + th + 5, style: { stroke: "var(--text-primary)", strokeWidth: 2 } }, svg);
    const tl = Math.max(P.l + 40, Math.min(W - P.r - 40, X(st.T)));
    el("text", { x: tl, y: ty - 9, "text-anchor": "middle", class: "ref-label", text: `freeze-over ≈ ${fmtN(st.T, 0)}` }, svg);
    runs.forEach((r, k) => {
      const c = el("circle", { cx: X(ends[k]), cy: ty + th / 2, r: 5, style: { fill: r.m.color, stroke: "var(--surface-1)", strokeWidth: 2 } }, svg);
      el("title", { text: `${r.m.label} ${fmtInit(r.m.init)}: ${fmtN(ends[k], 0)} FDD by ${fmtDay(r.pts[r.pts.length - 1][0])}` }, c);
    });
    const tk = el("g", { class: "tick" }, svg);
    for (const t of ticks) el("text", { x: X(t), y: Hh - 4, "text-anchor": t === 0 ? "start" : t === vmax ? "end" : "middle", text: fmtN(t, 0) }, tk);

    // what it means
    const ul = el("ul", {}, box);
    const row = (color, parts) => {
      const li = el("li", {}, ul);
      if (color) { const k = el("span", { class: "key-line" }, li); k.style.borderColor = color; }
      const sp2 = el("span", {}, li);
      for (const p of parts) { if (typeof p === "string") sp2.appendChild(document.createTextNode(p)); else el("b", { text: p.b }, sp2); }
    };
    row(null, [{ b: fmtN(base, 0) }, ` FDD since Oct 1; freezes over near `, { b: fmtN(st.T, 0) },
      ` (middle half of winters ${fmtN(st.q25, 0)}–${fmtN(st.q75, 0)})`]);
    if (!frozen) {
      for (const r of runs) {
        const [ld, lv] = r.pts[r.pts.length - 1];
        const hit = r.pts.find(([, v]) => v >= st.T);
        const name = `${r.m.label}${r.m.members ? " mean" : ""}: `;
        const parts = hit ? [name, "reaches it ", { b: fmtDay(hit[0]) }] : [name, { b: fmtN(lv, 0) }, ` by ${fmtDay(ld)}`];
        if (r.mem) {
          const n = r.mem[0][1].length, days = [];
          for (let j = 0; j < n; j++) { const h = r.mem.find(([, v]) => v[j] >= st.T); days.push(h ? h[0] : Infinity); }
          days.sort((a, b) => a - b);
          const k = days.filter(Number.isFinite).length;
          parts.push(` · members there by ${fmtDay(ld)}: `, { b: `${k} of ${n}` });
          if (k) parts.push(k > n / 2 ? ` (half by ${fmtDay(days[Math.floor(n / 2)])})` : ` (earliest ${fmtDay(days[0])})`);
        }
        row(r.m.color, parts);
      }
    }
    const sel = st.rows.filter((r) => inPeriod(r.y)).map((r) => r.off);
    const prev = lk.winters[String(y0 - 1)];
    const pf = prev?.spells.find((p) => p[0]);
    row(null, [`Median freeze-over `, { b: sel.length ? fmtDay(dnUTC(y0, 11, 1) + Math.round(quantile(sortedNum(sel), 0.5))) : "—" }, ` (${per})`,
      ...(pf ? [` · last winter `, { b: fmtDay(dn(pf[0])) }, prev.days ? `, ${prev.days} days of ice` : ""] : [])]);
  }
  legend(document.getElementById("lake-legend"), [
    { name: "Observed so far", color: "var(--obs)", type: "bar" },
    { name: "Freeze-over threshold", color: "var(--text-primary)" },
    { name: "Middle half of past winters", color: "var(--lake-iqr)", type: "band" },
    { name: "Dots: where each run ends", color: "var(--text-secondary)", type: "dot" },
    ...(anyMembers ? runs.filter((r) => r.mem).map((r) => ({ name: `${r.m.label} members p10–p90`, color: r.m.spread, type: "band" })) : []),
  ]);
  const [a, b] = lakes.map((x) => x.st);
  const pct = (v) => `${Math.round(v * 100)}%`;
  document.getElementById("lake-note").textContent =
    `Threshold: median FDD at MSN from Oct 1 through the day before each lake's first freeze-over, winters ${a.y0}–${String(a.y0 + 1).slice(2)} to ${a.y1}–${String(a.y1 + 1).slice(2)}. ` +
    `Dating each past freeze-over to the day the running FDD first reached it lands within a week in ${lakes.map(({ lk, st }) => `${pct(st.within)} of winters for ${lakeShort(lk)}`).join(" and ")}, ` +
    `missing by ${lakes.map(({ st }) => st.mae.toFixed(1)).join(" and ")} days on average, against ${lakes.map(({ st }) => st.maeClim.toFixed(1)).join(" and ")} from the median date alone. ` +
    `Freeze-over and thaw dates: Wisconsin State Climatology Office.`;
}

function drawHeader() {
  const view = (m) => (m.hidden ? " (hidden)" : m.last < m.fullLast ? " (first 16 days)" : "");
  const runs = D.models.map((m) => (m.error ? `${m.label} unavailable` : `${m.label} ${fmtInit(m.init)}${m.stale ? " (stale)" : ""}${view(m)}`)).join(", ");
  const gen = new Date(D.generated);
  document.getElementById("sub").textContent =
    `${D.station.name} · observed through ${fmtDay(D.lastObs)} · runs: ${runs} · built ${fmtInit(D.generated).replace(/^(\d+)Z/, `$1:${String(gen.getUTCMinutes()).padStart(2, "0")} UTC`)}`;
  const ul = document.getElementById("method");
  ul.textContent = "";
  const li = (txt) => el("li", { text: txt }, ul);
  li("Degree days come from the daily mean of max and min temperature (°F): HDD = 65 − mean, CDD = mean − 65, FDD = 32 − mean, each floored at zero. Precipitation (liquid equivalent) and snowfall are daily totals in inches; trace counts as zero. Seasons follow the Wisconsin State Climatology Office: HDD and snowfall Jul 1 – Jun 30, CDD and precipitation calendar year, FDD Oct 1 – Apr 30.");
  li("Observed: ACIS daily data for the Madison threaded record (MSNthr, the airport since 1939); days or values ACIS has not ingested yet come from the NWS daily climate report (CLIMSN, via the Iowa Environmental Mesonet).");
  li("Normals: NCEI 1991–2020 daily HDD/CDD (base 65), precipitation and snowfall normals. NCEI publishes no base-32 normal, so the FDD normal is the 1991–2020 mean of daily FDD at MSN, smoothed with a 31-day running mean.");
  if (C) li(`History: every day of the threaded record from ${fmtDay(C.s)}, ${dateOf(C.s).getUTCFullYear()} through ${fmtDay(C.t)}, ${dateOf(C.t).getUTCFullYear()} (downtown/UW sites until 1939, then the airport), same degree-day rules; ${C.filled.length} missing temperatures (all in gaps of 6 days or less) are filled by linear interpolation. ` +
    (C.snow_start ? `Precipitation (from ${dateOf(C.s).getUTCFullYear()}) and snowfall (from ${C.snow_start.slice(0, 4)}) are not interpolated: a missing snowfall counts as zero when it could not have snowed (May–Sep, no precipitation that day, or a low of 35 °F or more; ${C.snow_zeroed} days), and the ${C.precip_missing} precipitation and ${C.snow_missing} snowfall days still missing leave their seasons out of those statistics. ` : "") +
    `Percentile bands use complete seasons in the selected period; daily bands pool ±7 days around each date. Records and ranks use every complete season. Early-record site changes, urban growth and changes in snow-measuring practice are not adjusted for.`);
  for (const m of D.models) {
    if (m.error) { li(`${m.label}: unavailable in this build (${m.error}).`); continue; }
    li(`${m.long}: ${m.fields}; ${m.grid}; bilinear to the station (${D.station.lat.toFixed(3)}°N, ${Math.abs(D.station.lon).toFixed(3)}°W).${m.pfields ? ` Precipitation: ${m.pfields}.` : ""} Source: ${m.source}.`);
  }
  li("Model values are raw, with no bias correction or terrain/elevation adjustment. WN3's daily max/min come from its ensemble-mean temperature series, whose damped day-to-day range makes its degree days smoother than any single member's. GEFS and ECMWF 46d degree days, precipitation and snowfall are worked out for each member and then averaged, which avoids that, but any ensemble mean still spreads light precipitation over more days than a member would and, by weeks 3–5, drifts toward the model's own climatology; the members' p10–p90 shows how wide the range really is. ECMWF 46d comes from the S2S archive's 1.5° grid; at MSN that costs about +0.5 HDD a day against a 0.1° grid (nights about 0.8 °F colder), tested on the same IFS runs. Model snowfall at a fixed 10:1 ignores snow density; Madison's midwinter snow is often fluffier than that.");
}

function drawAll() {
  DEC = METRIC[state.metric].dec;
  drawHeader(); drawTiles(); drawLakes(); drawAccumulation(); drawDaily(); drawSummary(); drawDailyTable();
}

function wire() {
  for (const id of ["metric", "mode", "span", "period", "gefs", "ec46", "lakes-ctl"]) {
    const g = document.getElementById(id);
    const key = id === "lakes-ctl" ? "lakes" : id;
    g.addEventListener("click", (ev) => {
      const b = ev.target.closest("button");
      if (!b) return;
      state[key] = b.dataset.v;
      for (const x of g.querySelectorAll("button")) x.setAttribute("aria-checked", String(x === b));
      if (key === "gefs" || key === "ec46") {
        try { localStorage.setItem(key === "gefs" ? GEFS_KEY : EC46_KEY, state[key]); } catch (e) { /* storage blocked */ }
        applyView();
      }
      if (key === "lakes") { try { localStorage.setItem(LAKES_KEY, state.lakes); } catch (e) { /* storage blocked */ } }
      drawAll();
    });
  }
  let t = null;
  window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(() => { drawLakes(); drawAccumulation(); drawDaily(); }, 120); });
}

const getJSON = (u) => fetch(u, { cache: "no-store" }).then((r) => { if (!r.ok) throw new Error(`${u}: HTTP ${r.status}`); return r.json(); });
Promise.all([getJSON("data.json"), getJSON("climo.json").catch(() => null), getJSON("lakes.json").catch(() => null)])
  .then(([data, climo, lakes]) => {
    D = data;
    L = lakes;
    // a data.json from before precip/snow were added has no season for them: hide those buttons
    for (const b of document.querySelectorAll("#metric button")) b.hidden = !D.seasons[b.dataset.v];
    if (climo) { C = climo; C.s = dn(C.start); C.t = dn(C.through); }
    else document.getElementById("period").hidden = true;
    index(); wire(); drawAll();
  })
  .catch((err) => { document.getElementById("sub").textContent = "Could not load data.json: " + err; });
