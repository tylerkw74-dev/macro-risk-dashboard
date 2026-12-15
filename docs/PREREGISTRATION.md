# Pre-registered design and validation gate - risk score v3.4

Frozen on **2026-12-15**, before any real-data run. It replaces v3.3 and v3.2 (neither was ever run on real data).
Gate version `v3.4-prereg-2026-12-15`.

**Gate hash (SHA-256 of the `GATE` dict in `riskscore_v3.py`):**
`ecc5dff5837f32a7836d8cb25d21c47dc0994eeb0f7e6b69775656a51e415b3e`

The script refuses to run if the code's thresholds do not match this hash. Commit and tag the repo
(`git tag prereg-v3.4`) before the first real run. Any change to a threshold is a new version, with a new date and
a new hash, and takes effect only at the annual review.

## Change log

| Version | Date | Change | Made before any real-data run? |
|---|---|---|---|
| v3.2 | 2026-12-15 | First frozen gate | Yes |
| v3.3 | 2026-12-15 | Technicals, change metrics, valuation context, overrides O1/O2, tails-only sentiment, drawdown tests, Live L1/L2; see the table below | Yes |
| v3.4 | 2026-12-15 | C7 (test rule no worse than the 200-day rule) is no longer a must-pass. It joins the vote group. Composite PASS = C1, C2, C3 and C5, and at least 4 of the 6 vote tests (C4, C6, C7, C8, C9, C10). No other change. | Yes. Decided by the owner after the synthetic calibration showed C7 was the main blocker for real planted signals. No real data seen. |

## How the v3.3 choices were made

Each change comes from economic priors and published evidence. None came from out-of-sample results.

- No real-data run of v3.3 or v3.4 has been made, not even the Shiller proxy (that mode was removed for this reason).
- The thresholds were calibrated on synthetic data only (see "Calibration" below).

**Honest note on v3.2:** v3.2's choice to lock the Inflation pillar and drop Valuation, Policy and Sentiment came
partly from a stress test that saw 2015+ proxy data. v3.3 removes that lock: every pillar is now provisional and is
selected only with data up to 2014.

| Change | Prior / evidence |
|---|---|
| Technicals pillar: price vs 50/200-day averages, cross state, 12-1 momentum, 52-week drawdown | Time-series momentum: the past 12-month return predicts the next ones in equity index futures (Moskowitz, Ooi, Pedersen 2012, JFE). Faber (2007): a 10-month average rule reduces drawdowns with little cost in return. |
| VIX/VIX3M scored contrarian, tails only, half weight | An inverted VIX term structure has acted as a contrarian buy signal (Fassas & Hourvouliades 2019, JRFM). The slope also predicts S&P 500 returns (Johnson 2017, JFQA). The evidence is mixed, hence the half weight. |
| Russell 2000 in technicals | Adds small-cap participation (a breadth proxy) from free data. ^RUT on Yahoo starts 1987-09-10; ^NDX starts 1985-10-01. |
| Breadth (% above 200-day, highs minus lows) only in Live | No free long-history source: the S5TH and MMTH histories need a paid Barchart membership. |
| Credit spread and real yield, level and 63-day change | Credit spreads, mostly the excess bond premium, lead activity and equity prices (Gilchrist & Zakrajšek 2012, AER). Higher real yields raise the discount rate. |
| Score momentum (13-week change of the pillar average, weight 0.5) | Markets respond to changes in conditions, not only levels. Provisional. |
| Valuation removed from timing; kept as long-horizon context | CAPE explains a large share of 10-year returns and little of 1-year returns (Campbell & Shiller 1998; many updates). |
| Override O1: credit widening + S&P 500 below its 200-day average -> at most Risk-off lean | Combines the credit channel (Gilchrist & Zakrajšek) with the trend channel (Faber; MOP). Both together mark a stressed regime. |
| Override O2: fast core inflation + jump in the 10y yield -> at most Neutral | In high-inflation regimes, stocks and bonds fall together and policy cannot cushion equities (BIS Quarterly Review Dec 2023; Molenaar et al. 2023). |
| Sentiment and positioning score away from 5 only beyond the 20th/80th percentiles | Survey sentiment of individual investors is a contrary indicator (Fisher & Statman 2000, FAJ). Its value is at extremes. |
| CFTC speculators treated as continuation, not contrarian | For S&P 500 futures, large-speculator sentiment is a price-continuation indicator (Wang 2003). Evidence that COT predicts reliably is weak, hence tails only and provisional. |
| Separate 200-day overlay removed | The 200-day signal now enters through Technicals and O1. A third use would triple-count it. |

