# Weekly macro risk dashboard

A static site in `docs/` that shows the weekly risk score v3.4 reading. It is **monitor only**: the composite failed
its pre-registered out-of-sample test (OOS IC +0.03), so the equity tilt is off. It is not investment advice.

## First-time setup

1. **Merge this branch into the default branch** and push it to GitHub. Scheduled workflows run only from the default branch.
2. **Add the FRED key.** Settings > Secrets and variables > Actions > New repository secret. Name: `FRED_API_KEY`.
   Free keys: <https://fred.stlouisfed.org/docs/api/api_key.html>.
3. **Enable Pages.** Settings > Pages > Build and deployment > Source: **GitHub Actions** (not "Deploy from a branch").
4. **Run it once.** Actions > Weekly dashboard > Run workflow. The `deploy` job shows the site address.

## How the weekly job works

`.github/workflows/weekly.yml` runs every Friday at 22:30 UTC, after the US close, and on demand.

1. A fresh machine installs `requirements.txt` and runs `python site_build.py`. It uses no saved cache.
2. `site_build.py` downloads every source, retrying failures for several minutes.
3. It runs `riskscore_v3.py weekly` for the latest completed Friday, using only data public by that date.
4. It writes `docs/data/*.json`, the charts in `docs/img/`, and the pre-registration and validation pages.
5. The `deploy` job publishes `docs/` with `actions/deploy-pages`.

The job does **not** commit to the repo. GitHub does not start a branch-based Pages build for pushes made with the
workflow's own token, so committing back would not update the site. The full history is rebuilt on each run, so nothing
is lost. The `docs/` in git is the last version someone built and committed locally.

### When it fails

The build stops, and the site keeps the previous week, if:

- a required source is missing or index prices are out of date;
- the gate, the frozen decision or the in-sample selection no longer matches v3.4;
- a licensed raw value or the API key would end up in the output.

Rerun it from the Actions tab. Yahoo Finance is the likeliest cause, because it sometimes blocks cloud machines. If a
reading is more than 8 days old, the page shows a red warning.

**60-day limit:** GitHub turns off scheduled workflows in a public repo after 60 days with no repository activity. Any
commit resets this. If it happens, re-enable the workflow in the Actions tab.

## Run it locally

```bash
pip install -r requirements.txt
export FRED_API_KEY=...                       # never commit it
python site_build.py                          # latest completed Friday
python site_build.py --asof 2026-10-02 --docs /tmp/site   # what an earlier Friday looked like
python -m http.server 8000 --directory docs   # open http://localhost:8000
```

`--asof` writes to `docs/` unless you pass `--docs`. The page needs a web server; opening `index.html` as a file will not load the data.

## What is on the site

| Section | Content |
|---|---|
| Gauge | Core score × 10, with last week, 4, 13 and 52 weeks ago |
| Where it stands | Stance, percentile, tilt status, and what moves the score away from neutral |
| Overrides | O1 and O2: active or not, and which conditions are met |
| Score history | Score against the S&P 500, Nasdaq-100 and Russell 2000 |
| Pillars and metrics | Reading, 10-year percentile, score, weekly change, validation flag, source and dates |
| Sentiment and positioning | CFTC S&P 500 and VIX/VIX3M from v3.4, plus unscored context |
| Technicals | T1 to T5 for three indices, and T6 |
| Valuation backdrop | CAPE, earnings yield and the V1/V2 tests |
| Track record, methodology | Forward returns by stance, every gate test, and links to the full documents |

**Gauge bands** are the v3.4 stance edges times ten:

| Gauge | Label | v3.4 stance |
|---|---|---|
| 0–35 | Strong headwinds | Strongly risk-off |
| 35–45 | Headwinds | Risk-off lean |
| 45–55 | Neutral | Neutral |
| 55–65 | Tailwinds | Risk-on lean |
| 65–100 | Strong tailwinds | Strongly risk-on |

The label follows the score itself. The model stance changes only when the score clears an edge by 0.3, so the two can
differ for a few weeks; the page says so when they do.

**Validation flags** come from `validation_decision.json`. Inflation is trusted. Credit & rates is in the score but
untrusted. The other three pillars are not in the score, and each failed its own test.

## Data and licensing

| Source | Used for | Published |
|---|---|---|
| BLS, BEA, DOL, Federal Reserve, Philadelphia Fed, Sahm (via FRED) | Inflation, growth, real yields | Values and scores |
| Moody's Baa spread (FRED `BAA10Y`) | E1, E2, override O1 | **Score, percentile and direction only** |
| Cboe VIX and VIX3M (via FRED) | T6 | Ratio and score, not the index levels |
| CFTC Commitments of Traders | G1, context | Values |
| Yahoo Finance | Index closes, technicals | Values |
| Shiller (via `datasets/s-and-p-500`) | Valuation | Values |
| Chicago Fed NFCI and ANFCI, St. Louis Fed STLFSI4 | Context, never scored | Values |

FRED marks `BAA10Y` as Moody's copyright, so it is handled like the ICE BofA series. `weekly` also prints raw values to
the console, and logs of a public repo are public, so `site_build.py` removes those lines.

**Not on the site:** the manual Live tier (`data/live_inputs.csv`: ISM, NFIB, AAII, high-yield spread, breadth,
put/call and others). Much of it is licensed and none of it has a dependable free feed. `site_build.py` never reads
that file, so the site always shows the Core score.

## Files

| Path | Purpose |
|---|---|
| `site_build.py` | Runs v3.4 and writes the site data. Contains no scoring. |
| `validation/` | Frozen v3.4 decision and report, checked by hash on every build (`out/` is git-ignored) |
| `docs/index.html`, `docs/assets/` | The page. Edit these by hand. |
| `docs/data/`, `docs/img/`, `docs/*.md`, other `docs/*.html` | Generated. Do not edit. |

**At the annual review,** a new version needs new files in `validation/`, new hashes in `FROZEN_SHA256`, and a check of the
text in `docs/index.html` that states the v3.4 result (banner, pillar note, track record).
