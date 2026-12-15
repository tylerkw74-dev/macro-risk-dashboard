# Risk-on / risk-off score v3.4 - handoff package

A weekly market-tilt score for a long-only equity book. It builds a point-in-time score history from 1975, tests it
against the S&P 500 and the Nasdaq-100 (the Russell 2000 feeds the technicals), and applies a validation gate that
was written down before any real-data run (`PREREGISTRATION.md`).
Code: `riskscore_v3.py` (one file). Version v3.4, frozen 2026-12-15. It replaces v3.3 and v3.2; neither was run on real data.
The only change from v3.3: C7 (vs the 200-day rule) is a vote test, not a must-pass (see the change log in PREREGISTRATION.md).

## Repo layout

```
riskscore/
├── README.md               this file: setup, exact commands, outputs, Codex instructions
├── PREREGISTRATION.md      design rationale and pass/fail thresholds, fixed before any real run (hash-locked)
├── DASHBOARD_SPEC.md       spec for a simple web dashboard that reads out/
├── requirements.txt
├── .gitignore
├── riskscore_v3.py         all logic
├── data/
│   ├── live_inputs.csv     manual weekly inputs (L1, L2, L4-L8, L10, L11, L13-L16); you edit this
│   ├── user/aaii.csv       OPTIONAL: AAII history (columns date,bull,bear; needs AAII membership) -> core metric G2
│   └── cache/              download cache (created; git-ignored)
├── out/                    outputs of the real run (created; git-ignored)
└── logs/live_log.csv       append-only weekly live log (created by the first real weekly run; commit it)
```

## Setup (once)

```bash
cd riskscore
python3 -m venv .venv && source .venv/bin/activate      # Python 3.10 or newer
pip install -r requirements.txt
export FRED_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx      # free key: https://fred.stlouisfed.org/docs/api/api_key.html
git init && git add -A && git commit -m "risk score v3.4 frozen" && git tag prereg-v3.4
```

Network access is needed to these hosts:

- `api.stlouisfed.org` and `fred.stlouisfed.org` (FRED)
- Yahoo Finance, through `yfinance` (^GSPC, ^NDX, ^RUT)
- `www.cftc.gov` (COT history files)
- `raw.githubusercontent.com` (Shiller monthly data)

## Exact run commands

```bash
# 1. Smoke tests (no network; synthetic data). Each must exit with code 0.
python3 -m pyflakes riskscore_v3.py
python3 riskscore_v3.py validate --demo --out out_demo
python3 riskscore_v3.py weekly   --demo --out out_demo

# 2. The one real validation run (first time; then once a year in January as a new version).
python3 riskscore_v3.py validate --out out --refresh

# 3. Every week, Friday after 17:00 New York time or over the weekend:
#    first add this week's rows to data/live_inputs.csv, then:
python3 riskscore_v3.py weekly --out out
git add logs/live_log.csv data/live_inputs.csv && git commit -m "weekly $(date +%F)"

# Optional: replay what the score said on a past Friday, using only the data public then
python3 riskscore_v3.py weekly --out out_replay --asof 2022-10-14
```

The first real run downloads full ALFRED vintage histories and the CFTC files, so it takes several minutes. Later
runs use the cache: prices refresh after 1 hour, FRED after 6 hours, CFTC and Shiller after 20 hours.
`--demo-seed` and `--demo-signal` exist only to reproduce the synthetic calibration in PREREGISTRATION.md.

## Instructions for the coding agent (Codex)

1. Do not edit `riskscore_v3.py`, `PREREGISTRATION.md` or the `GATE` dict. The script checks the gate hash
   `ecc5dff5837f32a7836d8cb25d21c47dc0994eeb0f7e6b69775656a51e415b3e` and refuses to run if the thresholds changed.
2. Run the commands in step 1, then step 2, then step 3, in that order.
3. If a download fails, fix the environment (key, network, package versions) and rerun. Do not change thresholds,
   periods, metrics, weights, anchors, lags or overrides.
4. If `validate` reports **INVALID**, report which precondition failed and stop. Do not work around it.
5. If the CFTC parser fails because the file layout changed, fix only the column names in `cftc_sp500()`. Keep the
   same contracts (138741 × 5 plus 13874A) and the same measure, and report the change.
6. If you must change code to fix a crash, change only the failing lines, keep the `GATE` dict untouched, and list
   every change (file, line, reason). Then rerun steps 1-3.
7. Report back exactly:
   - the console output of `validate`;
   - `out/validation_report.md`, `out/validation_decision.json`, `out/current_reading.json`, `out/manifest.json`;
   - the three PNG charts;
   - any warnings (STALE data, coverage below 60%, failed downloads).

## Outputs (all in `out/`; `manifest.json` lists what was written)

