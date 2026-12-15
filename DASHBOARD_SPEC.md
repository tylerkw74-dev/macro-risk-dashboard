# Dashboard spec - risk score v3.4

A read-only page that shows the latest run. It reads files from `out/` and `logs/` only. It never computes a score
and never writes data.

## Build

- One static page: `dashboard/index.html`, with plain JavaScript. Use Plotly or Chart.js from cdn.jsdelivr.net. No server code.
- Serve with `python3 -m http.server 8000` from the repo root. Open `http://localhost:8000/dashboard/`.
- Input files:
  - `out/current_reading.json`
  - `out/core_scores_weekly.csv`
  - `out/live_scores_weekly.csv`
  - `out/technicals_weekly.csv`
  - `out/valuation_context_monthly.csv`
  - `out/forward_returns_by_bucket.csv`
  - `out/current_vs_history.csv`
  - `out/validation_report.json`
  - `out/manifest.json`
  - `logs/live_log.csv`
- If a file is missing, show "not available" in that panel. Never show a blank chart.

## Layout (top to bottom)

1. **Header strip**
   - Date of the reading, core score and stance, action stance, equity weight.
   - Validation badge: VALID / UNVALIDATED / INVALID, plus tilt ON/OFF.
   - An "Override active" badge naming O1 or O2 when one is active and in use.
   - A red banner if any metric is stale, if the score is older than 8 days, or if `mode` is not `full`.
2. **Score vs markets** (main chart)
   - Top panel: `SPX_close`, `NDX_close` and `RUT_close`, rebased to 100, log scale. Each line starts when its data starts.
   - Bottom panel: `composite` (0-10) with dotted lines at 3.5, 4.5, 5.5 and 6.5, plus `live_capped` when present.
   - Background shading by `action_band`: red for 0-1, none for 2, blue for 3-4. Strong bands darker.
   - Shared x-axis, range buttons (2y / 5y / 10y / all), hover shows date, score, stance and the three closes.
   - Dashed marker at 2015-01-01 labelled "out-of-sample".
3. **Technicals panel (new)**
   - A 3 × 6 table (S&P 500, Nasdaq-100, Russell 2000 × T1-T5 plus the VIX/VIX3M ratio) from
     `current_reading.json → technicals`. Show value and score in each cell; color the score cell blue above 5.5
     and red below 4.5, with the number always shown.
   - Small multiples from `technicals_weekly.csv`, last 5 years:
     - % from 200-day average for each index, with a zero line;
     - 12-1 month momentum for each index;
     - `technicals_pillar` (0-10) with band lines.
   - Breadth: the latest L15 and L16 from `live_scores_weekly.csv → inputs_used`, marked "Live input".
   - A note line: "^NDX history starts 1985-10-01, ^RUT 1987-09-10; before then the pillar uses fewer indices."
4. **Score changes:** bars of `composite_change_13week` (blue up, red down) with ±1/±2 SD lines; last 3 years of
   pillar scores as lines.
5. **Today vs history:** table from `current_vs_history.csv`: item, today, percentile rank (full / 10y / 5y), last
   time this extreme. Highlight ranks below 10 or above 90.
6. **Core vs live:** the last 12 rows of `live_scores_weekly.csv` (core, live, gap, action stance, inputs used,
   stale inputs), plus a line of `gap` from `logs/live_log.csv`.
7. **Long-horizon context (new; clearly labelled "not a timing signal")**
   - From `current_reading.json → valuation_context`: CAPE, its full-history percentile, CAPE earnings yield, excess
     CAPE yield, earnings-yield quintile, and the historical mean 5y and 10y real return for that quintile.
   - The "credible" flag with the V1/V2 ICs.
   - The live forward P/E context: `context_fwd_pe`, `context_fwd_ey_minus_real_yield`, `context_score`.
   - Chart: CAPE over time from `valuation_context_monthly.csv`, plus a scatter of `ey_pct` vs `fwd_10y_real_ann_pct`.
8. **What the stance has meant:** table from `forward_returns_by_bucket.csv`.
   - Filters: index (SPX/NDX/RUT), period (Pre / IS / OOS; default OOS), horizon (1/3/6/12m; default 12m), and bucket type.
   - Columns: weeks, mean return, hit rate, mean forward max DD, worst forward max DD.
9. **Validation:** the selection table, pillar and composite PASS/FAIL with each test's value and threshold, the
   vote tests passed (x of 6; 4 needed), the override OOS lines, the gate hash, and the decision date.
10. **Data used:** `current_reading.json → data_used`: metric, public date, value, score, age in days, stale flag.
11. **Footer:** `manifest.json` (version, run time, code hash, gate hash, index start dates) and the "Known limits" from README.md.

## Rules

- Show numbers exactly as in the files (2 decimals for scores, 1 for percentages). No recomputation.
- Label every chart with its data source and the run date. A `demo` run carries a "SYNTHETIC - NOT FOR DECISIONS" watermark.
- Colors:
  - blue `#257de0` for risk-on and rises; red `#ec4647` for risk-off and falls;
  - index lines `#257de0`, `#f47230`, `#00b894` in the technicals panel;
  - ink `#191919`, secondary `#666666`.
  - Text never uses the series color. Every color state also has a text label.
- The page works offline except for the chart library from the CDN.
