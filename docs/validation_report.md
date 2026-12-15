# Validation report (v3.4-prereg-2026-12-15)

Status: **VALID**  |  run 2026-12-15T16:36:15+00:00  |  mode full  |  gate hash `ecc5dff5837f32a7836d8cb25d21c47dc0994eeb0f7e6b69775656a51e415b3e`

Selected in-sample: pillars Inflation, Credit & rates; momentum False; overrides O1

## Preconditions

- alfred_vintages_used: True
- missing_sources: []
- all_sources_present: True
- spx_history_long_enough: True
- ndx_history_long_enough: True
- rut_history_long_enough: True
- oos_weeks: 572
- oos_weeks_enough: True
- max_missing_share_oos: 0.0
- worst_missing_metric: B1
- missing_share_ok: True
- pit_replay_ok: True
- all_ok: True

## Pillars (each alone; 52-week horizon; OOS = 2015+)

| Pillar | Selected | IS IC SPX | OOS IC SPX | OOS IC NDX | Hit top-bottom q (pp) | DD bottom-top q (pp) | Worst-decile below median (%) | Marginal IC | P1 | P2 | P3 | P4 | P5 | P6 | PASS |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Inflation | True | +0.316 | +0.152 | +0.065 | +17.5 | -7.6 | +89.7 | +0.095 | True | True | True | True | True | True | **True** |
| Growth & labor | False | +0.211 | -0.658 | -0.598 | -76.3 | +5.9 | +5.2 | -0.409 | True | False | False | False | False | False | **False** |
| Credit & rates | True | +0.051 | -0.099 | -0.022 | -21.8 | +3.8 | +27.6 | -0.074 | True | False | False | False | False | False | **False** |
| Technicals | False | +0.127 | -0.215 | -0.334 | -22.4 | +3.8 | +37.9 | -0.082 | True | False | False | False | False | False | **False** |
| Sentiment & positioning | False | +0.030 | -0.397 | -0.352 | -20.5 | +5.1 | +5.2 | -0.192 | False | False | False | False | False | False | **False** |

## Composite

- IS IC SPX +0.366; OOS IC SPX +0.033, NDX +0.035
- OOS 12m hit rate risk-on +82.7% (98 wks) vs risk-off +82.4% (323 wks)
- OOS mean 12m forward max DD risk-off -13.9% vs risk-on -9.9%
- SPX test rule (50-100%): Sharpe +0.61 vs same-exposure +0.56, buy-hold +0.56, 200-day +0.56; max DD -24.3% vs same-exposure -22.6%, buy-hold -31.8%; weeks >10% under water +5.1% vs +6.7%; worst-decile capture +0.46 vs +0.63
- NDX test rule (50-100%): Sharpe +0.80 vs same-exposure +0.74, buy-hold +0.74, 200-day +0.73; max DD -20.9% vs same-exposure -25.1%, buy-hold -35.5%; weeks >10% under water +10.1% vs +11.9%; worst-decile capture +0.47 vs +0.65
- Tests: {'C1': True, 'C2': False, 'C3': False, 'C4': True, 'C5': True, 'C6': True, 'C7': True, 'C8': False, 'C9': True, 'C10': True}; vote tests passed 5/6 (need 4)  ->  **PASS = False**

## Overrides, OOS (information only)

- O1 (in use: True): active 68 wks; mean fwd 12m max DD active -11.4% vs inactive -13.4%
- O2 (in use: False): active 66 wks; mean fwd 12m max DD active -15.3% vs inactive -12.9%

## Long-horizon valuation context (not in the timing score)

- V1: IC(CAPE earnings yield, fwd 10y real return) = +0.563 (t +5.8, 1487 months, threshold 0.3) -> True; OOS descriptive n/a (23 months)
- V2: IC(CAPE earnings yield, fwd 5y real return) = +0.419 (t +3.3, 1547 months, threshold 0.2) -> True; OOS descriptive +0.665 (83 months)
- Context credible: **True**

## Decision (pre-registered mapping)

- Regime tilt enabled: **False**
- Overrides in use: ['O1']
- Trusted pillars: ['Inflation']
- Untrusted pillars in the score: ['Credit & rates']
- Candidates for next annual version: none
- Valuation context credible: True
