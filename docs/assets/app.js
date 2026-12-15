/* Renders the dashboard from docs/data/*.json. It formats numbers; it never computes a score. */
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const fx = (x, n = 2) => (x == null ? "n/a" : x.toFixed(n).replace(/^-/, "−"));
const sg = (x, n = 2) => (x == null ? "n/a" : (x > 0 ? "+" : "") + fx(x, n));
const neg = (s) => esc(s).replace(/-(?=\d)/g, "−");
const ms = (d) => Date.parse(d + "T00:00:00Z");
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const date = (s) => { if (!/^\d{4}-\d\d-\d\d/.test(s || "")) return esc(s || "n/a"); const [y, m, d] = s.slice(0, 10).split("-"); return `${+d} ${MON[m - 1]} ${y}`; };
const dates = (s) => esc(s).replace(/\d{4}-\d\d-\d\d/g, date);
const ord = (x) => { if (x == null) return "n/a"; const n = Math.round(x), t = n % 100; return n + (t > 10 && t < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th"); };
const link = (u, t) => `<a href="${esc(u)}" rel="noopener">${esc(t)}</a>`;
const score = (x) => (x == null ? "n/a" : `<span class="score ${x > 5.5 ? "on" : x < 4.5 ? "off" : ""}">${x.toFixed(2)}</span>`);
const delta = (x, dir, n = 2) => (x == null ? "n/a" : `<span class="${dir || (x > 0.005 ? "up" : x < -0.005 ? "down" : "flat")}">${sg(x, n)}</span>`);
const ARROW = { up: "↑", down: "↓", flat: "→" };
const WORD = { up: "rising", down: "falling", flat: "little changed" };
const IDX = [["SPX", "S&P 500", "--s1"], ["NDX", "Nasdaq-100", "--s2"], ["RUT", "Russell 2000", "--s3"]];
const BANDCOL = ["--off", "--off-soft", "--mid", "--on-soft", "--on"];
const FILES = { L: "latest.json", H: "history.json", V: "valuation.json", R: "validation_report.json" };
const D = {};
let charts = [], years = 10;

/* ---------- page sections ---------- */
function gauge() {
  const h = D.L.headline, B = D.L.bands, cx = 150, cy = 140, r = 112, w = 22;
  const pt = (v, rad) => { const a = Math.PI * (1 - v / 100); return [cx + rad * Math.cos(a), cy - rad * Math.sin(a)]; };
  const now = B.findIndex((b) => b.label === h.label);
  const arc = B.map((b, i) => {
    const g = 0.35, a = pt(b.from + (i ? g : 0), r), z = pt(b.to - (i < 4 ? g : 0), r);
    return `<path d="M${a} A${r} ${r} 0 0 1 ${z}" fill="none" stroke="var(${BANDCOL[i]})" stroke-width="${i === now ? w + 6 : w}"/>`;
  }).join("");
  const ticks = [0, ...B.slice(1).map((b) => b.from), 100].map((v) => {
    const [x, y] = pt(v, r + 24); return `<text x="${x}" y="${v % 100 ? y + 3 : cy + 14}" text-anchor="middle">${v}</text>`;
  }).join("");
  const tip = pt(h.gauge, r - 16), a = Math.PI * (1 - h.gauge / 100), bx = 5 * Math.sin(a), by = 5 * Math.cos(a), base = pt(h.gauge, 62);
  $("gauge").innerHTML = `<h2>Macro risk gauge</h2><p class="sub">Macro backdrop for equities, from headwinds (0) to tailwinds (100). This is not a sentiment or fear-and-greed index, and a low reading is not a contrarian buy signal.</p>
    <svg viewBox="0 0 300 160" role="img" aria-label="Gauge at ${h.gauge} out of 100: ${esc(h.label)}">${arc}${ticks}
      <path d="M${tip} L${base[0] + bx} ${base[1] + by} L${base[0] - bx} ${base[1] - by} Z" fill="var(--ink)"/>
      <text class="num" x="${cx}" y="${cy - 14}" text-anchor="middle">${h.gauge.toFixed(1)}</text>
      <text class="lab" x="${cx}" y="${cy + 6}" text-anchor="middle">${esc(h.label)}</text></svg>
    <div class="bands">${B.map((b, i) => `<div class="${i === now ? "now" : ""}" style="border-color:var(${BANDCOL[i]})">${esc(b.label)}<br>${b.from}–${b.to}</div>`).join("")}</div>
    <table class="cmp"><thead><tr><th>Previous readings</th><th class="r">Gauge</th><th>Band</th><th class="r">Change since</th></tr></thead><tbody>
      ${h.comparisons.map((c) => `<tr><td>${esc(c.name)}<span class="small">${date(c.date)}</span></td><td class="r">${fx(c.gauge, 1)}</td><td>${esc(c.label || "n/a")}</td><td class="r">${c.gauge == null ? "n/a" : delta(h.gauge - c.gauge, null, 1)}</td></tr>`).join("")}
    </tbody></table>
    <p class="src" style="text-align:left">The gauge is the v3.4 core score (0 to 10) times ten, with band edges at the v3.4 stance edges. Low means an unfavourable macro backdrop, measured by inflation, real yields and credit spreads; it is not a survey of investor mood. Source: risk score v3.4, Friday ${date(h.date)}.</p>`;
}

function status() {
  const h = D.L.headline, v = D.L.validation, mx = Math.max(...D.L.drivers.map((d) => Math.abs(d.points)));
  const same = D.L.bands.find((b) => b.label === h.label).stance === h.stance;
  $("status").innerHTML = `<h2>Where it stands</h2>
    <div class="kv"><span>Core score</span><span>${h.score.toFixed(2)} / 10</span></div>
    <div class="kv"><span>Model stance${same ? "" : ` <span class="small">A stance changes only once the score clears a band edge by 0.3, so it can lag the gauge label.</span>`}</span><span>${esc(h.stance)}</span></div>
    ${h.action_stance === h.stance ? "" : `<div class="kv"><span>Stance after overrides</span><span>${esc(h.action_stance)}</span></div>`}
    <div class="kv"><span>Percentile since ${h.history_starts.slice(0, 4)} / last 10 years</span><span>${ord(h.percentile.pct_rank_full_history)} / ${ord(h.percentile.pct_rank_last_10y)}</span></div>
    <div class="kv"><span>13-week change</span><span>${delta(h.change_13week)}</span></div>
    <div class="kv"><span>Equity tilt</span><span>${v.tilt_enabled ? "On" : "Off (0 points)"}<span class="small" style="display:block;font-weight:400">composite failed validation</span></span></div>
    <h3 style="margin-top:16px">What moves the score away from neutral</h3>
    <p class="small">Points added to or taken from a neutral 5.00. They sum to ${sg(h.score - 5)}.</p>
    ${D.L.drivers.map((d) => `<div class="drv"><span>${esc(d.name)}</span><span class="track"><span class="bar ${d.points < 0 ? "neg" : "pos"}" style="width:${(48 * Math.abs(d.points)) / mx}%"></span></span><span class="n">${sg(d.points)}</span></div>`).join("")}
    <p class="src">Source: risk score v3.4, as of ${date(h.date)}. Inputs and dates are in the pillar table.</p>`;
  $("overrides").innerHTML = `<h2>Overrides</h2><p class="sub">Rules that cap the stance when both of their conditions hold. With the tilt off they change nothing but the label.</p><div class="grid2">${D.L.overrides.map((o) => `<div class="kv"><span><strong>${o.id}</strong> ${esc(o.label)}<span class="small" style="display:block">${o.conditions.map((c) => `${c.met ? "✓ met" : "✗ not met"}: ${neg(c.text)} (${neg(c.now)})`).join("<br>")}<br>If active, caps the stance at ${esc(o.cap)}. Last active ${date(o.last_active)}.</span></span>
      <span><span class="chip ${o.active_now ? "bad" : ""}">${o.active_now ? "Active" : "Not active"}</span><span class="small" style="display:block;font-weight:400">${o.in_use ? "in use" : "not used: failed in-sample test"}</span></span></div>`).join("")}</div>
    <p class="src">Source: risk score v3.4, as of ${date(h.date)}. Inputs: BAA10Y, DGS10 and CPILFESL via FRED; S&amp;P 500 from Yahoo Finance.</p>`;
}

const TRUST = { trusted: ["ok", "✓ Trusted", "Passed its pre-registered out-of-sample test"], untrusted: ["bad", "⚠ Untrusted", "In the score, but failed its out-of-sample test"],
  not_in_score: ["", "Not in score", "Dropped by the in-sample selection"] };
function chip(p) {
  const [c, t, why] = TRUST[p.trust];
  return `<span class="chip ${c}" title="${esc(why)}">${t}</span>${p.trust === "not_in_score" ? `<span class="small" style="font-weight:400">${p.oos_test_pass ? "passed" : "failed"} own test</span>` : ""}`;
}
function reading(m) {
  if (m.withheld) return `<span>${ARROW[m.value_direction] || ""} ${WORD[m.value_direction] || "n/a"}</span><span class="small">${esc(m.withheld)}</span>`;
  return `${neg(m.value_text ?? "n/a")}<span class="small">${ARROW[m.value_direction] || ""} ${neg(m.value_change_text ?? "")} on week</span>`;
}
function metricRows(ms_, p) {
  return ms_.map((m) => `<tr><td>${esc(m.name)}<span class="small">${esc(m.id)}${m.stale ? " · STALE" : ""}</span></td>
    <td class="r" data-l="Reading">${reading(m)}</td><td class="r" data-l="10y percentile">${ord(m.pct_10y)}</td><td class="r" data-l="Score">${score(m.score)}</td>
    <td class="r" data-l="1w change">${delta(m.score_change_1w, m.score_direction)}</td><td>${p ? "" : chip(D.L.pillars.find((q) => q.metrics.includes(m)))}</td>
    <td class="wide">${link(m.source_url, m.source)}<span class="small">for ${dates(m.observed)}, public ${date(m.published)}</span></td></tr>`).join("");
}
const HEAD = `<thead><tr><th>Metric</th><th class="r">Reading</th><th class="r">10y percentile<br>of the reading</th><th class="r">Score<br>0–10</th><th class="r">Score change,<br>1 week</th><th>Validation</th><th>Source and date</th></tr></thead>`;
function pillarTable() {
  $("pillar-table").innerHTML = `<table class="stack">${HEAD}<tbody>${D.L.pillars.map((p) => `<tr class="pillar"><td>${esc(p.name)}</td><td></td><td class="r" data-l="10y percentile">${ord(p.pct_10y)}</td>
      <td class="r" data-l="Score">${score(p.score)}</td><td class="r" data-l="1w change">${delta(p.score_change_1w, p.score_direction)}</td><td>${chip(p)}</td><td class="wide"><span class="small" style="font-weight:400">v3.4 pillar score, ${date(p.as_of)}</span></td></tr>${metricRows(p.metrics, p)}`).join("")}</tbody></table>
    <p class="src">▲ score moved towards risk-on, ▼ towards risk-off. Metric scores use each reading’s own 10-year percentile, except Technicals, which use fixed anchors and average three indices. For inflation, spreads and yields a high percentile means a low score.</p>`;
}

function spark(a) {
  const v = a.filter((x) => x != null), lo = Math.min(...v), k = Math.max(...v) - lo || 1;
  const p = v.map((x, i) => `${((i / (v.length - 1)) * 86 + 2).toFixed(1)},${(22 - ((x - lo) / k) * 18).toFixed(1)}`);
  const [x, y] = p[p.length - 1].split(",");
  return `<svg width="92" height="26" aria-hidden="true"><polyline points="${p.join(" ")}" fill="none" stroke="var(--ink2)" stroke-width="1.5"/><circle cx="${x}" cy="${y}" r="3" fill="var(--s1)"/></svg>`;
}
function sentiment() {
  const all = D.L.pillars.flatMap((p) => p.metrics), own = ["G1", "G2", "T6"].map((i) => all.find((m) => m.id === i)).filter(Boolean);
  $("sent-tables").innerHTML = `<table class="stack">${HEAD}<tbody>${metricRows(own)}</tbody></table>
    <h3 style="margin-top:18px">Extra context, not scored by v3.4</h3>
    <table class="stack"><thead><tr><th>Series</th><th class="r">Reading</th><th class="r">10y percentile</th><th>Last 52 reports</th><th>Source and date</th></tr></thead><tbody>
    ${D.L.context.map((c) => c.available ? `<tr><td>${esc(c.name)}<span class="small">${esc(c.note)}</span></td><td class="r" data-l="Reading">${neg(c.value_text)}<span class="small">${ARROW[c.direction]} ${neg(c.change_text)} on prior report</span></td>
      <td class="r" data-l="10y percentile">${ord(c.pct_10y)}${c.window_start > "2017-06" ? `<span class="small">since ${c.window_start.slice(0, 4)}</span>` : ""}</td><td>${spark(c.spark)}</td><td class="wide">${link(c.source_url, c.source)}<span class="small">for ${date(c.observed)}</span></td></tr>`
    : `<tr><td>${esc(c.name)}</td><td class="r" data-l="Reading">not available</td><td></td><td></td><td class="wide">${link(c.source_url, c.source)}</td></tr>`).join("")}</tbody></table>`;
  $("src-sent").innerHTML = `Charts: CFTC Commitments of Traders and Cboe VIX / VIX3M via FRED, weekly, last 5 years to ${date(D.L.as_of)}. AAII, put/call, fund-manager and breadth data are not shown: they are licensed or have no reliable free feed.`;
}

function technicals() {
  const T = D.L.technicals, cols = [["T1", "vs 50-day avg"], ["T2", "vs 200-day avg"], ["T3", "50/200-day cross"], ["T4", "12-1m momentum"], ["T5", "From 52-week high"]];
  const x = T.vix_vix3m;
  $("tech-table").innerHTML = `<div class="scroll"><table><thead><tr><th>Index</th><th class="r">Close</th><th class="r">1 week</th>${cols.map((c) => `<th class="r">${c[0]} ${c[1]}</th>`).join("")}</tr></thead><tbody>
    ${T.indices.map((r) => `<tr><td>${esc(r.name)}<span class="small">${r.above_200dma ? "above" : "below"} 200-day</span></td><td class="r">${r.close.toLocaleString("en-US", { maximumFractionDigits: 0 })}</td><td class="r">${delta(r.change_1w_pct, null, 1)}%</td>
      ${cols.map(([id]) => `<td class="r">${neg(id === "T3" ? r.cells[id].text.split(" ")[0] : r.cells[id].text)}<br>${score(r.cells[id].score)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
    <p style="margin-top:10px">T6 VIX / VIX3M: <strong>${esc(D.L.pillars.flatMap((p) => p.metrics).find((m) => m.id === "T6")?.value_text ?? "n/a")}</strong> ${score(x.score)} &nbsp; Technicals pillar: ${score(T.pillar)}</p>`;
  const f = D.L.manifest.index_first_dates;
  $("src-tech").innerHTML = `Source: ${link(T.source_url, T.source)}, closes to ${date(T.price_date)}; VIX / VIX3M from Cboe via FRED, public ${date(D.L.as_of)}. Price indices, no dividends. Nasdaq-100 history starts ${date(f.NDX)}, Russell 2000 ${date(f.RUT)}.`;
}

function valuation() {
  const v = D.L.valuation, l = v.latest, t = (k, y) => `<div class="kv"><span>${k}: earnings yield against the next ${y}-year real return <span class="small" style="display:block">rank correlation to 2014, threshold +${v[k].threshold.toFixed(2)}, ${v[k].months.toLocaleString("en-US")} overlapping months</span></span><span>${sg(v[k].IC_ey_vs_fwd_real)} ${v[k].PASS ? "✓ pass" : "✗ fail"}</span></div>`;
  if (!l) { $("val-body").innerHTML = `<p class="na">Not available.</p>`; return; }
  const q = ["lowest", "second-lowest", "middle", "second-highest", "highest"][l.ey_quintile_1_low_to_5_high - 1];
  $("val-body").innerHTML = `<div class="grid2"><div class="sect">
      <div class="kv"><span>Shiller CAPE</span><span>${fx(l.cape, 1)}<span class="small" style="display:block;font-weight:400">${ord(l.cape_pct_rank_full_history)} percentile since 1881</span></span></div>
      <div class="kv"><span>CAPE earnings yield</span><span>${fx(l.ey_pct, 1)}%</span></div>
      <div class="kv"><span>Excess CAPE yield (over the real 10y yield)</span><span>${fx(l.ecy_pct, 1)}%</span></div></div>
    <div class="sect"><div class="kv"><span>Average real return after this earnings-yield quintile (${q}), per year</span><span>${fx(l.hist_mean_fwd10y_real_in_this_quintile, 1)}%&nbsp;over&nbsp;10y<br>${fx(l.hist_mean_fwd5y_real_in_this_quintile, 1)}%&nbsp;over&nbsp;5y</span></div>
      ${t("V1", 10)}${t("V2", 5)}</div></div>
    <p style="margin-top:10px">Long-horizon context is rated <strong>${v.credible ? "credible" : "not credible"}</strong> under the pre-registered rule: V1 and V2 ${v.credible ? "both pass" : "do not both pass"}.</p>`;
  const n = v.near_today;
  if (n && n.months) $("val-body").insertAdjacentHTML("beforeend", `<p>The quintile average hides a wide range. In the ${n.months} past months with an earnings yield within ${n.band_pp} points of today\u2019s (${esc(n.first)} to ${esc(n.last)}), the next 10 years returned ${fx(n.mean, 1)}% a year on average, from ${fx(n.min, 1)}% to ${fx(n.max, 1)}%. Those months cluster in very few episodes, so treat this as context. This comparison is not part of v3.4.</p>`);
  $("src-val").innerHTML = `Source: ${link(v.source_url, v.source)}. Reading for ${date(l.month).slice(2)}, treated as public from ${date(l.public_date)}. Scatter shows completed 10-year windows only.`;
}

function forward() {
  const F = D.L.forward_returns, opt = { index: "SPX", period: "OOS", horizon: "12m", buckets: F[0].buckets };
  const names = { SPX: "S&P 500", NDX: "Nasdaq-100", RUT: "Russell 2000", OOS: "Out of sample (2015 on)", IS: "In sample (1995–2014)", Pre: "Before 1995", "1m": "1 month", "3m": "3 months", "6m": "6 months", "12m": "12 months" };
  $("fwd-filters").innerHTML = Object.keys(opt).map((k) => `<select data-k="${k}" aria-label="${k}">${[...new Set(F.map((r) => r[k]))].map((v) => `<option value="${esc(v)}" ${v === opt[k] ? "selected" : ""}>${esc(names[v] || v)}</option>`).join("")}</select>`).join("");
  const draw = () => {
    const rows = F.filter((r) => Object.keys(opt).every((k) => r[k] === opt[k])), c = (x) => `<td class="r">${x == null ? "n/a" : fx(x, 1) + "%"}</td>`;
    $("fwd-table").innerHTML = `<div class="scroll"><table><thead><tr><th>Stance at the start</th><th class="r">Weeks</th><th class="r">Mean return</th><th class="r">Median return</th><th class="r">Hit rate</th><th class="r">Mean max drawdown</th><th class="r">Worst max drawdown</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td>${esc(r.bucket)}</td><td class="r">${r.weeks}</td>${c(r.mean_ret_pct)}${c(r.median_ret_pct)}${c(r.hit_rate_pct)}${c(r.mean_fwd_maxdd_pct)}${c(r.worst_fwd_maxdd_pct)}</tr>`).join("")}</tbody></table></div>`;
  };
  $("fwd-filters").addEventListener("change", (e) => { opt[e.target.dataset.k] = e.target.value; draw(); });
  draw();
  $("src-fwd").innerHTML = `Source: risk score v3.4 backtest on Yahoo Finance closes (price only), run as of ${date(D.L.as_of)}.`;
}

function todayVsHistory() {
  const c = (x) => `<td class="r">${x == null ? "withheld" : neg(x)}</td>`, p = (x) => `<td class="r"><span class="${x < 10 || x > 90 ? "hl" : ""}">${fx(x, 1)}</span></td>`;
  $("cvh-table").innerHTML = `<p class="small">Percentile rank: 0 lowest, 100 highest. Ranks below 10 or above 90 are underlined. Raw values of licensed series are withheld.</p><div class="scroll"><table><thead><tr><th>Series</th><th class="r">Today</th><th class="r">Full rank</th><th class="r">10y rank</th><th class="r">5y rank</th><th class="r">Min</th><th class="r">Median</th><th class="r">Max</th><th>Last this extreme</th></tr></thead><tbody>
    ${D.L.today_vs_history.map((r) => `<tr><td>${esc(r.item)}</td>${c(r.today)}${p(r.pct_rank_full_history)}${p(r.pct_rank_last_10y)}${p(r.pct_rank_last_5y)}${c(r.history_min)}${c(r.history_median)}${c(r.history_max)}<td>${date(r.last_time_this_extreme)}</td></tr>`).join("")}</tbody></table></div>
    <p class="src">Source: risk score v3.4, as of ${date(D.L.as_of)}. Sources by metric are in the pillar table.</p>`;
}

function method() {
  const R = D.R, C = R.composite, yes = (b) => (b ? "✓ pass" : "✗ fail");
  const s = (k, f) => `${k}: S&amp;P 500 ${f(C.rules.SPX)}, Nasdaq-100 ${f(C.rules.NDX)}`;
  const T = { C1: ["In-sample IC, S&P 500 at least +0.05", sg(C.IS_IC_SPX)], C2: ["Out-of-sample IC, mean of S&P 500 and Nasdaq-100 at least +0.05", `${sg(C.OOS_IC_mean)} (${sg(C.OOS_IC_SPX)}, ${sg(C.OOS_IC_NDX)})`],
    C3: ["12-month hit rate, risk-on minus risk-off, at least +5 points", sg(C.OOS_riskon_hit - C.OOS_riskoff_hit, 1) + " points"], C4: ["Mean max drawdown, risk-off minus risk-on, at most −2 points", sg(C.OOS_riskoff_dd - C.OOS_riskon_dd, 1) + " points"],
    C5: ["Sharpe no worse than the same average exposure", s("gap", (r) => sg(r.sharpe_minus_same))], C6: ["Shallower drawdown than buy-and-hold at a similar Sharpe", s("drawdown gain, points", (r) => sg(r.maxdd_better_than_bh_pp, 1))],
    C7: ["Sharpe close to the 200-day rule or better", s("gap", (r) => sg(r.sharpe_minus_200dma))], C8: ["Max drawdown at least 1 point shallower than the same exposure", s("gain, points", (r) => sg(r.maxdd_better_than_same_pp, 1))],
    C9: ["No more time deep under water than the same exposure", s("gap, points", (r) => sg(r.deep_underwater_minus_same_pp, 1))], C10: ["Worst-decile capture at least 0.05 lower", s("gap", (r) => sg(r.worst_decile_capture_minus_same))] };
  const must = ["C1", "C2", "C3", "C5"], m = D.L.manifest;
  $("method-body").innerHTML = `<p>The score is the average of the pillars that added predictive value before 2015. Each pillar averages metrics scored 0 to 10, using only data that was public on each Friday. The design and pass marks were written down before the first real-data run, then tested once on 2015 onward.</p>
    <p><strong>Result: the composite failed.</strong> It needed C1, C2, C3 and C5, plus four of the other six. It missed C2 and C3, so the pre-registered rule sets the equity tilt to zero. Of the two pillars in the score, Inflation passed its own test and Credit &amp; rates did not.</p>
    <p><a href="preregistration.html">Pre-registration</a> &middot; <a href="validation_report.html">Full validation report</a> &middot; <a href="data/validation_decision.json">Frozen decision (JSON)</a> &middot; <a href="data/latest.json">Latest reading (JSON)</a> &middot; <a href="data/history.json">Score history (JSON)</a></p>
    <details open><summary>Composite tests</summary><div class="scroll"><table><thead><tr><th>Test</th><th>Requirement</th><th>Result</th><th>Outcome</th></tr></thead><tbody>
      ${Object.entries(T).map(([k, [a, b]]) => `<tr><td>${k}<span class="small">${must.includes(k) ? "required" : "vote"}</span></td><td>${esc(a)}</td><td>${b}</td><td style="white-space:nowrap">${yes(C.tests[k])}</td></tr>`).join("")}</tbody></table></div></details>
    <details><summary>Pillar tests</summary><div class="scroll"><table><thead><tr><th>Pillar</th><th>In score</th><th class="r">In-sample IC</th><th class="r">OOS IC, S&amp;P 500</th><th class="r">OOS IC, Nasdaq-100</th><th class="r">Marginal OOS IC</th><th>Outcome</th></tr></thead><tbody>
      ${Object.entries(R.pillars).map(([k, p]) => `<tr><td>${esc(k)}</td><td>${p.in_selected_set ? "yes" : "no"}</td><td class="r">${sg(p.IS_IC_SPX)}</td><td class="r">${sg(p.OOS_IC_SPX)}</td><td class="r">${sg(p.OOS_IC_NDX)}</td><td class="r">${sg(p.OOS_marginal_IC)}</td><td>${yes(p.PASS)}</td></tr>`).join("")}</tbody></table></div></details>
    <details><summary>Known limits</summary><ul><li>Index returns exclude dividends, and drawdowns use Friday closes.</li><li>The out-of-sample period holds about 11 independent years, so every result is weak evidence.</li>
      <li>Scores for a past Friday can shift slightly if a source posts a late value or revises market data.</li><li>The manual Live tier (ISM, NFIB, AAII, high-yield spread, breadth, put/call) is not published here. Core against Live is not available.</li></ul></details>
    <details><summary>Static charts</summary><p><a href="img/chart_score_vs_spx_ndx.png">Score and indices since 1990</a> &middot; <a href="img/chart_score_changes.png">Score changes</a> &middot; <a href="img/chart_technicals.png">Technicals</a></p></details>
    <p class="src">IC is the Spearman rank correlation between the score and the next 52-week index return. Source: frozen v3.4 validation run, ${date(R.run_utc)}. Gate hash <code>${esc(R.gate_sha256)}</code>.</p>`;
  $("foot").innerHTML = `Risk score ${esc(m.version)} &middot; page data built ${date(D.L.generated_utc)} ${esc(D.L.generated_utc.slice(11, 16))} UTC &middot; code <code>${esc(m.code_sha256.slice(0, 12))}</code> &middot; gate <code>${esc(m.gate_sha256.slice(0, 12))}</code> &middot; ${m.score_weeks.toLocaleString("en-US")} weekly scores since ${date(m.first_score)}.<br>This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis. For information only; not investment advice.`;
}

/* ---------- charts ---------- */
const legend = (id, items) => { $(id).innerHTML = items.map(([t, c, box]) => `<span><i class="${box ? "box" : ""}" style="background:var(${c})"></i>${esc(t)}</span>`).join(""); };
const pts = (d, v, from = -Infinity) => { const o = []; d.forEach((x, i) => { const t = typeof x === "number" ? x : ms(x); if (t >= from) o.push({ x: t, y: v[i], i }); }); return o; };
const tint = (b) => (b == null || b === 2 ? null : css(b < 2 ? "--off" : "--on") + (b === 0 || b === 4 ? "30" : "18"));

// Background shading, reference lines with labels, and the hover crosshair.
const decor = {
  id: "decor",
  beforeDatasetsDraw(c, _a, o) {
    const { ctx, chartArea: a, scales: { x, y } } = c;
    ctx.save(); ctx.beginPath(); ctx.rect(a.left, a.top, a.width, a.height); ctx.clip();
    for (const r of o.shade || []) { ctx.fillStyle = r.c; const p = x.getPixelForValue(r.a); ctx.fillRect(p, a.top, x.getPixelForValue(r.b) - p, a.height); }
    ctx.strokeStyle = css("--ink2"); ctx.fillStyle = css("--ink2"); ctx.font = "11px system-ui, sans-serif"; ctx.lineWidth = 1;
    for (const l of o.h || []) { const p = y.getPixelForValue(l.v); ctx.setLineDash(l.solid ? [] : [6, 4]); ctx.beginPath(); ctx.moveTo(a.left, p); ctx.lineTo(a.right, p); ctx.stroke(); }
    for (const l of o.v || []) { const p = x.getPixelForValue(l.v); if (p < a.left || p > a.right) continue; ctx.setLineDash([6, 4]); ctx.beginPath(); ctx.moveTo(p, a.top); ctx.lineTo(p, a.bottom); ctx.stroke(); ctx.fillText(l.t, p + 4, a.top + 12); }
    ctx.restore();
  },
  afterDatasetsDraw(c, _a, o) {
    for (const l of o.h || []) if (l.t) {          // labels sit above the data, with a halo so bars cannot hide them
      const { ctx, chartArea: a, scales: { y } } = c, p = y.getPixelForValue(l.v) - 4; ctx.save(); ctx.font = "11px system-ui, sans-serif";
      ctx.lineWidth = 4; ctx.lineJoin = "round"; ctx.strokeStyle = css("--surface"); ctx.strokeText(l.t, a.left + 4, p); ctx.fillStyle = css("--ink2"); ctx.fillText(l.t, a.left + 4, p); ctx.restore();
    }
    const e = c.getActiveElements()[0]; if (!e || c.config.type === "scatter") return;
    const { ctx, chartArea: a } = c; ctx.save(); ctx.strokeStyle = css("--axis"); ctx.beginPath(); ctx.moveTo(e.element.x, a.top); ctx.lineTo(e.element.x, a.bottom); ctx.stroke(); ctx.restore();
  },
};
const stamp = (t) => date(new Date(t).toISOString());
function timeTicks(scale) {          // whole years, or Januaries and Julys on short ranges
  const a = new Date(scale.min).getUTCFullYear(), b = new Date(scale.max).getUTCFullYear(), span = b - a, o = [], room = Math.max(3, Math.floor(scale.width / 64));
  if (span <= 3 && room >= 2 * span) { for (let y = a; y <= b; y++) for (const m of [0, 6]) o.push({ value: Date.UTC(y, m, 1) }); }
  else { const st = [1, 2, 5, 10, 20, 50].find((s) => span / s <= room) || 50; for (let y = Math.ceil(a / st) * st; y <= b; y += st) o.push({ value: Date.UTC(y, 0, 1) }); }
  scale.ticks = o.filter((t) => t.value >= scale.min && t.value <= scale.max);
}
function make(id, type, datasets, { x = {}, y = {}, deco = {}, tip = {}, opt = {} } = {}) {
  const ax = { grid: { color: css("--grid"), drawTicks: false }, border: { color: css("--axis") }, ticks: { color: css("--ink2"), font: { size: 11 }, padding: 6, maxRotation: 0 } };
  const time = type !== "scatter", d0 = datasets[0].data;
  if (time) x = { min: d0[0].x, max: d0[d0.length - 1].x, ...x };
  const c = new Chart($(id), {
    type, data: { datasets }, plugins: [decor],
    options: {
      responsive: true, maintainAspectRatio: false, animation: false, normalized: time, parsing: false, interaction: { mode: time ? "index" : "nearest", intersect: false },
      elements: { point: { radius: 0, hoverRadius: 4, hitRadius: 8 }, line: { borderWidth: 2, borderJoinStyle: "round" } },
      scales: {
        x: { type: "linear", ...ax, ...(time ? { afterBuildTicks: timeTicks, grid: { display: false } } : {}), ticks: { ...ax.ticks, ...(time ? { callback: (v) => { const d = new Date(v); return d.getUTCMonth() ? MON[d.getUTCMonth()] : d.getUTCFullYear(); } } : {}) }, ...x },
        y: { ...ax, ...y, ticks: { ...ax.ticks, maxTicksLimit: 7, ...(y.ticks || {}) }, afterFit: (s) => { if (time) s.width = 48; } },
      },
      plugins: { legend: { display: false }, decor: deco, tooltip: { backgroundColor: css("--surface"), titleColor: css("--ink"), bodyColor: css("--ink"), footerColor: css("--ink2"), borderColor: css("--axis"), borderWidth: 1, usePointStyle: true,
        callbacks: { title: (i) => (i.length && time ? stamp(i[0].parsed.x) : ""), ...tip } } }, ...opt,
    },
  });
  charts.push(c); return c;
}
const line = (label, data, col, extra = {}) => ({ label, data, borderColor: css(col), backgroundColor: css(col), spanGaps: false, ...extra });
const val = (n, u = "") => ({ label: (i) => ` ${i.dataset.label}: ${fx(i.parsed.y, n)}${u}` });

function mainCharts() {
  const H = D.H, t = H.dates.map(ms), end = t[t.length - 1], from = years ? end - years * 365.25 * 864e5 : t[0], k = t.findIndex((x) => x >= from);
  const shade = []; for (let i = k; i < t.length; i++) { const c = tint(H.action_band[i]), p = shade[shade.length - 1], b = t[i + 1] ?? t[i]; if (!c) continue; if (p && p.c === c && p.b === t[i]) p.b = b; else shade.push({ a: t[i], b, c }); }
  const v = [{ v: Date.UTC(2015, 0, 1), t: "out-of-sample →" }], x = { min: t[k], max: end }, stance = (i) => D.L.bands[H.action_band[i]].stance;
  const px = make("c-px", "line", IDX.map(([id, n, c]) => { const b = H[id].slice(k).find((z) => z != null); return line(n, t.map((d, i) => ({ x: d, y: H[id][i] == null ? null : (100 * H[id][i]) / b, i })).slice(k), c); }), {
    x, y: { type: "logarithmic", afterBuildTicks: (s) => { const o = []; for (let p = 10; p < 1e6; p *= 10) for (const m of s.max / s.min > 3 ? [1, 2, 5] : [1, 1.2, 1.4, 1.6, 1.8, 2, 2.5, 3, 4, 5, 6, 7, 8, 9]) if (p * m >= s.min && p * m <= s.max) o.push({ value: p * m }); s.ticks = o; }, ticks: { autoSkip: false, callback: (z) => z.toLocaleString("en-US") } }, deco: { shade, v },
    tip: { label: (i) => ` ${i.dataset.label}: ${fx(i.parsed.y, 0)}  (close ${H[IDX[i.datasetIndex][0]][i.raw.i].toLocaleString("en-US", { maximumFractionDigits: 0 })})`, footer: (i) => (i.length ? `Score ${fx(H.score[i[0].raw.i])}, ${stance(i[0].raw.i)}` : "") } });
  const sc = make("c-score", "line", [line("Core score", t.map((d, i) => ({ x: d, y: H.score[i], i })).slice(k), "--ink", { borderWidth: 1.75 })], {
    x, y: { min: 0, max: 10, ticks: { stepSize: 2 } }, deco: { shade, v, h: D.L.bands.slice(1).map((b) => ({ v: b.from / 10 })) }, tip: { ...val(2), footer: (i) => (i.length ? stance(i[0].raw.i) : "") } });
  const sync = (a, b) => { a.options.onHover = (_e, els) => { const o = els.length ? b.data.datasets.map((d, j) => ({ datasetIndex: j, index: els[0].index })).filter((z) => b.data.datasets[z.datasetIndex].data[z.index]) : []; b.setActiveElements(o); b.update("none"); }; };
  sync(px, sc); sync(sc, px);
  return [px, sc];
}

function drawCharts() {
  charts.forEach((c) => c.destroy()); charts = [];
  const H = D.H, R = H.recent, end = ms(H.as_of), zero = [{ v: 0, solid: true }], edges = D.L.bands.slice(1).map((b) => ({ v: b.from / 10 }));
  mainCharts();
  make("c-cot", "line", [line("Net position", pts(R.dates, R.cftc_spx), "--s1")], { deco: { h: zero }, tip: val(1, "%") });
  make("c-vix", "line", [line("VIX / VIX3M", pts(R.dates, R.vix_vix3m), "--s1")], { deco: { h: [{ v: 1 }] }, tip: val(3) });
  for (const c of ["T2", "T4"]) make("c-" + c.toLowerCase(), "line", IDX.map(([i, n, col]) => line(n, pts(R.dates, R[`${i}_${c}`]), col, { borderWidth: 1.5 })), { deco: { h: zero }, tip: val(1, "%") });
  make("c-tp", "line", [line("Pillar score", pts(R.dates, R.technicals_pillar), "--ink")], { y: { min: 0, max: 10 }, deco: { h: edges }, tip: val(2) });
  const V = D.V, vm = V.months.map((m) => ms(m + "-01"));
  make("c-cape", "line", [line("CAPE", pts(vm, V.cape), "--s1", { borderWidth: 1.5 })], { x: { min: vm[0], max: vm[vm.length - 1] }, y: { min: 0 }, tip: val(1) });
  const sp = V.months.map((m, i) => ({ x: V.ey_pct[i], y: V.fwd_10y_real_ann_pct[i], i })).filter((p) => p.y != null).sort((a, b) => a.x - b.x);
  make("c-ey", "scatter", [{ label: "Month", data: sp, backgroundColor: css("--s1") + "55", pointRadius: 2.5, pointHoverRadius: 5 }], { x: { min: 0, title: { display: true, text: "CAPE earnings yield, %", color: css("--ink2") } }, y: { title: { display: true, text: "Next 10y real return, % a year", color: css("--ink2") } },
    deco: { h: zero, v: [{ v: V.ey_pct[V.ey_pct.length - 1], t: "now" }] }, tip: { label: (i) => ` ${V.months[i.raw.i]}: yield ${fx(i.parsed.x, 1)}%, return ${fx(i.parsed.y, 1)}% a year` } });
  const five = end - 5 * 365.25 * 864e5, cd = pts(H.dates, H.change_13week, five), sd = H.change_13week_sd;
  make("c-chg", "bar", [{ label: "13-week change", data: cd, backgroundColor: cd.map((p) => css(p.y < 0 ? "--off" : "--on")), barThickness: "flex", categoryPercentage: 1, barPercentage: 0.8 }],
    { x: { min: five, max: end + 7 * 864e5, offset: false }, deco: { h: [-2, -1, 1, 2].map((n) => ({ v: n * sd, t: `${n > 0 ? "+" : "−"}${Math.abs(n)} SD` })) }, y: { suggestedMin: -2.3 * sd, suggestedMax: 2.3 * sd }, tip: val(2) });
  const three = end - 3 * 365.25 * 864e5, ps = D.L.validation.selected_pillars;
  make("c-pil", "line", ps.map((p, i) => line(p, pts(H.dates, H.pillars[p], three), ["--s1", "--s2"][i])), { y: { min: 0, max: 10 }, deco: { h: edges }, tip: val(2) });
}

function chartChrome() {
  legend("lg-px", [...IDX.map(([, n, c]) => [n, c]), ["Core score", "--ink"]]);
  legend("lg-tech", IDX.map(([, n, c]) => [n, c]));
  legend("lg-pil", D.L.validation.selected_pillars.map((p, i) => [p, ["--s1", "--s2"][i]]));
  $("src-history").innerHTML = `Source: risk score v3.4 (weekly, Fridays) and Yahoo Finance ^GSPC, ^NDX, ^RUT closes, price only, to ${date(D.H.as_of)}. Dashed horizontal lines are the stance edges at 3.5, 4.5, 5.5 and 6.5.`;
  $("src-chg").innerHTML = `Source: risk score v3.4, weekly to ${date(D.H.as_of)}. SD lines use the full history since 1991.`;
  const box = $("ranges");
  box.innerHTML = [[2, "2 years"], [5, "5 years"], [10, "10 years"], [0, "All"]].map(([y, t]) => `<button type="button" data-y="${y}" aria-pressed="${y === years}">${t}</button>`).join("");
  box.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    years = +b.dataset.y; box.querySelectorAll("button").forEach((q) => q.setAttribute("aria-pressed", String(q === b)));
    if (!window.Chart) return;
    charts.slice(0, 2).forEach((c) => c.destroy()); const rest = charts.slice(2); charts = []; charts = [...mainCharts(), ...rest];
  });
}

/* ---------- start ---------- */
function notices() {
  const n = [...D.L.notices], age = Math.floor((Date.now() - ms(D.L.as_of)) / 864e5);
  if (age > 8) n.push(`This reading is ${age} days old. The weekly update may have failed.`);
  if (D.L.mode !== "full") n.push("SYNTHETIC DATA. NOT FOR DECISIONS.");
  $("notices").innerHTML = n.map((t) => `<div class="banner crit" role="alert">${dates(t)}</div>`).join("");
  $("asof").innerHTML = `As of Friday ${date(D.L.as_of)} &middot; updated weekly after the US close &middot; risk score ${esc(D.L.version)}`;
}
function theme() {
  const dark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
  const b = $("theme"), lab = () => { b.textContent = dark() ? "Light theme" : "Dark theme"; };
  const redraw = () => { lab(); if (window.Chart && D.L) drawCharts(); };
  b.addEventListener("click", () => { const t = dark() ? "light" : "dark"; document.documentElement.dataset.theme = t; try { localStorage.setItem("theme", t); } catch (e) { /* not saved */ } redraw(); });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", redraw); lab();
}
async function start() {
  theme();
  try {
    await Promise.all(Object.entries(FILES).map(async ([k, f]) => { const r = await fetch("data/" + f, { cache: "no-cache" }); if (!r.ok) throw new Error(`${f}: HTTP ${r.status}`); D[k] = await r.json(); }));
  } catch (e) {
    $("asof").textContent = "Data not available."; $("notices").innerHTML = `<div class="banner crit" role="alert">The data files could not be loaded (${esc(e.message)}).</div>`; return;
  }
  for (const f of [notices, gauge, status, pillarTable, sentiment, technicals, valuation, forward, todayVsHistory, method, chartChrome]) {
    try { f(); } catch (e) { console.error(f.name, e); }        // one broken panel must not blank the page
  }
  if (window.Chart) drawCharts();
  else document.querySelectorAll(".chart").forEach((c) => { c.style.height = "auto"; c.innerHTML = `<p class="na">Chart not available: the chart library did not load. Static versions are under Methodology.</p>`; });
}
start();