## Definitions (fixed)

- **Data:** weekly Friday calendar from 1975. Revised macro data come from real FRED/ALFRED vintages (API key). Also
  used: Yahoo `^GSPC`, `^NDX`, `^RUT` closes (price indices), the CFTC legacy COT files, and Shiller's monthly data.
- **Horizon:** 52 weeks. **Forward return:** close at week t to close at week t+52. **Forward max drawdown:** the
  worst peak-to-trough fall of weekly closes inside that window.
- **Periods:** Pre = to 1994-12-31; IS = 1995-01-01 to 2014-12-31; OOS = 2015-01-01 to the last week with a full
  52-week window. A week counts in a period only if its whole forward window ends inside that period (purge).
- **IC:** Spearman rank correlation between the signal at week t and the 52-week forward return. Newey-West t is reported.
- **Hit rate:** share of weeks with a positive 52-week forward return.
- **Quintiles:** edges set on the signal's own IS distribution, then applied to OOS.
- **Action stance:** band after hysteresis (0.3), the live tie-break, and the overrides in use.
  Pools: risk-on = action bands 3-4; risk-off = action bands 0-1.
- **Rules** (all decide at the Friday close, trade at the next Friday close, pay 5 bp per unit of turnover, and earn DFF on cash):

  | Rule | Equity weight |
  |---|---|
  | Test rule (used in C5-C10) | 50 / 62.5 / 75 / 87.5 / 100% by action stance, the same range as the 200-day benchmark |
  | Live sizing | 80% ± 15 points: a scaled-down use of the same signal |
  | 200-day benchmark | 100% above the 200-day average, 50% below |
  | Buy-and-hold | 100% |
  | Same-exposure | constant at the test rule's average weight |

- **Worst decile:** the worst 10% of 52-week index windows that start in OOS. Capture = mean rule return / mean index
  return over those windows.
- **Deep underwater:** share of OOS weeks with the equity curve more than 10% below its prior peak.

## Selection (automatic; data to 2014-12-31 only)

- Every pillar is provisional. A pillar is kept only if leaving it out lowers the 12-month IC (mean of SPX and NDX)
  in both Pre and IS. If no pillar passes, all pillars are used and the score is monitor-only.
- The momentum term is kept only if adding it raises that IC in both Pre and IS.
- An override is kept only if, in Pre+IS (SPX), it was active for at least 26 weeks and the mean 52-week forward
  max drawdown when active minus when inactive is ≤ −2.0 pp.

## Preconditions: all must hold, or the run is INVALID (fix the data and rerun; nothing is frozen)

| # | Check | Requirement |
|---|---|---|
| D1 | ALFRED vintages | All six vintage series downloaded with real vintages (FRED API key set) |
| D2 | Sources | All required sources present: 6 vintage series, BAA10Y, DFF, DFII10, DGS10, VIXCLS, VXVCLS, SPX, NDX, RUT, CFTC, SHILLER. AAII is optional. |
| D3 | Index history | S&P 500 first price ≤ 1980-12-31; Nasdaq-100 ≤ 1986-12-31; Russell 2000 ≤ 1990-12-31 |
| D4 | OOS sample | ≥ 500 weekly observations with a full 52-week window |
| D5 | Data gaps | No selected metric (except optional G2) missing in more than 10% of OOS weeks |
| D6 | Point-in-time replay | Score, action stance and selection identical on 2016-06-03, 2020-03-20, 2022-10-14 and 2025-11-21 when rebuilt only from data public on each date |

## Pillar test (each pillar scored alone)

| # | Test | Threshold |
|---|---|---|
| P1 | IS IC, S&P 500 | ≥ +0.05 |
| P2 | OOS IC | mean of SPX and NDX ≥ +0.05, **and** each ≥ 0.00 |
| P3 | OOS hit rate, top quintile minus bottom quintile (SPX) | ≥ +5.0 pp |
| P4 | OOS mean forward max DD, bottom quintile minus top quintile (SPX) | ≤ −1.0 pp |
| P5 | OOS marginal IC: composite with the pillar minus without it | > 0.00 (counts as pass if the pillar is the only one) |
| P6 | OOS worst-decile windows (SPX): share whose start-week pillar score was below its IS median | ≥ 60% |