| File | Contents |
|---|---|
| `core_scores_weekly.csv` | One row per Friday. Columns: `date`; `*_value` and `*_score` for every metric (B1-B2, C1-C4, E1-E2, R1-R2, T1-T6, G1-G2); one column per selected pillar; `coverage`; `pillar_average`; `momentum_score`; `composite`; `composite_change_13week`; `band`; `stance`; `O1_active`, `O2_active`; `action_band`; `action_stance`; `SPX/NDX/RUT_above_200dma`; `SPX/NDX/RUT_close`; `equity_weight` (under the frozen decision) |
| `live_scores_weekly.csv` | One row per Friday with live inputs: `date, core_composite, core_stance, live_raw, live_capped, live_stance, gap_live_minus_core, action_stance, inputs_used, inputs_stale_or_missing, context_fwd_pe, context_fwd_ey_minus_real_yield, context_score, equity_weight`. Header only until real live rows exist. |
| `technicals_weekly.csv` | For each index (SPX, NDX, RUT): T1-T5 values and scores; VIX/VIX3M ratio and its score; `technicals_pillar` |
| `valuation_context_monthly.csv` | CAPE, CAPE earnings yield, excess CAPE yield, public date, forward 5y and 10y real returns (where complete) |
| `chart_score_vs_spx_ndx.png` | Top: S&P 500, Nasdaq-100, Russell 2000 rebased, log scale. Bottom: core score (and live when present). Action-stance bands shaded; dashed line at the 2015 out-of-sample start. |
| `chart_score_changes.png` | 13-week change in the score with ±1/±2 SD lines; last 3 years split by pillar |
| `chart_technicals.png` | Last 5 years: % from 200-day average and 12-1 momentum for each index; Technicals pillar score |
| `forward_returns_by_bucket.csv` | By action stance and by IS-edge quintile × index × horizon (1/3/6/12m) × period: `weeks, mean_ret_pct, median_ret_pct, hit_rate_pct, mean_fwd_maxdd_pct, worst_fwd_maxdd_pct` |
| `current_reading.json` | Core score, stance, pillars, momentum; overrides (in use, active); technicals by index; live and live context; action stance and equity weight; percentile rank of today's score; long-horizon valuation context; the data used for each metric |
| `current_vs_history.csv` | Today vs its own history for the composite, its change, each pillar, each metric score and raw value |
| `backtest_ic.csv` | Rank IC and Newey-West t: composite and each pillar alone × index × horizon × period |
| `backtest_rules.csv` | CAGR, volatility, Sharpe, max DD, time underwater (all, longest, more than 10% deep), average weight and turnover for: constant 80%, regime rule (live sizing), test rule (50-100%), regime rule without overrides, 200-day rule, buy-and-hold, and same-exposure constants |
| `selection_gate.csv` | In-sample selection of pillars, the momentum term and the overrides (data to 2014 only) |
| `validation_report.md/.json` | `validate` only: every precondition and test, with values and PASS/FAIL |
| `validation_decision.json` | Frozen by the first VALID `validate`. Read by every `weekly` run. Replaced only with `--revalidate`. |
| `manifest.json` | Run time, mode, code hash, gate hash, decision in force, index start dates, outputs written |
| `../logs/live_log.csv` | Append-only: each new live week once. Never edit old rows. |

## How the score works (short)

- **Pillars** (equal weight; all provisional; selected in-sample with data to 2014):

  | Pillar | Metrics | Scoring |
  |---|---|---|
  | Inflation | B1 core CPI 3m annualized, B2 core PCE y/y | 10-year percentile |
  | Growth & labor | C1 Philly Fed NSA, C2 payrolls, C3 claims, C4 Sahm | 10-year percentile |
  | Credit & rates | E1 Baa spread, E2 its 63-day change, R1 10y TIPS yield, R2 its 63-day change | 10-year percentile |
  | Technicals | T1-T5 on three indices, averaged; T6 VIX/VIX3M (from 2008) | fixed anchors |
  | Sentiment & positioning | G1 CFTC speculators (continuation); G2 AAII (contrarian, optional) | flat 5 between the 20th and 80th percentiles |

- **Score momentum:** the 13-week change of the pillar average, weight 0.5, provisional.
- **Overrides** (kept only if they pass an in-sample test):
  - O1: credit widening (top 20%) and the S&P 500 below its 200-day average → at most Risk-off lean.
  - O2: core CPI pace (top 20%) and a 10y yield jump (top 20%) → at most Neutral.
- **Stances:** below 3.5 Strongly risk-off; 3.5-4.5 Risk-off lean; 4.5-5.5 Neutral; 5.5-6.5 Risk-on lean;
  6.5 and above Strongly risk-on. Hysteresis 0.3.
- **Equity weight:** 0.80 + tilt (−15 / −7.5 / 0 / +7.5 / +15 points), only if the composite passed validation.
- **Long-horizon context:** CAPE-based. Shown, never used for timing; tested against 5- and 10-year returns.
- **Live tier:** fixed anchors; Live = Core + clip(LiveRaw − Core, −1, +1). It moves the action stance by one band
  only inside the hysteresis zone. L2 (forward P/E) is context only.
- **Index starts on Yahoo:** ^GSPC 1927, ^NDX 1985-10-01, ^RUT 1987-09-10. Before 1985 the technicals use the
  S&P 500 alone. The script prints the actual start dates.

## Weekly routine

1. Add this week's live rows to `data/live_inputs.csv` (instructions at the top of that file).
2. Run `python3 riskscore_v3.py weekly --out out`.
3. Read the console summary:
   - If a STALE line appears, find the cause.
   - If a WARNING says there is no score this week, keep last week's stance.
   - Note any active override.
4. Act only if the equity weight changed. Trade at the next close.
5. Commit `logs/live_log.csv` and `data/live_inputs.csv`.

## Known limits

- Index returns exclude dividends. Drawdowns use Friday closes.
- The OOS period holds about 11 independent years; treat every result as weak evidence. The synthetic calibration
  shows that the gate is strict: it rarely passes noise and often rejects modest real signals.
- Breadth has no free long history, so it is Live only. When the full-size S&P 500 contract stops reporting, the E-mini
  carries the CFTC series.
- The live log from 2026-12-18 is the only clean forward test.