**Pillar PASS = P1 and P2 and P5 and (P3 or P4 or P6).**

## Composite test (the score as selected in-sample)

| # | Test | Threshold |
|---|---|---|
| C1 | IS IC, S&P 500 | ≥ +0.05 |
| C2 | OOS IC | mean of SPX and NDX ≥ +0.05, **and** each ≥ 0.00 |
| C3 | OOS hit rate, risk-on pool minus risk-off pool (SPX) | ≥ +5.0 pp, ≥ 26 weeks per pool |
| C4 | OOS mean forward max DD, risk-off pool minus risk-on pool (SPX) | ≤ −2.0 pp, ≥ 26 weeks per pool |
| C5 | Test rule Sharpe minus same-exposure Sharpe | mean of SPX and NDX ≥ 0.00, **and** each ≥ −0.03 |
| C6 | Test rule vs buy-and-hold | max DD ≥ 2.0 pp shallower **and** Sharpe ≥ buy-and-hold − 0.05, both indices |
| C7 | Test rule vs 200-day rule (vote test since v3.4) | Sharpe ≥ 200-day Sharpe − 0.05, both indices |
| C8 | Test rule vs same-exposure: max drawdown | ≥ 1.0 pp shallower, both indices |
| C9 | Test rule vs same-exposure: deep underwater | share of weeks > 10% below peak no higher than same-exposure, both indices |
| C10 | Test rule vs same-exposure: worst-decile capture | capture ≤ same-exposure capture − 0.05, both indices |

**Composite PASS = C1 and C2 and C3 and C5, and at least 4 of the 6 vote tests (C4, C6, C7, C8, C9, C10).**

## Long-horizon valuation context (never in the timing score)

| # | Test (monthly, 1881 onward, only windows ending on or before 2014-12-31) | Threshold |
|---|---|---|
| V1 | IC of CAPE earnings yield vs forward 10-year real total return | ≥ +0.30 |
| V2 | IC of CAPE earnings yield vs forward 5-year real total return | ≥ +0.20 |

The context reading is labelled "credible" only if V1 and V2 pass. Out-of-sample windows (5-year windows from 2015;
only about 2 years of 10-year windows) are reported for information only.

## Decision mapping (applied by the script; you do not choose)

| Result | Action |
|---|---|
| Composite PASS (and at least one pillar selected) | Regime tilt ON |
| Composite FAIL, or no pillar selected | Tilt = 0. The score is monitor-only. |
| Overrides | Those kept in-sample always shape the action stance; they matter only when the tilt is ON |
| Selected pillar fails its test | Flagged "untrusted". The set does not change until the next annual version. |
| Unselected pillar passes | Candidate for the next annual version. Never added mid-year. |
| Any precondition fails | Run INVALID. Nothing is frozen; tilt stays OFF. |

## Calibration (synthetic data only, before any real run)

The gate was run on synthetic data sets with the same structure as the real sources. In the noise runs the macro
data has no link to prices. In the "planted" runs, core inflation is linked to future index returns.

Same seeds for both versions (noise 400-439, modest 600-623, strong 500-523). The per-test results are identical in
both versions; only the pass rule differs.

| World | Runs | Composite PASS v3.3 | Composite PASS v3.4 | Inflation pillar PASS | Median composite OOS IC |
|---|---|---|---|---|---|
| Pure noise | 40 | 0% | 0% | 5% | 0.00 |
| Modest planted signal | 24 | 17% | 17% | 33% | 0.18 |
| Strong planted signal | 24 | 29% | 58% | 63% | 0.28 |

What this means:

- The gate still lets no noise through in 40 runs.
- Making C7 a vote test doubles the pass rate for a strong signal (29% to 58%). It does not change the modest case
  (17%): there the must-pass tests and the vote count bind.
- With a modest signal, C1, C2, C3 and C5 all pass in 29% of runs, and the vote count then decides.
- C9 separates signal from noise poorly: path measures are noisy over about 11 OOS years. It is one of six votes.
- These are design properties, chosen before any real data. Do not loosen them after seeing results.

## Annual review (each January)

- Rerun `validate --revalidate` only as a new version: bump the version and date, record the new hash here, and commit.
- Thresholds may change only in that new version, and must be written down before its run.
