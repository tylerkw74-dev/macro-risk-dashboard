#!/usr/bin/env python3
"""
riskscore_v3.py - Risk-on / risk-off score v3.4. Pre-registered 2026-12-15; replaces v3.3 (and v3.2) before any real-data run.
v3.4 change (only): C7 (vs the 200-day rule) is a vote test, not a must-pass; composite PASS = C1, C2, C3, C5 and at least 4 of
(C4, C6, C7, C8, C9, C10).

TIMING SCORE (weekly, Friday close). Pillars are equal-weighted; each pillar is the weighted average of its metric
scores (0-10). Every pillar is provisional: the in-sample selection gate (data to 2014-12-31 only) keeps it only if
it adds 12-month rank IC in both Pre-1995 and 1995-2014.
  Inflation                B1 core CPI 3m annualized, B2 core PCE y/y                    trailing 10y percentile
  Growth & labor           C1 Philly Fed NSA 3m avg, C2 payrolls 3m chg, C3 claims 4wk y/y, C4 real-time Sahm
  Credit & rates           E1 Baa-10y spread, E2 its 63-day change, R1 10y TIPS yield, R2 its 63-day change
  Technicals               T1-T5 on S&P 500, Nasdaq-100, Russell 2000 (averaged), T6 VIX/VIX3M   fixed anchors
  Sentiment & positioning  G1 CFTC S&P 500 speculators net/OI (continuation), G2 AAII bull-bear (contrarian,
                           optional CSV); both score away from 5 only beyond their 20th/80th percentiles
  + score momentum         13-week change of the pillar average, percentile, weight 0.5 pillar (provisional)
OVERRIDES (caps on the stance; each kept only if it passes an in-sample test fixed in GATE):
  O1  Baa spread 63-day widening in its top 20% AND S&P 500 below its 200-day average  -> at most Risk-off lean
  O2  Core CPI 3m pace in its top 20% AND 10y Treasury 63-day rise in its top 20%     -> at most Neutral
LONG-HORIZON CONTEXT (never in the timing score): Shiller CAPE, CAPE earnings yield, excess CAPE yield, tested
  against forward 5- and 10-year real total returns.
LIVE TIER: weekly manual inputs (data/live_inputs.csv), fixed anchors. Live = Core + clip(LiveRaw - Core, -1, +1).
  Core is the stance of record; Live moves it one band only inside the hysteresis zone.
ACTION: equity weight = strategic weight (0.80) + stance tilt (-15/-7.5/0/+7.5/+15 pts), only if the composite
  passed validation. Stance = band after hysteresis, live tie-break and overrides.
VALIDATION: the pre-registered GATE below (hash-locked). `validate` freezes the decision.

Commands (see README.md):
  python riskscore_v3.py validate          # once, and each January as a new version
  python riskscore_v3.py weekly            # every week
Options: --demo (synthetic smoke test), --demo-seed N, --demo-signal X (calibration only), --asof YYYY-MM-DD,
         --base 0.8, --out out, --data-dir data, --live-csv PATH, --log PATH, --refresh, --revalidate
Needs:   FRED_API_KEY (ALFRED vintages). Without it a run is never VALID.
Limits:  index returns are price returns (no dividends). Drawdowns use Friday closes.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone

import numpy as np
import pandas as pd

VERSION = "v3.4"
UA = {"User-Agent": "Mozilla/5.0 (riskscore_v3)"}
BAND_EDGES = [3.5, 4.5, 5.5, 6.5]
BAND_NAMES = ["Strongly risk-off", "Risk-off lean", "Neutral", "Risk-on lean", "Strongly risk-on"]
HYSTERESIS = 0.3
MIN_COVERAGE = 0.6
TILT = {0: -0.15, 1: -0.075, 2: 0.0, 3: 0.075, 4: 0.15}
TEST_RULE = {0: 0.50, 1: 0.625, 2: 0.75, 3: 0.875, 4: 1.00}     # gate test sizing (same range as the 200-day benchmark)
COST_BP = 5.0
MOMENTUM_WEIGHT = 0.5
PERIODS = {"Pre": ("1900-01-01", "1994-12-31"), "IS": ("1995-01-01", "2014-12-31"), "OOS": ("2015-01-01", "2100-12-31")}
SELECTION_PERIODS = ("Pre", "IS")          # selection never sees data after 2014-12-31
INDICES = {"SPX": "^GSPC", "NDX": "^NDX", "RUT": "^RUT"}
GATE_INDICES = ("SPX", "NDX")
CACHE_HOURS = {"price": 1, "macro": 6, "slow": 20}
INK, INK2, GRID = "#191919", "#666666", "#e7e7e7"
BLUE, RED, SERIES = "#257de0", "#ec4647", ["#257de0", "#f47230", "#00b894"]


def _m(id, pillar, kind, stale, label, w=1.0, shape=None, anchors=None):
    return {"id": id, "pillar": pillar, "kind": kind, "stale": stale, "label": label, "w": w, "shape": shape, "anchors": anchors}


METRICS = [
    _m("B1", "Inflation", "pct", 75, "Core CPI, 3m annualized (%)", shape="down"),
    _m("B2", "Inflation", "pct", 75, "Core PCE, y/y (%)", shape="down"),
    _m("C1", "Growth & labor", "pct", 75, "Philly Fed current activity NSA, 3m avg", shape="overheat"),
    _m("C2", "Growth & labor", "pct", 75, "Payrolls, 3m avg change (k)", shape="up"),
    _m("C3", "Growth & labor", "pct", 21, "Initial claims NSA, 4wk sum y/y (%)", shape="down"),
    _m("C4", "Growth & labor", "pct", 75, "Sahm rule, real time (pp)", shape="down"),
    _m("E1", "Credit & rates", "pct", 10, "Baa minus 10y Treasury (pp)", shape="down"),
    _m("E2", "Credit & rates", "pct", 10, "Baa spread, 63-day change (bp)", shape="down"),
    _m("R1", "Credit & rates", "pct", 10, "10y TIPS real yield (%)", shape="down"),
    _m("R2", "Credit & rates", "pct", 10, "10y TIPS real yield, 63-day change (bp)", shape="down"),
    _m("T1", "Technicals", "anchor", 10, "% from 50-day avg (value: S&P 500; score: avg of indices)", w=0.5,
       anchors=[(-10, 1), (-5, 3), (0, 5), (5, 7), (10, 8)]),
    _m("T2", "Technicals", "anchor", 10, "% from 200-day avg (value: S&P 500; score: avg of indices)", w=1.0,
       anchors=[(-20, 1), (-10, 2.5), (-3, 4), (0, 5), (3, 6), (10, 7.5), (20, 8)]),
    _m("T3", "Technicals", "anchor", 10, "50/200-day cross, 1 = golden (value: S&P 500; score: avg)", w=0.5, anchors=[(0, 3), (1, 7)]),
    _m("T4", "Technicals", "anchor", 10, "12-1 month momentum % (value: S&P 500; score: avg)", w=1.0,
       anchors=[(-30, 1), (-15, 2.5), (0, 4.5), (10, 6), (20, 7), (40, 8)]),
    _m("T5", "Technicals", "anchor", 10, "Drawdown from 52-week high % (value: S&P 500; score: avg)", w=1.0,
       anchors=[(-40, 2), (-20, 2.5), (-10, 4), (-5, 5.5), (0, 6.5)]),
    _m("T6", "Technicals", "anchor", 10, "VIX / VIX3M ratio (contrarian at tails)", w=0.5,
       anchors=[(0.80, 4), (0.85, 5), (1.00, 5), (1.10, 6.5), (1.20, 7)]),
    _m("G1", "Sentiment & positioning", "pct", 21, "CFTC S&P 500 speculators net / OI (%)", shape="tails_cont"),
    _m("G2", "Sentiment & positioning", "pct", 21, "AAII bull minus bear, 4wk avg (pp) [optional CSV]", shape="tails_contra"),
]
META = {m["id"]: m for m in METRICS}
OPTIONAL_METRICS = ("G2",)
OVERRIDES = {"O1": {"label": "Baa spread widening (top 20%) + S&P 500 below 200-day average", "cap": 1},
             "O2": {"label": "Core CPI pace (top 20%) + 10y yield jump (top 20%)", "cap": 2}}
# FRED series fetched with full ALFRED history: (frequency, fallback lag in days after period end; used only for
# periods before the first vintage)
VINTAGE_SERIES = {"CPILFESL": ("M", 15), "PCEPILFE": ("M", 30), "PAYEMS": ("M", 7), "ICNSA": ("W", 5),
                  "GACDFNA066MNFRBPHI": ("M", 0), "SAHMREALTIME": ("M", 7)}
FRED_DAILY = ["BAA10Y", "DFF", "DFII10", "DGS10", "VIXCLS", "VXVCLS"]


def _l(role, target, pillar, w, max_age, anchors, label):
    return {"role": role, "target": target, "pillar": pillar, "w": w, "max_age": max_age, "anchors": anchors, "label": label}


LIVE = {
    "L1": _l("add", None, "Credit & rates", 0.5, 10, [(-100, 9.5), (-50, 8), (-25, 7), (0, 6), (25, 4.5), (50, 3), (75, 2), (100, 1)],
             "CME FedWatch: implied change in policy rate over ~6 months (bp)"),
    "L2": _l("context", None, None, 0, 10, [(1, 1), (2, 3), (3, 5), (4, 7), (5, 8.5), (6, 9.5)],
             "S&P 500 forward 12m P/E (context: forward earnings yield minus 10y real yield)"),
    "L4": _l("replace", "E1", "Credit & rates", 1.0, 10, [(275, 8), (350, 6), (450, 4), (550, 2), (700, 0)], "ICE BofA US HY OAS (bp)"),
    "L5": _l("replace", "E2", "Credit & rates", 1.0, 10, [(-50, 9), (0, 6), (25, 4.5), (50, 3), (100, 1), (200, 0)], "HY OAS, 13-week change (bp)"),
    "L6": _l("replace", "C1", "Growth & labor", 1.0, 40, [(45, 1), (48, 3.5), (50, 5), (52, 6.5), (55, 8.5), (58, 7)], "ISM manufacturing PMI"),
    "L7": _l("add", None, "Growth & labor", 0.5, 40, [(47, 1), (50, 3.5), (52, 5), (55, 7), (58, 8), (61, 7)], "ISM services PMI"),
    "L8": _l("add", None, "Growth & labor", 0.5, 40, [(90, 1), (93, 3), (95, 4), (98, 5.5), (101, 7), (104, 8)], "NFIB Small Business Optimism"),
    "L10": _l("replace", "G2", "Sentiment & positioning", 1.0, 10, [(-40, 9), (-8, 5), (22, 5), (45, 1)], "AAII bull minus bear, 4wk avg (pp)"),
    "L11": _l("add", None, "Sentiment & positioning", 0.5, 40, [(5, 8), (20, 5), (80, 5), (95, 2)], "Prime-broker HF net leverage percentile"),
    "L13": _l("add", None, "Sentiment & positioning", 0.5, 40, [(3.0, 1.5), (3.8, 5), (5.0, 5), (6.0, 9)], "BofA Global FMS cash (%)"),
    "L14": _l("add", None, "Sentiment & positioning", 0.5, 10, [(0.75, 2), (0.85, 5), (1.05, 5), (1.25, 9)], "Cboe total put/call, 10-day avg"),
    "L15": _l("add", None, "Technicals", 0.5, 10, [(15, 2), (35, 4), (50, 5), (70, 6.5), (85, 7.5)], "% of S&P 500 stocks above 200-day avg"),
    "L16": _l("add", None, "Technicals", 0.5, 10, [(-400, 2), (-100, 4), (0, 5), (100, 6), (400, 7.5)], "NYSE new highs minus new lows, 10-day avg"),
}
LIVE_CAP = 1.0
LIVE_COLS = ["week", "input_id", "value", "published", "source", "note"]

# ------------------------------------------------------------------------------------------------
# PRE-REGISTERED VALIDATION GATE v3.4 (frozen 2026-12-15). Do not edit: the hash below must match.
# ------------------------------------------------------------------------------------------------
GATE = {
    "version": "v3.4-prereg-2026-12-15",
    "horizon_weeks": 52,
    "periods": {"Pre": ["1900-01-01", "1994-12-31"], "IS": ["1995-01-01", "2014-12-31"],
                "OOS": ["2015-01-01", "latest with a full 52-week forward window"]},
    "test_indices": ["SPX", "NDX"],
    "selection": {"rule": "keep a pillar (and the momentum term) only if it adds 12m rank IC (mean of SPX, NDX) in Pre and IS; "
                          "if no pillar passes, use all pillars and treat the score as monitor-only",
                  "override_keep_min_active_weeks": 26, "override_keep_dd_gap_max_pp": -2.0,
                  "override_keep_rule": "in Pre+IS, mean 52w forward max DD (SPX) when active minus when inactive <= -2.0 pp"},
    "preconditions": {"require_alfred_vintages": True, "spx_first_date_max": "1980-12-31", "ndx_first_date_max": "1986-12-31",
                      "rut_first_date_max": "1990-12-31", "min_oos_weeks": 500, "max_missing_share_oos": 0.10,
                      "pit_replay_dates": ["2016-06-03", "2020-03-20", "2022-10-14", "2025-11-21"],
                      "required_sources": ["V:CPILFESL", "V:PCEPILFE", "V:PAYEMS", "V:ICNSA", "V:GACDFNA066MNFRBPHI",
                                           "V:SAHMREALTIME", "BAA10Y", "DFF", "DFII10", "DGS10", "VIXCLS", "VXVCLS",
                                           "SPX", "NDX", "RUT", "CFTC", "SHILLER"]},
    "pillar": {"P1_is_ic_spx_min": 0.05, "P2_oos_ic_mean_min": 0.05, "P2_oos_ic_each_min": 0.00,
               "P3_oos_hit_spread_top_minus_bottom_quintile_min_pp": 5.0,
               "P4_oos_dd_spread_bottom_minus_top_quintile_max_pp": -1.0,
               "P5_oos_marginal_ic_mean_min_exclusive": 0.00,
               "P6_oos_worst_decile_share_below_is_median_min_pct": 60.0,
               "pass_rule": "P1 and P2 and P5 and (P3 or P4 or P6)"},
    "composite": {"C1_is_ic_spx_min": 0.05, "C2_oos_ic_mean_min": 0.05, "C2_oos_ic_each_min": 0.00,
                  "C3_oos_hit_spread_riskon_minus_riskoff_min_pp": 5.0, "C3_C4_min_weeks_per_pool": 26,
                  "C4_oos_dd_spread_riskoff_minus_riskon_max_pp": -2.0,
                  "C5_sharpe_minus_same_exposure_mean_min": 0.00, "C5_sharpe_minus_same_exposure_each_min": -0.03,
                  "C6_maxdd_better_than_buyhold_min_pp": 2.0, "C6_sharpe_minus_buyhold_min": -0.05,
                  "C7_sharpe_minus_200dma_rule_min": -0.05,
                  "C8_maxdd_better_than_same_exposure_min_pp": 1.0,
                  "C9_deep_underwater_share_minus_same_exposure_max_pp": 0.0,
                  "C10_worst_decile_capture_minus_same_exposure_max": -0.05,
                  "pass_rule": "C1 and C2 and C3 and C5 and at least 4 of (C4, C6, C7, C8, C9, C10)"},
    "valuation_context": {"V1_ic_ey_fwd10y_real_min": 0.30, "V2_ic_ey_fwd5y_real_min": 0.20,
                          "sample": "monthly 1881 onward; only windows ending on or before 2014-12-31",
                          "rule": "context reading labelled credible only if V1 and V2 pass; never enters the timing score"},
    "rules": {"test_rule": "equity 50 / 62.5 / 75 / 87.5 / 100% by action stance (0-4): same 50-100% range as the 200-day benchmark; "
                           "tests C5-C10 use it. The live tilt (0.80 +/- 15 pts) is a scaled-down sizing of the same signal",
              "dma_benchmark": "100% above 200-day average, 50% below",
              "same_exposure": "constant mix at the rule's average equity weight",
              "lag": "decide at Friday close, trade next Friday close", "cost_bp": 5.0, "cash": "effective fed funds (DFF)",
              "worst_decile": "worst 10% of 52-week index windows starting in OOS; capture = mean rule return / mean index return",
              "deep_underwater": "share of OOS weeks with the equity curve more than 10% below its prior peak"},
    "decision": {"composite_pass": "regime tilt enabled", "composite_fail": "tilt = 0 (score is monitor-only)",
                 "no_pillar_selected": "tilt = 0 regardless of tests",
                 "pillar_fail_in_selected_set": "flagged untrusted; set unchanged until the next annual version",
                 "pillar_pass_outside_selected_set": "candidate for next annual version; never added mid-year",
                 "preconditions_fail": "run INVALID: fix data and rerun; no decision is frozen"},
}
GATE_SHA256 = "ecc5dff5837f32a7836d8cb25d21c47dc0994eeb0f7e6b69775656a51e415b3e"


def gate_hash():
    return hashlib.sha256(json.dumps(GATE, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# ------------------------------------------------------------------------------------------------
# Downloads
# ------------------------------------------------------------------------------------------------
def http_get(url, timeout=120):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def fred_observations(sid, key, vintages):
    """FRED/ALFRED observations via the official API, paged (no silent truncation)."""
    params = {"series_id": sid, "api_key": key, "file_type": "json", "limit": 100000, "offset": 0}
    if vintages:
        params.update(realtime_start="1776-07-04", realtime_end="9999-12-31", output_type=1)
    rows, total = [], None
    while True:
        js = json.loads(http_get("https://api.stlouisfed.org/fred/series/observations?" + urllib.parse.urlencode(params)))
        obs = js.get("observations", [])
        total = js.get("count", total)
        rows += obs
        if len(obs) < params["limit"]:
            break
        params["offset"] += params["limit"]
        time.sleep(0.6)
    if total is not None and len(rows) != int(total):
        raise RuntimeError(f"{sid}: got {len(rows)} rows, API reports {total}")
    df = pd.DataFrame(rows)
    df["value"] = pd.to_numeric(df["value"].replace(".", np.nan), errors="coerce")
    df["date"] = pd.to_datetime(df["date"])
    if vintages:
        df["realtime_start"] = pd.to_datetime(df["realtime_start"])
        return df[["realtime_start", "date", "value"]].dropna()
    return df.set_index("date")["value"].dropna().astype(float).sort_index()


def fred_csv(sid):
    df = pd.read_csv(io.BytesIO(http_get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}")))
    return pd.Series(pd.to_numeric(df.iloc[:, 1], errors="coerce").values, index=pd.to_datetime(df.iloc[:, 0])).dropna().sort_index()


def drop_partial_bar(c):
    """Drop today's bar if the US cash session has not closed (16:30 New York): no intraday prices."""
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001
        return c
    if len(c) and c.index[-1].date() == now.date() and (now.hour, now.minute) < (16, 30):
        return c.iloc[:-1]
    return c


def yahoo_close(ticker):
    import yfinance as yf
    df = yf.download(ticker, start="1927-01-01", progress=False, auto_adjust=False)
    c = df["Close"]
    c = c.iloc[:, 0] if isinstance(c, pd.DataFrame) else c
    c.index = pd.to_datetime(c.index).tz_localize(None)
    return drop_partial_bar(c.dropna().astype(float))


def cftc_sp500():
    """CFTC legacy futures-only COT: S&P 500 big (138741, x5 E-mini equivalents) + E-mini (13874A).
    Non-commercial (large speculator) net position as % of open interest, by report (Tuesday) date."""
    files = ["deacot1986_2016.zip"] + [f"deacot{y}.zip" for y in range(2017, datetime.today().year + 1)]
    frames = []
    for f in files:
        try:
            z = zipfile.ZipFile(io.BytesIO(http_get(f"https://www.cftc.gov/files/dea/history/{f}")))
            frames.append(pd.read_csv(z.open(z.namelist()[0]), low_memory=False, dtype=str))
        except Exception as e:  # noqa: BLE001
            print(f"  ! CFTC {f}: {str(e)[:60]}")
    if not frames:
        raise RuntimeError("no CFTC files")
    df = pd.concat(frames, ignore_index=True)
    cols = {c.strip().lower(): c for c in df.columns}

    def pick(*names):
        for n in names:
            if n in cols:
                return cols[n]
        raise KeyError(names)
    code = pick("cftc contract market code")
    date = pick("as of date in form yyyy-mm-dd")
    oi = pick("open interest (all)")
    lng = pick("noncommercial positions-long (all)")
    sht = pick("noncommercial positions-short (all)")
    df[code] = df[code].astype(str).str.strip()
    df = df[df[code].isin(["138741", "13874A"])].copy()
    mult = np.where(df[code] == "138741", 5.0, 1.0)
    num = lambda c: pd.to_numeric(df[c].astype(str).str.replace(",", ""), errors="coerce")  # noqa: E731
    df["oi"], df["net"] = num(oi) * mult, (num(lng) - num(sht)) * mult
    g = df.groupby(pd.to_datetime(df[date]))[["oi", "net"]].sum()
    return (100 * g["net"] / g["oi"]).replace([np.inf, -np.inf], np.nan).dropna().sort_index()


def load_shiller():
    sp = pd.read_csv(io.BytesIO(http_get("https://raw.githubusercontent.com/datasets/s-and-p-500/main/data/data.csv")),
                     parse_dates=["Date"]).set_index("Date").sort_index()
    return sp[["SP500", "Dividend", "Earnings", "Consumer Price Index", "Long Interest Rate", "PE10"]]


def cached(jobs, cache_dir, refresh):
    os.makedirs(cache_dir, exist_ok=True)
    raw = {}
    for k, (kind, fn) in jobs.items():
        cp = os.path.join(cache_dir, k.replace(":", "_") + ".pkl")
        fresh = os.path.exists(cp) and time.time() - os.path.getmtime(cp) < CACHE_HOURS[kind] * 3600
        try:
            if fresh and not refresh:
                raw[k] = pd.read_pickle(cp)
            else:
                raw[k] = fn()
                if len(raw[k]) == 0:
                    raise RuntimeError("empty download")
                pd.to_pickle(raw[k], cp)
            print(f"  + {k:<26} {len(raw[k]):>8} rows")
        except Exception as e:  # noqa: BLE001
            if os.path.exists(cp):
                raw[k] = pd.read_pickle(cp)
                print(f"  ~ {k:<26} refresh failed ({str(e)[:60]}); using cache from "
                      f"{datetime.fromtimestamp(os.path.getmtime(cp)):%Y-%m-%d %H:%M}")
            else:
                print(f"  ! {k:<26} failed: {str(e)[:90]}")
    for k in INDICES:
        if k in raw:
            raw[k] = drop_partial_bar(raw[k])
    return raw


def load_full(key, data_dir, refresh):
    cache_dir = os.path.join(data_dir, "cache")
    if key:
        print("FRED: official API with full ALFRED vintages")
        jobs = {s: ("macro", lambda s=s: fred_observations(s, key, False)) for s in FRED_DAILY}
        jobs.update({f"V:{s}": ("macro", lambda s=s: fred_observations(s, key, True)) for s in VINTAGE_SERIES})
    else:
        print("FRED: NO API KEY -> latest revised values with fallback lags. Fine for a look, NEVER valid for validation.")
        jobs = {s: ("macro", lambda s=s: fred_csv(s)) for s in FRED_DAILY}

        def latest_as_vintage(s):
            x = fred_csv(s)
            return pd.DataFrame({"realtime_start": pd.Timestamp("2262-01-01"), "date": x.index, "value": x.values})
        jobs.update({f"V:{s}": ("macro", lambda s=s: latest_as_vintage(s)) for s in VINTAGE_SERIES})
    jobs.update({k: ("price", lambda t=t: yahoo_close(t)) for k, t in INDICES.items()})
    jobs.update({"CFTC": ("slow", cftc_sp500), "SHILLER": ("slow", load_shiller)})
    raw = cached(jobs, cache_dir, refresh)
    aaii = os.path.join(data_dir, "user", "aaii.csv")
    if os.path.exists(aaii):
        raw["AAII"] = pd.read_csv(aaii, parse_dates=["date"]).set_index("date").sort_index()[["bull", "bear"]].astype(float)
        print(f"  + {'AAII (your CSV)':<26} {len(raw['AAII']):>8} rows")
    return raw


def load_demo(seed=7, signal=0.0):
    """Synthetic data with the same shapes as the real sources. `signal` plants a link from core inflation to future
    index returns (calibration of the gate's power only)."""
    rng = np.random.default_rng(seed)
    today = pd.Timestamp(datetime.today().date())
    d = pd.bdate_range("1960-01-01", today)
    m = pd.date_range("1955-01-01", today, freq="MS")
    w = pd.date_range("1967-01-07", today, freq="W-SAT")

    def ou(idx, mu, sd, k=0.01):
        x = np.empty(len(idx)); x[0] = mu
        e = rng.standard_normal(len(idx))
        for i in range(1, len(idx)):
            x[i] = x[i - 1] + k * (mu - x[i - 1]) + sd * e[i]
        return pd.Series(x, index=idx)

    def walk(idx, mu, sd, s0):
        return pd.Series(s0 * np.exp(np.cumsum(mu + sd * rng.standard_normal(len(idx)))), index=idx)

    def vint(s, freq, lag, first):
        rel = s.index + (pd.offsets.MonthEnd(0) if freq == "M" else pd.Timedelta(0)) + pd.Timedelta(days=lag)
        df = pd.concat([pd.DataFrame({"realtime_start": rel, "date": s.index, "value": s.values * (1 + 0.002 * rng.standard_normal(len(s)))}),
                        pd.DataFrame({"realtime_start": rel + pd.Timedelta(days=35), "date": s.index, "value": s.values})])
        df.loc[df["realtime_start"] < pd.Timestamp(first), "realtime_start"] = pd.Timestamp(first)
        return df[df["realtime_start"] <= today]

    core = pd.Series(30 * np.exp(np.cumsum(0.003 + 0.0012 * np.sin(np.arange(len(m[m >= "1957-01-01"])) / 40)
                                           + 0.002 * rng.standard_normal(len(m[m >= "1957-01-01"])))), index=m[m >= "1957-01-01"])
    infl = core / core.shift(12) - 1
    z = (-(infl - infl.mean()) / infl.std()).fillna(0)
    z.index = z.index + pd.offsets.MonthEnd(0) + pd.Timedelta(days=45)
    zd = z.reindex(z.index.union(d)).ffill().reindex(d).fillna(0)

    def equity(idx, mu, sd, s0):
        drift = mu + signal * sd * zd.reindex(idx).values
        return pd.Series(s0 * np.exp(np.cumsum(drift + sd * rng.standard_normal(len(idx)))), index=idx)

    vix = ou(d[d >= "1990-01-02"], 19, 1.2, 0.03).clip(lower=9)
    vxv_idx = d[d >= "2007-12-04"]
    shil_idx = pd.date_range("1871-01-01", today, freq="MS")
    sp = walk(shil_idx, 0.004, 0.04, 4)
    shiller = pd.DataFrame({"SP500": sp, "Dividend": sp * 0.03, "Earnings": sp / 15,
                            "Consumer Price Index": walk(shil_idx, 0.002, 0.004, 12),
                            "Long Interest Rate": ou(shil_idx, 4.5, 0.15, 0.02).clip(lower=0.5),
                            "PE10": ou(shil_idx, 17, 0.8, 0.02).clip(lower=5)})
    return {"BAA10Y": ou(d[d >= "1986-01-02"], 2.3, 0.03), "DFF": ou(d, 4, 0.04), "DFII10": ou(d[d >= "2003-01-02"], 1.5, 0.04),
            "DGS10": ou(d[d >= "1962-01-02"], 5, 0.05), "VIXCLS": vix,
            "VXVCLS": (vix.reindex(vxv_idx) * 1.08 + rng.normal(0, 0.8, len(vxv_idx))).clip(lower=10),
            "V:GACDFNA066MNFRBPHI": vint(ou(m[m >= "1968-05-01"], 5, 8, 0.3), "M", -10, "2015-04-16"),
            "V:SAHMREALTIME": vint(ou(m[m >= "1959-12-01"], 0.2, 0.08, 0.15), "M", 6, "2019-06-07"),
            "V:CPILFESL": vint(core, "M", 13, "1990-01-01"),
            "V:PCEPILFE": vint(walk(m[m >= "1959-01-01"], 0.0027, 0.0015, 20), "M", 28, "2000-08-01"),
            "V:PAYEMS": vint(walk(m, 0.0012, 0.002, 50000), "M", 6, "1955-05-06"),
            "V:ICNSA": vint(walk(w, 0, 0.03, 300000), "W", 5, "2009-01-01"),
            "SPX": equity(d, 0.0003, 0.010, 60), "NDX": equity(d[d >= "1985-10-01"], 0.0005, 0.015, 100),
            "RUT": equity(d[d >= "1987-09-10"], 0.0003, 0.013, 120),
            "CFTC": ou(pd.date_range("1986-01-07", today, freq="W-TUE"), 2, 0.8, 0.05), "SHILLER": shiller}


def truncate(raw, asof):
    """Keep only what was public on `asof`: vintages by realtime_start (first vintage kept for earlier periods),
    everything else by date."""
    out = {}
    for k, x in raw.items():
        if isinstance(x, pd.DataFrame) and "realtime_start" in x:
            r0 = x["realtime_start"].min()
            out[k] = x[(x["realtime_start"] <= asof) | ((x["realtime_start"] == r0) & (x["date"] <= asof))]
        else:
            out[k] = x[x.index <= asof]
    return out


# ------------------------------------------------------------------------------------------------
# Point in time: index every value by the date it became public
# ------------------------------------------------------------------------------------------------
def shift_dates(s, *offsets):
    out = s.dropna().copy()
    idx = out.index
    for off in offsets:
        idx = idx + off
    out.index = idx
    return out[~out.index.duplicated(keep="last")]


def from_vintages(df, f, freq, lag_days, end):
    if df is None or df.empty:
        return pd.Series(dtype=float)
    df = df.sort_values(["realtime_start", "date"])
    r0 = df["realtime_start"].iloc[0]
    out = {}
    first = df[df["realtime_start"] == r0]
    d0 = dict(zip(first["date"], first["value"]))
    for dt in sorted(d0):
        av = (dt + pd.offsets.MonthEnd(0) if freq == "M" else dt) + pd.Timedelta(days=lag_days)
        if av < r0:
            v = f(d0, dt)
            if v is not None and np.isfinite(v):
                out[av] = v
    cur, keys = {}, []
    for r, g in df.groupby("realtime_start", sort=True):
        if r > end:
            break
        for dt, v in zip(g["date"], g["value"]):
            if dt not in cur:
                bisect.insort(keys, dt)
            cur[dt] = v
        v = f(cur, keys[-1])
        if v is not None and np.isfinite(v):
            out[r] = v
    return pd.Series(out, dtype=float).sort_index()


def f_last(d, t):
    return d.get(t)


def f_avg3(d, t):
    v = [d.get(t - pd.DateOffset(months=i)) for i in range(3)]
    return None if any(x is None for x in v) else float(np.mean(v))


def f_ann3m(d, t):
    a, b = d.get(t), d.get(t - pd.DateOffset(months=3))
    return None if a is None or b is None or b <= 0 else ((a / b) ** 4 - 1) * 100


def f_yoy(d, t):
    a, b = d.get(t), d.get(t - pd.DateOffset(months=12))
    return None if a is None or b is None or b <= 0 else (a / b - 1) * 100


def f_chg3m(d, t):
    a, b = d.get(t), d.get(t - pd.DateOffset(months=3))
    return None if a is None or b is None else (a - b) / 3


def f_claims(d, t):
    now = [d.get(t - pd.Timedelta(weeks=i)) for i in range(4)]
    ago = [d.get(t - pd.Timedelta(weeks=52 + i)) for i in range(4)]
    return None if any(v is None for v in now + ago) or sum(ago) <= 0 else (sum(now) / sum(ago) - 1) * 100


def anchor_score(x, anchors):
    xs, ys = [a[0] for a in anchors], [a[1] for a in anchors]
    return pd.Series(np.interp(x.values, xs, ys), index=x.index).where(x.notna())


def technical_features(c):
    c = c[~c.index.duplicated()].sort_index()
    sma50, sma200 = c.rolling(50).mean(), c.rolling(200).mean()
    hi = c.rolling(252, min_periods=200).max()
    return pd.DataFrame({"T1": (c / sma50 - 1) * 100, "T2": (c / sma200 - 1) * 100,
                         "T3": (sma50 > sma200).astype(float).where(sma200.notna()),
                         "T4": (c.shift(21) / c.shift(252) - 1) * 100, "T5": (c / hi - 1) * 100})


def build_inputs(raw, end):
    """Values (dated when public), anchor scores (dated when public), rule inputs, per-index technical features."""
    vals, asc, aux, bd = {}, {}, {}, pd.offsets.BDay(1)
    spec = {"B1": ("CPILFESL", f_ann3m), "B2": ("PCEPILFE", f_yoy), "C1": ("GACDFNA066MNFRBPHI", f_avg3),
            "C2": ("PAYEMS", f_chg3m), "C3": ("ICNSA", f_claims), "C4": ("SAHMREALTIME", f_last)}
    for mid, (sid, f) in spec.items():
        if f"V:{sid}" in raw:
            freq, lag = VINTAGE_SERIES[sid]
            vals[mid] = from_vintages(raw[f"V:{sid}"], f, freq, lag, end)
    if "BAA10Y" in raw:
        vals["E1"] = shift_dates(raw["BAA10Y"], bd)
        vals["E2"] = shift_dates((raw["BAA10Y"] - raw["BAA10Y"].shift(63)) * 100, bd)
    if "DFII10" in raw:
        vals["R1"] = shift_dates(raw["DFII10"], bd)
        vals["R2"] = shift_dates((raw["DFII10"] - raw["DFII10"].shift(63)) * 100, bd)
    feats = {k: technical_features(raw[k]) for k in INDICES if k in raw}
    for tid in ("T1", "T2", "T3", "T4", "T5"):
        if feats:
            sc = pd.DataFrame({k: anchor_score(f[tid], META[tid]["anchors"]) for k, f in feats.items()}).mean(axis=1)
            asc[tid] = sc.dropna()
            vals[tid] = (feats["SPX"][tid] if "SPX" in feats else next(iter(feats.values()))[tid]).dropna()
    if "VIXCLS" in raw and "VXVCLS" in raw:
        ratio = (raw["VIXCLS"] / raw["VXVCLS"]).dropna()
        vals["T6"] = shift_dates(ratio, bd)
        asc["T6"] = shift_dates(anchor_score(ratio, META["T6"]["anchors"]), bd)
    if "CFTC" in raw:
        vals["G1"] = shift_dates(raw["CFTC"], pd.Timedelta(days=3))          # Tuesday positions, released Friday
    if "AAII" in raw:
        a = raw["AAII"]
        vals["G2"] = shift_dates((a["bull"] - a["bear"]).rolling(4).mean(), pd.Timedelta(days=1))
    if "SPX" in feats:
        aux["SPX_below_200"] = (feats["SPX"]["T2"] < 0).astype(float).where(feats["SPX"]["T2"].notna())
    if "DGS10" in raw:
        aux["DGS10_chg"] = shift_dates((raw["DGS10"] - raw["DGS10"].shift(63)) * 100, bd)
    clean = lambda dct: {k: v[v.index <= end].dropna().sort_index() for k, v in dct.items() if len(v.dropna())}  # noqa: E731
    return clean(vals), clean(asc), clean(aux), feats


# ------------------------------------------------------------------------------------------------
# Setup
# ------------------------------------------------------------------------------------------------
def on_calendar(s, cal, max_age_days):
    left = pd.DataFrame({"t": cal.astype("datetime64[ns]")})
    right = pd.DataFrame({"t": s.index.astype("datetime64[ns]"), "v": s.values})
    m = pd.merge_asof(left, right, on="t", direction="backward", tolerance=pd.Timedelta(days=max_age_days))
    return pd.Series(m["v"].values, index=cal)


def setup(raw, end, name="full"):
    cal = pd.date_range("1975-01-03", end, freq="W-FRI")
    vals, asc, aux, feats = build_inputs(raw, end)
    px, trend, tech = {}, {}, {}
    for k in INDICES:
        if k in raw:
            c = raw[k][~raw[k].index.duplicated()].sort_index()
            c = c[c.index <= end]
            px[k] = on_calendar(c, cal, 10)
            f = feats[k][feats[k].index <= end]
            trend[k] = on_calendar(f["T2"], cal, 10).gt(0).astype(float).where(on_calendar(f["T2"], cal, 10).notna())
            for col in f.columns:
                tech[f"{k}_{col}"] = on_calendar(f[col], cal, 10)
    aux_cal = {k: on_calendar(v, cal, 10) for k, v in aux.items()}
    cash = (on_calendar(raw["DFF"][raw["DFF"].index <= end], cal, 10) / 100 / 52).fillna(0) if "DFF" in raw else pd.Series(0.0, index=cal)
    return dict(name=name, vals=vals, asc=asc, aux=aux_cal, cal=cal, end=end, window=(520, 260), px=px, trend=trend,
                tech=pd.DataFrame(tech, index=cal), cash=cash, ppy=52, horizons={"1m": 4, "3m": 13, "6m": 26, "12m": 52},
                chg=13, raw_first={k: raw[k].index.min() for k in px}, raw=raw)


# ------------------------------------------------------------------------------------------------
# Scoring
# ------------------------------------------------------------------------------------------------
def trailing_pct(x, window, minp):
    v = x.values.astype(float)
    out = np.full(len(v), np.nan)
    for i in np.flatnonzero(~np.isnan(v)):
        w = v[max(0, i - window + 1): i + 1]
        w = w[~np.isnan(w)]
        if len(w) >= minp:
            out[i] = ((w < v[i]).sum() + 0.5 * (w == v[i]).sum()) / len(w)
    return pd.Series(out, index=x.index)


def shape(p, kind):
    p = np.asarray(p, float)
    if kind == "up":
        return 10 * p
    if kind == "down":
        return 10 * (1 - p)
    if kind == "overheat":
        return np.where(p <= 0.8, 10 * p, 8 - 15 * (p - 0.8))
    if kind == "tails_contra":     # neutral between 20th and 80th percentile; contrarian beyond
        return np.where(p >= 0.8, 5 - 25 * (p - 0.8), np.where(p <= 0.2, 5 + 25 * (0.2 - p), 5.0))
    if kind == "tails_cont":       # neutral between 20th and 80th percentile; continuation beyond
        return np.where(p >= 0.8, 5 + 25 * (p - 0.8), np.where(p <= 0.2, 5 - 25 * (0.2 - p), 5.0))
    raise ValueError(kind)


def metric_table(S):
    cal, vals, scores = S["cal"], {}, {}
    for m in METRICS:
        i = m["id"]
        if i not in S["vals"]:
            continue
        x = on_calendar(S["vals"][i], cal, m["stale"])
        vals[i] = x
        if m["kind"] == "pct":
            scores[i] = pd.Series(shape(trailing_pct(x, *S["window"]), m["shape"]), index=cal)
        else:
            scores[i] = on_calendar(S["asc"][i], cal, m["stale"])
    if "DGS10_chg" in S["aux"]:
        S["dgs10_pct"] = trailing_pct(S["aux"]["DGS10_chg"], *S["window"])
    return pd.DataFrame(vals, index=cal), pd.DataFrame(scores, index=cal)


def compose(S, scores, drop=(), momentum=False):
    cal = S["cal"]
    meta = [m for m in METRICS if m["id"] in scores and m["pillar"] not in drop]
    pillars = list(dict.fromkeys(m["pillar"] for m in meta))
    nan = pd.Series(np.nan, index=cal)
    if not pillars:
        return {"comp": nan, "base": nan, "pil": pd.DataFrame(index=cal), "cov": nan, "mom": nan}
    pil, cov = {}, pd.Series(0.0, index=cal)
    for p in pillars:
        ms = [m for m in meta if m["pillar"] == p]
        W = np.array([m["w"] for m in ms], float)
        X = scores[[m["id"] for m in ms]].values
        lw = (~np.isnan(X)) * W
        pil[p] = np.where(lw.sum(1) > 0, np.nansum(np.nan_to_num(X) * W, 1) / np.where(lw.sum(1) > 0, lw.sum(1), 1), np.nan)
        cov = cov + lw.sum(1) / W.sum() / len(pillars)
    pil = pd.DataFrame(pil, index=cal)
    base = pil.mean(axis=1).where(cov >= MIN_COVERAGE)
    mom = pd.Series(shape(trailing_pct(base.diff(S["chg"]), *S["window"]), "up"), index=cal)
    if momentum:
        num = pil.sum(axis=1, min_count=1) + MOMENTUM_WEIGHT * mom.fillna(0)
        den = pil.notna().sum(axis=1) + MOMENTUM_WEIGHT * mom.notna()
        comp = (num / den).where(cov >= MIN_COVERAGE)
    else:
        comp = base
    return {"comp": comp.round(2), "base": base.round(2), "pil": pil, "cov": cov, "mom": mom}


def band_of(v):
    return int(np.searchsorted(BAND_EDGES, v, side="right"))


def bands(score):
    out, b = [], None
    for v in score.values:
        if np.isnan(v):
            out.append(np.nan)
            continue
        if b is None:
            b = band_of(v)
        else:
            up, dn = band_of(v - HYSTERESIS), band_of(v + HYSTERESIS)
            b = up if up > b else (dn if dn < b else b)
        out.append(b)
    return pd.Series(out, index=score.index, dtype=float)


def stance_name(b):
    return BAND_NAMES[int(b)] if pd.notna(b) else ""


def override_flags(S, scores):
    cal, f = S["cal"], {}
    if "E2" in scores and "SPX_below_200" in S["aux"]:
        e2, tr = scores["E2"], S["aux"]["SPX_below_200"]
        f["O1"] = ((e2 <= 2.0) & (tr == 1)).astype(float).where(e2.notna() & tr.notna())
    if "B1" in scores and "dgs10_pct" in S:
        b1, dp = scores["B1"], S["dgs10_pct"]
        f["O2"] = ((b1 <= 2.0) & (dp >= 0.8)).astype(float).where(b1.notna() & dp.notna())
    return pd.DataFrame(f, index=cal)


def apply_caps(band, flags, kept):
    b = band.copy()
    for o in kept:
        if o in flags:
            b = b.where(~(flags[o] == 1), np.minimum(b, OVERRIDES[o]["cap"]))
    return b


# ------------------------------------------------------------------------------------------------
# Backtest helpers
# ------------------------------------------------------------------------------------------------
def in_period(idx, period):
    a, b = PERIODS[period]
    return (idx >= pd.Timestamp(a)) & (idx <= pd.Timestamp(b))


def forward(S, k, h):
    px = S["px"][k]
    a, n = px.values, len(px)
    ret, dd = np.full(n, np.nan), np.full(n, np.nan)
    for i in range(n - h):
        if np.isfinite(a[i]) and np.isfinite(a[i + h]):
            w = a[i:i + h + 1]
            ret[i], dd[i] = (w[-1] / w[0] - 1) * 100, (w / np.maximum.accumulate(w) - 1).min() * 100
    end = pd.Series(S["cal"], index=S["cal"]).shift(-h)
    return pd.DataFrame({"ret": ret, "dd": dd, "end": end.values}, index=S["cal"])


def usable(fwd, period):
    a, b = PERIODS[period]
    return in_period(fwd.index, period) & (fwd["end"] <= pd.Timestamp(b)) & fwd["ret"].notna()


def rank_ic(x, y, overlap):
    d = pd.concat([x, y], axis=1).dropna()
    n = len(d)
    if n < 30:
        return np.nan, np.nan, n
    rx, ry = d.iloc[:, 0].rank().values, d.iloc[:, 1].rank().values
    if rx.std() == 0 or ry.std() == 0:
        return np.nan, np.nan, n
    rx, ry = (rx - rx.mean()) / rx.std(), (ry - ry.mean()) / ry.std()
    beta = (rx * ry).sum() / (rx * rx).sum()
    u = rx * (ry - beta * rx)
    s2 = (u * u).sum()
    for l in range(1, min(overlap, n - 1) + 1):
        s2 += 2 * (1 - l / (overlap + 1)) * (u[l:] * u[:-l]).sum()
    se = np.sqrt(max(s2, 1e-12)) / (rx * rx).sum()
    return beta, beta / se, n


def finite_mean(xs):
    xs = [x for x in xs if x is not None and np.isfinite(x)]
    return float(np.mean(xs)) if xs else np.nan


def ic_of(S, sig, fwds, k, period, hz="12m"):
    m = usable(fwds[k][hz], period) & sig.notna()
    return rank_ic(sig[m], fwds[k][hz].loc[m, "ret"], S["horizons"][hz])[0]


def ic_rows(S, sig, fwds, name):
    rows = []
    for k in S["px"]:
        for hz, h in S["horizons"].items():
            for per in PERIODS:
                m = usable(fwds[k][hz], per) & sig.notna()
                ic, t, n = rank_ic(sig[m], fwds[k][hz].loc[m, "ret"], h)
                rows.append({"signal": name, "index": k, "horizon": hz, "period": per, "IC": ic, "t_NW": t, "weeks": n})
    return rows


def bucket_rows(S, labels, names, fwds, kind):
    rows = []
    for k in S["px"]:
        for hz in S["horizons"]:
            for per in PERIODS:
                m = usable(fwds[k][hz], per)
                for b, nm in names.items():
                    sel = m & (labels == b)
                    r, d = fwds[k][hz].loc[sel, "ret"], fwds[k][hz].loc[sel, "dd"]
                    rows.append({"buckets": kind, "index": k, "horizon": hz, "period": per, "bucket": nm, "weeks": int(sel.sum()),
                                 "mean_ret_pct": r.mean(), "median_ret_pct": r.median(),
                                 "hit_rate_pct": 100 * (r > 0).mean() if len(r) else np.nan,
                                 "mean_fwd_maxdd_pct": d.mean(), "worst_fwd_maxdd_pct": d.min()})
    return rows


def rule_returns(w, px, cash, cost_bp):
    r = px / px.shift(1) - 1
    held = w.shift(2)                     # decided at close t, traded at close t+1, earns from t+1 to t+2
    turn = w.diff().abs().shift(1).fillna(0)
    return pd.DataFrame({"ret": held * r + (1 - held) * cash - turn * cost_bp / 1e4, "held": held, "cash": cash, "turn": turn})


def perf(df, ppy):
    df = df.dropna(subset=["ret", "held"])
    if len(df) < 2 * ppy:
        return {}
    r, yrs = df["ret"], len(df) / ppy
    eq = (1 + r).cumprod()
    under = eq < eq.cummax() * (1 - 1e-12)
    spells = (under != under.shift()).cumsum()[under]
    return {"CAGR_pct": 100 * (eq.iloc[-1] ** (1 / yrs) - 1), "vol_pct": 100 * r.std() * np.sqrt(ppy),
            "Sharpe": (r - df["cash"]).mean() / r.std() * np.sqrt(ppy), "maxDD_pct": 100 * (eq / eq.cummax() - 1).min(),
            "underwater_pct": 100 * under.mean(), "longest_underwater_weeks": int(spells.value_counts().max()) if len(spells) else 0,
            "deep_underwater_pct": 100 * ((eq / eq.cummax() - 1) < -0.10).mean(),
            "avg_equity_pct": 100 * df["held"].mean(), "turnover_per_yr": df["turn"].sum() / yrs,
            "start": str(df.index[0].date()), "end": str(df.index[-1].date())}


def rule_frame(S, w, k, period, cost, start):
    d = rule_returns(w, S["px"][k], S["cash"], cost)
    return d[in_period(d.index, period) & (d.index >= start)]


def worst_decile_capture(S, k, rule_df, fwd12):
    """Mean rule return / mean index return over the worst 10% of 52-week index windows starting in OOS."""
    m = usable(fwd12, "OOS")
    if m.sum() < 50:
        return np.nan
    cut = fwd12.loc[m, "ret"].quantile(0.10)
    starts = fwd12.index[m & (fwd12["ret"] <= cut)]
    eq = (1 + rule_df["ret"].fillna(0)).cumprod()
    pos = {t: i for i, t in enumerate(S["cal"])}
    eqf = eq.reindex(S["cal"])
    rr, ir = [], []
    for t in starts:
        i = pos[t]
        if i + 52 < len(S["cal"]) and np.isfinite(eqf.iloc[i]) and np.isfinite(eqf.iloc[i + 52]):
            rr.append((eqf.iloc[i + 52] / eqf.iloc[i] - 1) * 100)
            ir.append(fwd12.at[t, "ret"])
    return float(np.mean(rr) / np.mean(ir)) if rr and np.mean(ir) != 0 else np.nan


def rule_weights(S, action, k, base):
    tilt = action.map(TILT).fillna(0.0)
    above = (S["trend"][k] == 1).astype(float)
    return {"Constant strategic weight": pd.Series(base, index=S["cal"]),
            "Regime rule (tilt by action stance)": (base + tilt).clip(0, 1),
            "Test rule (50-100% by action stance)": action.map(TEST_RULE).fillna(0.75),
            "200-day rule (100/50)": (0.5 + 0.5 * above).where(S["trend"][k].notna(), 1.0),
            "Buy and hold 100%": pd.Series(1.0, index=S["cal"])}


def rules_rows(S, core, base):
    rows, start = [], core["action"].first_valid_index()
    for k in S["px"]:
        W = rule_weights(S, core["action"], k, base)
        W["Regime rule without overrides"] = (base + core["band"].map(TILT).fillna(0.0)).clip(0, 1)
        for per in PERIODS:
            res = {nm: perf(rule_frame(S, w, k, per, 0 if nm.startswith(("Constant", "Buy")) else COST_BP, start), S["ppy"])
                   for nm, w in W.items()}
            for nm in ("Regime rule (tilt by action stance)", "Test rule (50-100% by action stance)"):
                r = res.get(nm)
                if r:
                    res[f"Constant at the same average exposure as: {nm}"] = perf(
                        rule_frame(S, pd.Series(r["avg_equity_pct"] / 100, index=S["cal"]), k, per, 0, start), S["ppy"])
            rows += [{"index": k, "period": per, "rule": nm, **p} for nm, p in res.items() if p]
    return rows


# ------------------------------------------------------------------------------------------------
# Selection (in-sample only) and core build
# ------------------------------------------------------------------------------------------------
def selection(S, scores, fwds):
    idx = [k for k in GATE_INDICES if k in S["px"]]
    mean_ic = lambda sig, per: finite_mean([ic_of(S, sig, fwds, k, per) for k in idx])  # noqa: E731
    pillars = list(dict.fromkeys(m["pillar"] for m in METRICS if m["id"] in scores))
    full = compose(S, scores)["base"]
    rows, drop = [], []

    def decide(added):
        dec = {q: v for q, v in added.items() if q in SELECTION_PERIODS}
        return "IS" in dec and all(v > 0 for v in dec.values())
    for p in pillars:
        wo = compose(S, scores, drop=(p,))["base"]
        added = {}
        for per in PERIODS:
            a, b = mean_ic(full, per), mean_ic(wo, per)
            if np.isfinite(a) and np.isfinite(b):
                added[per] = a - b
        keep = decide(added) if len(pillars) > 1 else True
        rows.append({"component": f"Pillar: {p}", **{f"IC added {q}{'' if q in SELECTION_PERIODS else ' (info only)'}": round(v, 3)
                                                    for q, v in added.items()}, "decision": "selected" if keep else "not selected"})
        if not keep:
            drop.append(p)
    none_selected = len(drop) == len(pillars)
    if none_selected:
        drop = []
    b0 = compose(S, scores, drop=tuple(drop))["comp"]
    b1 = compose(S, scores, drop=tuple(drop), momentum=True)["comp"]
    added = {}
    for per in PERIODS:
        a, b = mean_ic(b1, per), mean_ic(b0, per)
        if np.isfinite(a) and np.isfinite(b):
            added[per] = a - b
    keep_m = decide(added)
    rows.append({"component": "Score momentum (13-week change, weight 0.5)",
                 **{f"IC added {q}{'' if q in SELECTION_PERIODS else ' (info only)'}": round(v, 3) for q, v in added.items()},
                 "decision": "selected" if keep_m else "not selected"})
    comp = compose(S, scores, drop=tuple(drop), momentum=keep_m)["comp"]
    flags = override_flags(S, scores)
    f12 = fwds["SPX"]["12m"]
    insample = (usable(f12, "Pre") | usable(f12, "IS")) & comp.notna()
    K, kept_o = GATE["selection"], []
    for o in OVERRIDES:
        if o not in flags:
            rows.append({"component": f"Override {o}", "decision": "not selected (no data)"})
            continue
        act, ina = insample & (flags[o] == 1), insample & (flags[o] == 0)
        dda, ddi = f12.loc[act, "dd"].mean(), f12.loc[ina, "dd"].mean()
        keep = int(act.sum()) >= K["override_keep_min_active_weeks"] and np.isfinite(dda) and dda - ddi <= K["override_keep_dd_gap_max_pp"]
        rows.append({"component": f"Override {o}: {OVERRIDES[o]['label']}", "active_weeks_in_sample": int(act.sum()),
                     "fwd_maxDD_active_minus_inactive_pp": round(dda - ddi, 2) if np.isfinite(dda) else None,
                     "decision": "selected" if keep else "not selected"})
        if keep:
            kept_o.append(o)
    return {"drop": tuple(drop), "momentum": keep_m, "overrides": tuple(kept_o), "none_selected": none_selected,
            "table": pd.DataFrame(rows)}


def build_core(S):
    vals, scores = metric_table(S)
    fwds = {k: {hz: forward(S, k, h) for hz, h in S["horizons"].items()} for k in S["px"]}
    sel = selection(S, scores, fwds)
    C = compose(S, scores, drop=sel["drop"], momentum=sel["momentum"])
    band = bands(C["comp"])
    flags = override_flags(S, scores)
    action = apply_caps(band, flags, sel["overrides"])
    return dict(vals=vals, scores=scores, fwds=fwds, sel=sel, drop=sel["drop"], comp=C["comp"], base=C["base"], mom=C["mom"],
                pil=C["pil"], cov=C["cov"], band=band, flags=flags, action=action)


# ------------------------------------------------------------------------------------------------
# Live tier
# ------------------------------------------------------------------------------------------------
def read_live_csv(path):
    if not path or not os.path.exists(path):
        return pd.DataFrame(columns=LIVE_COLS)
    df = pd.read_csv(path, comment="#", dtype=str, skip_blank_lines=True).fillna("")
    miss = [c for c in LIVE_COLS if c not in df.columns]
    if miss:
        raise SystemExit(f"{path}: missing columns {miss}")
    df["row"] = np.arange(len(df)) + 1
    df = df[~df["note"].str.strip().str.lower().str.startswith("example") & (df["value"].str.strip() != "")].copy()
    df["week"] = pd.to_datetime(df["week"].str.strip(), errors="coerce")
    df["published"] = pd.to_datetime(df["published"].str.strip(), errors="coerce")
    df["value"] = pd.to_numeric(df["value"].str.strip(), errors="coerce")
    df["input_id"] = df["input_id"].str.strip().str.upper()
    errs = []
    for _, r in df.iterrows():
        if r["input_id"] not in LIVE:
            errs.append(f"data row {r['row']}: input_id {r['input_id']!r} not in {list(LIVE)}")
        if pd.isna(r["week"]) or r["week"].weekday() != 4:
            errs.append(f"data row {r['row']}: week must be a Friday date YYYY-MM-DD")
        if pd.isna(r["published"]):
            errs.append(f"data row {r['row']}: published date missing or bad")
        elif pd.notna(r["week"]) and r["published"] > r["week"]:
            errs.append(f"data row {r['row']}: published {r['published'].date()} is after week {r['week'].date()} (look-ahead)")
        if pd.isna(r["value"]):
            errs.append(f"data row {r['row']}: value is not a number")
        elif r["input_id"] == "L2" and r["value"] <= 0:
            errs.append(f"data row {r['row']}: forward P/E must be positive")
    keep = []
    for (wk, iid), g in df.groupby(["week", "input_id"], sort=False):
        if len(g) > 1 and not g["note"].iloc[1:].str.lower().str.startswith("correction").all():
            errs.append(f"week {wk.date()} {iid}: duplicate rows; mark the replacement row's note 'correction: ...'")
        keep.append(g.iloc[-1])
    if errs:
        raise SystemExit("live_inputs.csv errors:\n  " + "\n  ".join(errs))
    return pd.DataFrame(keep).sort_values(["week", "input_id"]).reset_index(drop=True) if keep else df


def action_band(core_score, core_b, live_capped):
    """Core is the stance of record. Live moves it one band only inside the hysteresis zone:
    core within 0.3 of the edge AND live at least 0.3 past it."""
    if not (np.isfinite(core_score) and np.isfinite(core_b)):
        return np.nan
    b = int(core_b)
    if not np.isfinite(live_capped):
        return b
    if b < 4 and core_score >= BAND_EDGES[b] - HYSTERESIS and live_capped >= BAND_EDGES[b] + HYSTERESIS:
        return b + 1
    if b > 0 and core_score <= BAND_EDGES[b - 1] + HYSTERESIS and live_capped <= BAND_EDGES[b - 1] - HYSTERESIS:
        return b - 1
    return b


def live_table(S, core, live_df):
    if live_df.empty:
        return pd.DataFrame()
    kept = list(core["pil"].columns)
    sel_meta = [m for m in METRICS if m["id"] in core["scores"] and m["pillar"] in kept]
    weeks = S["cal"][(S["cal"] >= live_df["week"].min()) & core["comp"].notna().values]
    ry_series = S["vals"].get("R1")
    rows = []
    for t in weeks:
        avail = live_df[(live_df["published"] <= t) & (live_df["week"] <= t)]
        ms = {m["id"]: [m["pillar"], m["w"], core["scores"].at[t, m["id"]]] for m in sel_meta}
        used, stale, ctx = [], [], {}
        for iid, L in LIVE.items():
            if L["role"] != "context" and L["pillar"] not in kept:
                continue
            a = avail[avail["input_id"] == iid]
            if a.empty or (t - a["published"].iloc[-1]).days > L["max_age"]:
                stale.append(iid)
                continue
            x = float(a["value"].iloc[-1])
            if L["role"] == "context":
                ry = ry_series[ry_series.index <= t].iloc[-1] if ry_series is not None and (ry_series.index <= t).any() else np.nan
                gap = 100.0 / x - ry
                ctx = {"fwd_pe": x, "fwd_ey_pct": round(100.0 / x, 2), "real_yield_pct": ry, "fwd_ey_minus_real_yield": round(gap, 2),
                       "context_score": round(float(np.interp(gap, *zip(*L["anchors"]))), 2) if np.isfinite(gap) else np.nan}
                used.append(f"{iid}={x:g}")
                continue
            sc = float(np.interp(x, *zip(*L["anchors"])))
            used.append(f"{iid}={x:g}->{sc:.2f}")
            if L["role"] == "replace" and L["target"] in ms:
                ms[L["target"]][2] = sc
            else:
                ms[iid] = [L["pillar"], 1.0 if L["role"] == "replace" else L["w"], sc]
        pv = []
        for p in kept:
            items = [(w, s) for (pp, w, s) in ms.values() if pp == p and np.isfinite(s)]
            if items:
                pv.append(sum(w * s for w, s in items) / sum(w for w, _ in items))
        mom = core["mom"].at[t] if core["sel"]["momentum"] else np.nan
        if pv:
            raw = (sum(pv) + (MOMENTUM_WEIGHT * mom if np.isfinite(mom) else 0)) / (len(pv) + (MOMENTUM_WEIGHT if np.isfinite(mom) else 0))
        else:
            raw = np.nan
        c = core["comp"].at[t]
        rows.append({"date": t, "core_composite": c, "core_band": core["band"].at[t], "live_raw": round(raw, 2),
                     "live_capped": round(c + float(np.clip(raw - c, -LIVE_CAP, LIVE_CAP)), 2) if np.isfinite(raw) else np.nan,
                     "inputs_used": ";".join(used), "inputs_stale_or_missing": ";".join(stale),
                     "context_fwd_pe": ctx.get("fwd_pe", np.nan), "context_fwd_ey_minus_real_yield": ctx.get("fwd_ey_minus_real_yield", np.nan),
                     "context_score": ctx.get("context_score", np.nan)})
    if not rows:
        return pd.DataFrame()
    L = pd.DataFrame(rows).set_index("date")
    L["gap_live_minus_core"] = (L["live_capped"] - L["core_composite"]).round(2)
    L["live_band"] = bands(L["live_capped"])
    tb = pd.Series([action_band(c, b, lc) for c, b, lc in zip(L["core_composite"], L["core_band"], L["live_capped"])], index=L.index, dtype=float)
    L["action_band"] = apply_caps(tb, core["flags"].reindex(L.index), core["sel"]["overrides"])
    for c in ("core_band", "live_band", "action_band"):
        L[c.replace("band", "stance")] = L[c].map(stance_name)
    return L


# ------------------------------------------------------------------------------------------------
# Long-horizon valuation context (never in the timing score)
# ------------------------------------------------------------------------------------------------
def valuation_context(raw, end):
    if "SHILLER" not in raw:
        return pd.DataFrame(), {"available": False}
    sp = raw["SHILLER"].sort_index()
    sp = sp[sp.index <= end]
    P, D, CPI = sp["SP500"], sp["Dividend"].ffill(), sp["Consumer Price Index"].ffill()
    LR, PE = sp["Long Interest Rate"].ffill(), sp["PE10"]
    infl10 = ((CPI / CPI.shift(120)) ** 0.1 - 1) * 100
    df = pd.DataFrame({"cape": PE, "ey_pct": 100 / PE, "ecy_pct": 100 / PE - (LR - infl10)})
    rtr = ((P + D / 12) / P.shift(1) * CPI.shift(1) / CPI).fillna(1).cumprod()
    df["public_date"] = df.index + pd.offsets.MonthEnd(0) + pd.offsets.MonthEnd(1)
    for y in (5, 10):
        n = 12 * y
        df[f"fwd_{y}y_real_ann_pct"] = ((rtr.shift(-(n + 1)) / rtr.shift(-1)) ** (1 / y) - 1) * 100
        df[f"fwd_{y}y_window_end"] = pd.Series(df.index, index=df.index).shift(-(n + 1)).values
    V = GATE["valuation_context"]
    res = {"available": True}
    for y, key, thr in ((10, "V1", V["V1_ic_ey_fwd10y_real_min"]), (5, "V2", V["V2_ic_ey_fwd5y_real_min"])):
        f = df[f"fwd_{y}y_real_ann_pct"]
        e = df[f"fwd_{y}y_window_end"]
        m = (e <= pd.Timestamp("2014-12-31")) & f.notna() & df["ey_pct"].notna()
        ic, t, n = rank_ic(df.loc[m, "ey_pct"], f[m], 12 * y)
        mo = (df.index >= pd.Timestamp("2015-01-01")) & f.notna() & df["ey_pct"].notna()
        ico, _, no = rank_ic(df.loc[mo, "ey_pct"], f[mo], 12 * y) if mo.sum() >= 30 else (np.nan, np.nan, int(mo.sum()))
        res[key] = {"horizon_years": y, "IC_ey_vs_fwd_real": ic, "t_NW": t, "months": n, "threshold": thr,
                    "PASS": bool(np.isfinite(ic) and ic >= thr), "OOS_descriptive_IC": ico, "OOS_months": no}
    res["credible"] = bool(res["V1"]["PASS"] and res["V2"]["PASS"])
    pub = df[df["public_date"] <= end].dropna(subset=["cape"])
    if len(pub):
        last = pub.iloc[-1]
        q_src = df.loc[df.index <= pd.Timestamp("2014-12-31"), "ey_pct"].dropna()
        edges = np.quantile(q_src, [0.2, 0.4, 0.6, 0.8])
        q_now = int(np.searchsorted(edges, last["ey_pct"], side="right"))
        qall = pd.Series(np.searchsorted(edges, df["ey_pct"].fillna(-1), side="right"), index=df.index).where(df["ey_pct"].notna())
        done10 = (df["fwd_10y_window_end"] <= end) & df["fwd_10y_real_ann_pct"].notna()
        done5 = (df["fwd_5y_window_end"] <= end) & df["fwd_5y_real_ann_pct"].notna()
        res["latest"] = {"month": str(pub.index[-1].date()), "public_date": str(last["public_date"].date()), "cape": last["cape"],
                         "ey_pct": last["ey_pct"], "ecy_pct": last["ecy_pct"],
                         "cape_pct_rank_full_history": 100 * (pub["cape"] < last["cape"]).mean(),
                         "ey_quintile_1_low_to_5_high": q_now + 1,
                         "hist_mean_fwd10y_real_in_this_quintile": df.loc[done10 & (qall == q_now), "fwd_10y_real_ann_pct"].mean(),
                         "hist_mean_fwd5y_real_in_this_quintile": df.loc[done5 & (qall == q_now), "fwd_5y_real_ann_pct"].mean()}
    return df, res


# ------------------------------------------------------------------------------------------------
# Validation (pre-registered gate)
# ------------------------------------------------------------------------------------------------
def quintile_labels(sig):
    is_vals = sig[in_period(sig.index, "IS")].dropna()
    if len(is_vals) < 50:
        return None
    edges = np.quantile(is_vals, [0.2, 0.4, 0.6, 0.8])
    return pd.Series(np.searchsorted(edges, sig.fillna(-1), side="right"), index=sig.index).where(sig.notna())


def pool_stats(fwd, mask):
    r, d = fwd.loc[mask, "ret"], fwd.loc[mask, "dd"]
    return len(r), (100 * (r > 0).mean() if len(r) else np.nan), (d.mean() if len(d) else np.nan)


def preconditions(S, raw, core, mode, asof):
    G, res = GATE["preconditions"], {}
    if mode == "full":
        res["alfred_vintages_used"] = all(f"V:{s}" in raw and raw[f"V:{s}"]["realtime_start"].min() < pd.Timestamp("2200-01-01")
                                          for s in VINTAGE_SERIES)
    else:
        res["alfred_vintages_used"] = mode == "demo"
    missing = [s for s in G["required_sources"] if s not in raw]
    res["missing_sources"] = missing
    res["all_sources_present"] = not missing
    for k, key in (("SPX", "spx_first_date_max"), ("NDX", "ndx_first_date_max"), ("RUT", "rut_first_date_max")):
        res[f"{k.lower()}_history_long_enough"] = k in S["raw_first"] and S["raw_first"][k] <= pd.Timestamp(G[key])
    oos = usable(core["fwds"]["SPX"]["12m"], "OOS") & core["comp"].notna()
    res["oos_weeks"] = int(oos.sum())
    res["oos_weeks_enough"] = res["oos_weeks"] >= G["min_oos_weeks"]
    ids = [m["id"] for m in METRICS if m["pillar"] not in core["drop"] and m["id"] in core["scores"] and m["id"] not in OPTIONAL_METRICS]
    o = in_period(S["cal"], "OOS")
    miss = {i: float(core["scores"].loc[o, i].isna().mean()) for i in ids}
    res["max_missing_share_oos"] = round(max(miss.values()), 3) if miss else 1.0
    res["worst_missing_metric"] = max(miss, key=miss.get) if miss else None
    res["missing_share_ok"] = res["max_missing_share_oos"] <= G["max_missing_share_oos"]
    if asof is None and mode in ("full", "demo"):
        reps = []
        for d in G["pit_replay_dates"]:
            T = pd.Timestamp(d)
            Sr = setup(truncate(raw, T), T, name=mode)
            cr = build_core(Sr)
            a, b = core["comp"].asof(T), cr["comp"].dropna().iloc[-1]
            ba, bb = core["action"].asof(T), cr["action"].dropna().iloc[-1]
            same_sel = (cr["drop"] == core["drop"] and cr["sel"]["momentum"] == core["sel"]["momentum"]
                        and cr["sel"]["overrides"] == core["sel"]["overrides"])
            ok = bool(np.isclose(a, b) and ba == bb and same_sel)
            reps.append({"date": d, "full_run": a, "replay": b, "ok": ok})
            print(f"  point-in-time replay {d}: full {a:.2f} / replay {b:.2f}  {'OK' if ok else 'MISMATCH'}")
        res["pit_replay"] = reps
        res["pit_replay_ok"] = all(r["ok"] for r in reps)
    else:
        res["pit_replay_ok"] = False
    flags = ["alfred_vintages_used", "all_sources_present", "spx_history_long_enough", "ndx_history_long_enough",
             "rut_history_long_enough", "oos_weeks_enough", "missing_share_ok", "pit_replay_ok"]
    res["all_ok"] = all(bool(res[f]) for f in flags)
    return res


def validate(S, raw, core, base, mode, asof, vctx):
    P, C = GATE["pillar"], GATE["composite"]
    idx = [k for k in GATE_INDICES if k in S["px"]]
    f12 = {k: core["fwds"][k]["12m"] for k in idx}
    start = core["action"].first_valid_index()
    pillars = list(dict.fromkeys(m["pillar"] for m in METRICS if m["id"] in core["scores"]))
    report = {"gate_version": GATE["version"], "gate_sha256": gate_hash(), "mode": mode,
              "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "selection": {"selected_pillars": [p for p in pillars if p not in core["drop"]], "momentum": core["sel"]["momentum"],
                            "overrides": list(core["sel"]["overrides"]), "none_selected": core["sel"]["none_selected"]},
              "pillars": {}, "composite": {}, "overrides_oos": {}}
    report["preconditions"] = preconditions(S, raw, core, mode, asof)
    oos_spx = usable(f12["SPX"], "OOS")
    worst = oos_spx & (f12["SPX"]["ret"] <= f12["SPX"].loc[oos_spx, "ret"].quantile(0.10)) if oos_spx.sum() else oos_spx

    for p in pillars:
        sig = compose(S, core["scores"], drop=tuple(q for q in pillars if q != p))["base"]
        ic_is = ic_of(S, sig, core["fwds"], "SPX", "IS")
        ic_oos = {k: ic_of(S, sig, core["fwds"], k, "OOS") for k in idx}
        q = quintile_labels(sig)
        if q is not None:
            _, ht, dt = pool_stats(f12["SPX"], oos_spx & (q == 4))
            _, hb, db = pool_stats(f12["SPX"], oos_spx & (q == 0))
        else:
            ht = hb = dt = db = np.nan
        med = sig[in_period(sig.index, "IS")].median()
        wsig = sig[worst].dropna()
        share_low = 100 * (wsig < med).mean() if len(wsig) else np.nan
        sd = set(core["drop"])
        with_p = compose(S, core["scores"], drop=tuple(sd - {p}), momentum=core["sel"]["momentum"])["comp"]
        without_p = compose(S, core["scores"], drop=tuple(sd | {p}), momentum=core["sel"]["momentum"])["comp"]
        marg = finite_mean([ic_of(S, with_p, core["fwds"], k, "OOS") - ic_of(S, without_p, core["fwds"], k, "OOS") for k in idx]) \
            if without_p.notna().any() else np.nan
        ic_mean = finite_mean(list(ic_oos.values()))
        t = {"P1": bool(ic_is >= P["P1_is_ic_spx_min"]),
             "P2": bool(ic_mean >= P["P2_oos_ic_mean_min"] and all(np.isfinite(v) and v >= P["P2_oos_ic_each_min"] for v in ic_oos.values())),
             "P3": bool(ht - hb >= P["P3_oos_hit_spread_top_minus_bottom_quintile_min_pp"]),
             "P4": bool(db - dt <= P["P4_oos_dd_spread_bottom_minus_top_quintile_max_pp"]),
             "P5": True if not np.isfinite(marg) else bool(marg > P["P5_oos_marginal_ic_mean_min_exclusive"]),
             "P6": bool(share_low >= P["P6_oos_worst_decile_share_below_is_median_min_pct"])}
        report["pillars"][p] = {"in_selected_set": p not in core["drop"], "IS_IC_SPX": ic_is, **{f"OOS_IC_{k}": v for k, v in ic_oos.items()},
                                "OOS_IC_mean": ic_mean, "OOS_hit_spread_pp": ht - hb, "OOS_dd_spread_pp": db - dt,
                                "OOS_worst_decile_share_below_IS_median_pct": share_low, "OOS_marginal_IC": marg, "tests": t,
                                "PASS": t["P1"] and t["P2"] and t["P5"] and (t["P3"] or t["P4"] or t["P6"])}

    comp, action = core["comp"], core["action"]
    ic_is = ic_of(S, comp, core["fwds"], "SPX", "IS")
    ic_oos = {k: ic_of(S, comp, core["fwds"], k, "OOS") for k in idx}
    n_on, h_on, d_on = pool_stats(f12["SPX"], oos_spx & action.isin([3, 4]))
    n_off, h_off, d_off = pool_stats(f12["SPX"], oos_spx & action.isin([0, 1]))
    rr = {}
    for k in idx:
        W = rule_weights(S, action, k, base)
        rf = rule_frame(S, W["Test rule (50-100% by action stance)"], k, "OOS", COST_BP, start)
        r = perf(rf, S["ppy"])
        sf = rule_frame(S, pd.Series(r["avg_equity_pct"] / 100, index=S["cal"]), k, "OOS", 0, start)
        same = perf(sf, S["ppy"])
        bh = perf(rule_frame(S, W["Buy and hold 100%"], k, "OOS", 0, start), S["ppy"])
        dma = perf(rule_frame(S, W["200-day rule (100/50)"], k, "OOS", COST_BP, start), S["ppy"])
        cap_r, cap_s = worst_decile_capture(S, k, rf, f12[k]), worst_decile_capture(S, k, sf, f12[k])
        rr[k] = {"rule": r, "same_exposure": same, "buy_hold": bh, "dma_rule": dma,
                 "sharpe_minus_same": r["Sharpe"] - same["Sharpe"], "maxdd_better_than_bh_pp": r["maxDD_pct"] - bh["maxDD_pct"],
                 "sharpe_minus_bh": r["Sharpe"] - bh["Sharpe"], "sharpe_minus_200dma": r["Sharpe"] - dma["Sharpe"],
                 "maxdd_better_than_same_pp": r["maxDD_pct"] - same["maxDD_pct"],
                 "deep_underwater_minus_same_pp": r["deep_underwater_pct"] - same["deep_underwater_pct"],
                 "worst_decile_capture_rule": cap_r, "worst_decile_capture_same": cap_s,
                 "worst_decile_capture_minus_same": cap_r - cap_s}
    ic_mean = finite_mean(list(ic_oos.values()))
    pools_ok = min(n_on, n_off) >= C["C3_C4_min_weeks_per_pool"]
    allk = lambda f: bool(all(f(rr[k]) for k in idx))  # noqa: E731
    t = {"C1": bool(ic_is >= C["C1_is_ic_spx_min"]),
         "C2": bool(ic_mean >= C["C2_oos_ic_mean_min"] and all(np.isfinite(v) and v >= C["C2_oos_ic_each_min"] for v in ic_oos.values())),
         "C3": bool(pools_ok and h_on - h_off >= C["C3_oos_hit_spread_riskon_minus_riskoff_min_pp"]),
         "C4": bool(pools_ok and d_off - d_on <= C["C4_oos_dd_spread_riskoff_minus_riskon_max_pp"]),
         "C5": bool(np.mean([rr[k]["sharpe_minus_same"] for k in idx]) >= C["C5_sharpe_minus_same_exposure_mean_min"]
                    and allk(lambda x: x["sharpe_minus_same"] >= C["C5_sharpe_minus_same_exposure_each_min"])),
         "C6": allk(lambda x: x["maxdd_better_than_bh_pp"] >= C["C6_maxdd_better_than_buyhold_min_pp"]
                    and x["sharpe_minus_bh"] >= C["C6_sharpe_minus_buyhold_min"]),
         "C7": allk(lambda x: x["sharpe_minus_200dma"] >= C["C7_sharpe_minus_200dma_rule_min"]),
         "C8": allk(lambda x: x["maxdd_better_than_same_pp"] >= C["C8_maxdd_better_than_same_exposure_min_pp"]),
         "C9": allk(lambda x: x["deep_underwater_minus_same_pp"] <= C["C9_deep_underwater_share_minus_same_exposure_max_pp"]),
         "C10": allk(lambda x: np.isfinite(x["worst_decile_capture_minus_same"])
                     and x["worst_decile_capture_minus_same"] <= C["C10_worst_decile_capture_minus_same_exposure_max"])}
    dd_votes = sum(t[c] for c in ("C4", "C6", "C7", "C8", "C9", "C10"))
    passed = t["C1"] and t["C2"] and t["C3"] and t["C5"] and dd_votes >= 4
    report["composite"] = {"IS_IC_SPX": ic_is, **{f"OOS_IC_{k}": v for k, v in ic_oos.items()}, "OOS_IC_mean": ic_mean,
                           "OOS_riskon_weeks": n_on, "OOS_riskon_hit": h_on, "OOS_riskon_dd": d_on,
                           "OOS_riskoff_weeks": n_off, "OOS_riskoff_hit": h_off, "OOS_riskoff_dd": d_off,
                           "drawdown_votes": dd_votes, "rules": rr, "tests": t, "PASS": bool(passed)}
    for o in OVERRIDES:
        if o in core["flags"]:
            act, ina = oos_spx & (core["flags"][o] == 1), oos_spx & (core["flags"][o] == 0)
            report["overrides_oos"][o] = {"in_use": o in core["sel"]["overrides"], "active_weeks": int(act.sum()),
                                          "fwd_maxDD_active": f12["SPX"].loc[act, "dd"].mean(), "fwd_maxDD_inactive": f12["SPX"].loc[ina, "dd"].mean()}
    report["valuation_context"] = {k: v for k, v in vctx.items() if k in ("V1", "V2", "credible")}
    ok = report["preconditions"]["all_ok"] and asof is None
    valid = ok and mode in ("full", "demo")
    report["status"] = ("VALID" if ok else "INVALID (preconditions failed)") if mode == "full" else f"NOT FOR DECISIONS ({mode} mode)"
    report["decision"] = {"tilt_enabled": bool(valid and passed and not core["sel"]["none_selected"]),
                          "overrides_in_use": list(core["sel"]["overrides"]),
                          "trusted_pillars": [p for p, v in report["pillars"].items() if v["PASS"] and v["in_selected_set"]],
                          "untrusted_selected_pillars": [p for p, v in report["pillars"].items() if not v["PASS"] and v["in_selected_set"]],
                          "candidates_next_version": [p for p, v in report["pillars"].items() if v["PASS"] and not v["in_selected_set"]],
                          "valuation_context_credible": bool(vctx.get("credible", False))}
    return report


def fmt(x, nd=3):
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else (f"{x:+.{nd}f}" if isinstance(x, float) else str(x))


def report_md(rep):
    s = rep["selection"]
    L = [f"# Validation report ({rep['gate_version']})", "",
         f"Status: **{rep['status']}**  |  run {rep['run_utc']}  |  mode {rep['mode']}  |  gate hash `{rep['gate_sha256']}`", "",
         f"Selected in-sample: pillars {', '.join(s['selected_pillars']) or 'none'}; momentum {s['momentum']}; "
         f"overrides {', '.join(s['overrides']) or 'none'}{'; NO PILLAR PASSED SELECTION' if s['none_selected'] else ''}", "",
         "## Preconditions", ""]
    L += [f"- {k}: {v}" for k, v in rep["preconditions"].items() if k != "pit_replay"]
    L += ["", "## Pillars (each alone; 52-week horizon; OOS = 2015+)", "",
          "| Pillar | Selected | IS IC SPX | OOS IC SPX | OOS IC NDX | Hit top-bottom q (pp) | DD bottom-top q (pp) | Worst-decile below median (%) | Marginal IC | P1 | P2 | P3 | P4 | P5 | P6 | PASS |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for p, v in rep["pillars"].items():
        t = v["tests"]
        L.append(f"| {p} | {v['in_selected_set']} | {fmt(v['IS_IC_SPX'])} | {fmt(v.get('OOS_IC_SPX'))} | {fmt(v.get('OOS_IC_NDX'))} | "
                 f"{fmt(v['OOS_hit_spread_pp'], 1)} | {fmt(v['OOS_dd_spread_pp'], 1)} | {fmt(v['OOS_worst_decile_share_below_IS_median_pct'], 1)} | "
                 f"{fmt(v['OOS_marginal_IC'])} | {t['P1']} | {t['P2']} | {t['P3']} | {t['P4']} | {t['P5']} | {t['P6']} | **{v['PASS']}** |")
    c = rep["composite"]
    L += ["", "## Composite", "",
          f"- IS IC SPX {fmt(c['IS_IC_SPX'])}; OOS IC SPX {fmt(c.get('OOS_IC_SPX'))}, NDX {fmt(c.get('OOS_IC_NDX'))}",
          f"- OOS 12m hit rate risk-on {fmt(c['OOS_riskon_hit'], 1)}% ({c['OOS_riskon_weeks']} wks) vs risk-off {fmt(c['OOS_riskoff_hit'], 1)}% ({c['OOS_riskoff_weeks']} wks)",
          f"- OOS mean 12m forward max DD risk-off {fmt(c['OOS_riskoff_dd'], 1)}% vs risk-on {fmt(c['OOS_riskon_dd'], 1)}%"]
    for k, r in c["rules"].items():
        L.append(f"- {k} test rule (50-100%): Sharpe {fmt(r['rule'].get('Sharpe'), 2)} vs same-exposure {fmt(r['same_exposure'].get('Sharpe'), 2)}, buy-hold "
                 f"{fmt(r['buy_hold'].get('Sharpe'), 2)}, 200-day {fmt(r['dma_rule'].get('Sharpe'), 2)}; max DD {fmt(r['rule'].get('maxDD_pct'), 1)}% "
                 f"vs same-exposure {fmt(r['same_exposure'].get('maxDD_pct'), 1)}%, buy-hold {fmt(r['buy_hold'].get('maxDD_pct'), 1)}%; weeks >10% under water "
                 f"{fmt(r['rule'].get('deep_underwater_pct'), 1)}% vs {fmt(r['same_exposure'].get('deep_underwater_pct'), 1)}%; worst-decile capture "
                 f"{fmt(r['worst_decile_capture_rule'], 2)} vs {fmt(r['worst_decile_capture_same'], 2)}")
    L.append(f"- Tests: {c['tests']}; vote tests passed {c['drawdown_votes']}/6 (need 4)  ->  **PASS = {c['PASS']}**")
    L += ["", "## Overrides, OOS (information only)", ""]
    for o, v in rep["overrides_oos"].items():
        L.append(f"- {o} (in use: {v['in_use']}): active {v['active_weeks']} wks; mean fwd 12m max DD active {fmt(v['fwd_maxDD_active'], 1)}% "
                 f"vs inactive {fmt(v['fwd_maxDD_inactive'], 1)}%")
    L += ["", "## Long-horizon valuation context (not in the timing score)", ""]
    vc = rep.get("valuation_context", {})
    for k in ("V1", "V2"):
        if k in vc:
            v = vc[k]
            L.append(f"- {k}: IC(CAPE earnings yield, fwd {v['horizon_years']}y real return) = {fmt(v['IC_ey_vs_fwd_real'])} "
                     f"(t {fmt(v['t_NW'], 1)}, {v['months']} months, threshold {v['threshold']}) -> {v['PASS']}; "
                     f"OOS descriptive {fmt(v['OOS_descriptive_IC'])} ({v['OOS_months']} months)")
    L.append(f"- Context credible: **{vc.get('credible')}**")
    d = rep["decision"]
    L += ["", "## Decision (pre-registered mapping)", "",
          f"- Regime tilt enabled: **{d['tilt_enabled']}**", f"- Overrides in use: {d['overrides_in_use'] or 'none'}",
          f"- Trusted pillars: {d['trusted_pillars'] or 'none'}", f"- Untrusted pillars in the score: {d['untrusted_selected_pillars'] or 'none'}",
          f"- Candidates for next annual version: {d['candidates_next_version'] or 'none'}",
          f"- Valuation context credible: {d['valuation_context_credible']}"]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------
# Today vs history
# ------------------------------------------------------------------------------------------------
def pct_rank(hist_vals, x):
    h = hist_vals.dropna().values
    return np.nan if len(h) == 0 or not np.isfinite(x) else 100 * ((h < x).sum() + 0.5 * (h == x).sum()) / len(h)


def current_vs_history(hist, items):
    rows, t = [], hist.index[-1]
    for col, label in items:
        if col not in hist:
            continue
        s = pd.to_numeric(hist[col], errors="coerce")
        if s.dropna().empty or not np.isfinite(s.iloc[-1]):
            continue
        x = s.iloc[-1]
        prior = s.iloc[:-1].dropna()
        low = x <= prior.median() if len(prior) else True
        same = prior[prior <= x] if low else prior[prior >= x]
        rows.append({"item": label, "today": round(x, 2), "vs_median": "below" if low else "above",
                     "pct_rank_full_history": round(pct_rank(s, x), 1),
                     "pct_rank_last_10y": round(pct_rank(s[s.index > t - pd.DateOffset(years=10)], x), 1),
                     "pct_rank_last_5y": round(pct_rank(s[s.index > t - pd.DateOffset(years=5)], x), 1),
                     "history_min": round(s.min(), 2), "history_median": round(s.median(), 2), "history_max": round(s.max(), 2),
                     "last_time_this_extreme": str(same.index[-1].date()) if len(same) else "never",
                     "history_starts": str(s.first_valid_index().date())})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------------------------
# Charts
# ------------------------------------------------------------------------------------------------
def _mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def _style(ax):
    ax.grid(axis="y", color=GRID, lw=0.6)
    ax.tick_params(colors=INK2, labelsize=9)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(GRID)


IDX_STYLE = {"SPX": (INK, "-", "S&P 500"), "NDX": (INK2, "-", "Nasdaq-100"), "RUT": (INK2, "--", "Russell 2000")}


def plot_levels(S, comp, action, live, path, note):
    plt = _mpl()
    from matplotlib.patches import Patch
    shade = {0: (RED, 0.30), 1: (RED, 0.13), 3: (BLUE, 0.13), 4: (BLUE, 0.30)}
    start = comp.first_valid_index()
    c, b = comp[start:], action[start:]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 7.5), sharex=True, gridspec_kw={"height_ratios": [2, 1], "hspace": 0.06})
    runs = (b != b.shift()).cumsum()
    for _, seg in b.groupby(runs):
        v = seg.iloc[0]
        if np.isnan(v) or int(v) not in shade:
            continue
        col, al = shade[int(v)]
        nxt = b.index.get_indexer([seg.index[-1]])[0] + 1
        x1 = b.index[nxt] if nxt < len(b) else seg.index[-1]
        for ax in (ax1, ax2):
            ax.axvspan(seg.index[0], x1, color=col, alpha=al, lw=0)
    for k, px in S["px"].items():
        s = px[start:].dropna()
        if s.empty:
            continue
        s = 100 * s / s.iloc[0]
        col, ls, lab = IDX_STYLE[k]
        ax1.plot(s.index, s.values, color=col, lw=1.5, ls=ls, label=f"{lab} (price; from {s.index[0]:%Y})")
        ax1.annotate(lab, (s.index[-1], s.values[-1]), xytext=(4, 0), textcoords="offset points", color=INK, fontsize=9, va="center")
    ax1.set_yscale("log")
    ax1.set_ylabel("Index, first week shown = 100 (log scale)", color=INK2)
    ax2.plot(c.index, c.values, color=INK, lw=1.2, label="Core score")
    if live is not None and len(live):
        ax2.plot(live.index, live["live_capped"].values, color=SERIES[1], lw=1.6, marker="o", ms=3, label="Live score (capped)")
    ax2.legend(loc="upper left", frameon=False, fontsize=8, labelcolor=INK)
    for e in BAND_EDGES:
        ax2.axhline(e, color=INK2, lw=0.6, ls=":")
    ax2.set_ylim(0, 10)
    ax2.set_ylabel("Score (0-10)", color=INK2)
    for ax in (ax1, ax2):
        ax.axvline(pd.Timestamp(PERIODS["OOS"][0]), color=INK2, lw=0.8, ls="--")
        _style(ax)
    ax2.annotate("out-of-sample ->", (pd.Timestamp(PERIODS["OOS"][0]), 9.3), xytext=(4, 0), textcoords="offset points", color=INK2, fontsize=8)
    handles = ax1.get_legend_handles_labels()[0] + [Patch(color=shade[i][0], alpha=shade[i][1], label=BAND_NAMES[i]) for i in (0, 1, 3, 4)]
    ax1.legend(handles=handles, loc="upper left", frameon=False, fontsize=8.5, ncol=2, labelcolor=INK)
    fig.suptitle("Risk-on / risk-off score v3.4 vs S&P 500, Nasdaq-100, Russell 2000 (bands = action stance)", x=0.06, ha="left", color=INK, fontsize=13)
    fig.text(0.06, 0.925, note, color=INK2, fontsize=9)
    fig.savefig(path, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_changes(S, comp, pil, path, note, recent_years=3):
    plt = _mpl()
    h = S["chg"]
    start = comp.first_valid_index()
    chg = comp.diff(h)[start:]
    sd = chg.std()
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 7.5), gridspec_kw={"height_ratios": [1, 1], "hspace": 0.32})
    ax1.fill_between(chg.index, 0, chg.clip(lower=0).values, color=BLUE, lw=0, step="post", label="Score rose")
    ax1.fill_between(chg.index, chg.clip(upper=0).values, 0, color=RED, lw=0, step="post", label="Score fell")
    for k, ls in ((1, ":"), (2, "--")):
        for sgn in (1, -1):
            ax1.axhline(sgn * k * sd, color=INK2, lw=0.7, ls=ls)
    ax1.annotate(f"±1 SD ({sd:.1f})  ±2 SD", (chg.index[0], 2 * sd), xytext=(0, 4), textcoords="offset points", color=INK2, fontsize=8)
    ax1.axvline(pd.Timestamp(PERIODS["OOS"][0]), color=INK2, lw=0.8, ls="--")
    ax1.set_ylabel("13-week change (points)", color=INK2)
    ax1.set_title("13-week change in the core score, full history", loc="left", color=INK, fontsize=11)
    ax1.legend(loc="lower left", frameon=False, fontsize=8.5, ncol=2, labelcolor=INK)
    _style(ax1)
    rc = chg[chg.index >= chg.index[-1] - pd.DateOffset(years=recent_years)]
    n_pil = pil.notna().sum(axis=1).replace(0, np.nan)
    pal = SERIES + [INK2, "#9b59b6"]
    if pil.shape[1] > 1:
        for i, p in enumerate(pil.columns):
            contrib = (pil[p].diff(h) / n_pil)[rc.index]
            ax2.plot(contrib.index, contrib.values, color=pal[i % len(pal)], lw=1.4, label=f"{p}")
    ax2.plot(rc.index, rc.values, color=INK, lw=2.2, label="Score change (total)")
    ax2.axhline(0, color=INK2, lw=0.7)
    ax2.set_ylabel("13-week change (points)", color=INK2)
    ax2.set_title(f"Last {recent_years} years: pillar contributions to the change", loc="left", color=INK, fontsize=11)
    ax2.legend(loc="upper left", frameon=False, fontsize=8, ncol=3, labelcolor=INK)
    _style(ax2)
    fig.suptitle("Risk-on / risk-off score v3.4: changes over time", x=0.06, ha="left", color=INK, fontsize=13)
    fig.text(0.06, 0.935, note, color=INK2, fontsize=9)
    fig.savefig(path, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_technicals(S, core, path, note, years=5):
    plt = _mpl()
    tech = S["tech"]
    cut = tech.index[-1] - pd.DateOffset(years=years)
    t = tech[tech.index >= cut]
    fig, axes = plt.subplots(3, 1, figsize=(13, 9), sharex=True, gridspec_kw={"hspace": 0.18})
    for ax, col, title in ((axes[0], "T2", "% from 200-day average"), (axes[1], "T4", "12-1 month momentum (%)")):
        for i, k in enumerate(INDICES):
            if f"{k}_{col}" in t:
                s = t[f"{k}_{col}"].dropna()
                if len(s):
                    ax.plot(s.index, s.values, color=SERIES[i], lw=1.5, label=IDX_STYLE[k][2])
        ax.axhline(0, color=INK2, lw=0.8)
        ax.set_title(title, loc="left", color=INK, fontsize=11)
        ax.legend(loc="upper left", frameon=False, fontsize=8, ncol=3, labelcolor=INK)
        _style(ax)
    others = tuple(p for p in dict.fromkeys(m["pillar"] for m in METRICS) if p != "Technicals")
    p = compose(S, core["scores"], drop=others)["base"]
    p = p[p.index >= cut]
    axes[2].plot(p.index, p.values, color=INK, lw=1.8)
    sel = "Technicals" in core["pil"].columns
    axes[2].set_title("Technicals pillar score (0-10)" + ("" if sel else " - not selected in-sample; shown for information"),
                      loc="left", color=INK, fontsize=11)
    for e in BAND_EDGES:
        axes[2].axhline(e, color=INK2, lw=0.6, ls=":")
    axes[2].set_ylim(0, 10)
    _style(axes[2])
    fig.suptitle(f"Technicals, last {years} years", x=0.06, ha="left", color=INK, fontsize=13)
    fig.text(0.06, 0.935, note, color=INK2, fontsize=9)
    fig.savefig(path, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# ------------------------------------------------------------------------------------------------
# Main
# ------------------------------------------------------------------------------------------------
def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def jsonable(o):
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else round(float(o), 4)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, pd.Timestamp):
        return str(o.date())
    return o


def main(argv=None):
    ap = argparse.ArgumentParser(description="Risk score v3.4: core + live scores, backtest, pre-registered validation")
    ap.add_argument("command", choices=["validate", "weekly"])
    ap.add_argument("--demo", action="store_true", help="synthetic data: smoke test only")
    ap.add_argument("--demo-seed", type=int, default=7)
    ap.add_argument("--demo-signal", type=float, default=0.0, help="calibration only: plant an inflation->returns link")
    ap.add_argument("--asof", default=None, help="YYYY-MM-DD: rebuild with only the data public on that date")
    ap.add_argument("--base", type=float, default=0.8, help="strategic equity weight")
    ap.add_argument("--out", default="out")
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--live-csv", default=None, help="default: <data-dir>/live_inputs.csv")
    ap.add_argument("--log", default="logs/live_log.csv")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--revalidate", action="store_true", help="allow replacing a frozen decision (annual review only)")
    a = ap.parse_args(argv)

    if gate_hash() != GATE_SHA256:
        raise SystemExit(f"GATE thresholds changed after pre-registration (hash {gate_hash()} != {GATE_SHA256}). Refusing to run.")
    mode = "demo" if a.demo else "full"
    os.makedirs(a.out, exist_ok=True)
    end = pd.Timestamp(a.asof) if a.asof else pd.Timestamp.today().normalize()
    key = os.environ.get("FRED_API_KEY")
    if mode == "demo":
        raw = load_demo(a.demo_seed, a.demo_signal)
        note = "SYNTHETIC DATA - smoke test only. Nothing here describes real markets."
    else:
        raw = load_full(key, a.data_dir, a.refresh)
        note = f"Real data: FRED/ALFRED{'' if key else ' (NO API KEY: revised data, not valid)'}, Yahoo Finance, CFTC, Shiller. Weekly."
    if a.asof:
        raw = truncate(raw, end)
        note += f"  As known on {end.date()}."
    S = setup(raw, end, name=mode)
    if "SPX" not in S["px"]:
        raise SystemExit("S&P 500 prices are missing; nothing can be scored or tested.")
    print(f"riskscore {VERSION} | {a.command} | mode {mode} | gate {GATE_SHA256[:12]}")
    print("Index history starts: " + ", ".join(f"{k} {v.date()}" for k, v in S["raw_first"].items()))
    core = build_core(S)
    if core["comp"].first_valid_index() is None:
        raise SystemExit("No score: coverage never reaches 60%. Check the failed downloads above.")
    print("\nSelection (in-sample, data to 2014-12-31):\n" + core["sel"]["table"].to_string(index=False))
    vdf, vctx = valuation_context(raw, end)

    dec_path = os.path.join(a.out, "validation_decision.json")
    if a.command == "validate":
        print("\nRunning the pre-registered validation gate ...")
        rep = validate(S, raw, core, a.base, mode, a.asof, vctx)
        with open(os.path.join(a.out, "validation_report.json"), "w") as f:
            json.dump(jsonable(rep), f, indent=2)
        md = report_md(jsonable(rep))
        with open(os.path.join(a.out, "validation_report.md"), "w") as f:
            f.write(md)
        print(md)
        if rep["status"] == "VALID" or mode == "demo":
            if os.path.exists(dec_path) and not a.revalidate:
                print(f"A frozen decision already exists at {dec_path}; not replaced (use --revalidate only at the annual review).")
            else:
                with open(dec_path, "w") as f:
                    json.dump(jsonable({**rep["decision"], "status": rep["status"], "mode": mode, "gate_sha256": GATE_SHA256,
                                        "decided_utc": rep["run_utc"], "selection": rep["selection"]}), f, indent=2)
                print(f"Decision frozen: {dec_path}")
    decision = {"tilt_enabled": False, "status": "UNVALIDATED"}
    if os.path.exists(dec_path):
        with open(dec_path) as f:
            d = json.load(f)
        if d.get("mode") == mode and d.get("gate_sha256") == GATE_SHA256:
            decision = d
    if decision["status"] == "UNVALIDATED":
        print("\nNo valid frozen decision for this mode: tilt is OFF (run `validate` first).")

    # ----- core history
    comp, band, action, pil, cov = core["comp"], core["band"], core["action"], core["pil"], core["cov"]
    first, lv = comp.first_valid_index(), comp.last_valid_index()
    if lv < S["cal"][-1]:
        print(f"WARNING: no score for {S['cal'][-1].date()} (coverage below 60%). Latest valid score is {lv.date()}; keep that stance.")
    flags = core["flags"].reindex(columns=list(OVERRIDES)).add_suffix("_active")
    hist = pd.concat([core["vals"].add_suffix("_value"), core["scores"].round(2).add_suffix("_score"), pil.round(2),
                      cov.rename("coverage").round(2), core["base"].rename("pillar_average"), core["mom"].round(2).rename("momentum_score"),
                      comp.rename("composite"), comp.diff(S["chg"]).round(2).rename("composite_change_13week"),
                      band.rename("band"), band.map(stance_name).rename("stance"), flags,
                      action.rename("action_band"), action.map(stance_name).rename("action_stance")]
                     + [S["trend"][k].rename(f"{k}_above_200dma") for k in S["px"]]
                     + [S["px"][k].rename(f"{k}_close") for k in S["px"]], axis=1).loc[first:lv]
    tilt = hist["action_band"].map(TILT).fillna(0.0) * float(decision["tilt_enabled"])
    hist["equity_weight"] = (a.base + tilt).clip(0, 1).round(3)
    hist.index.name = "date"
    hist.to_csv(os.path.join(a.out, "core_scores_weekly.csv"))
    tech = S["tech"].copy()
    for m in METRICS:
        if m["kind"] == "anchor" and m["id"] != "T6":
            for k in INDICES:
                if f"{k}_{m['id']}" in tech:
                    tech[f"{k}_{m['id']}_score"] = anchor_score(tech[f"{k}_{m['id']}"], m["anchors"]).round(2)
    if "T6" in core["vals"]:
        tech["VIX_VIX3M_ratio"], tech["T6_score"] = core["vals"]["T6"], core["scores"]["T6"]
    tech["technicals_pillar"] = compose(S, core["scores"], drop=tuple(p for p in dict.fromkeys(m["pillar"] for m in METRICS) if p != "Technicals"))["base"]
    tech.loc[first:lv].round(3).rename_axis("date").to_csv(os.path.join(a.out, "technicals_weekly.csv"))
    if len(vdf):
        vdf.round({c: 4 for c in vdf.columns if pd.api.types.is_numeric_dtype(vdf[c])}).rename_axis("month").to_csv(os.path.join(a.out, "valuation_context_monthly.csv"))

    # ----- live history
    live_df = read_live_csv(a.live_csv or os.path.join(a.data_dir, "live_inputs.csv"))
    if a.asof and len(live_df):
        live_df = live_df[live_df["published"] <= end]
    live = live_table(S, core, live_df)
    live_cols = ["core_composite", "core_stance", "live_raw", "live_capped", "live_stance", "gap_live_minus_core", "action_stance",
                 "inputs_used", "inputs_stale_or_missing", "context_fwd_pe", "context_fwd_ey_minus_real_yield", "context_score", "equity_weight"]
    if len(live):
        live["equity_weight"] = (a.base + live["action_band"].map(TILT).fillna(0.0) * float(decision["tilt_enabled"])).clip(0, 1).round(3)
        live = live.loc[:lv]
    out_live = live[live_cols] if len(live) else pd.DataFrame(columns=live_cols)
    out_live.index.name = "date"
    out_live.to_csv(os.path.join(a.out, "live_scores_weekly.csv"))

    # ----- tables
    qlab = quintile_labels(comp)
    bk = bucket_rows(S, action, dict(enumerate(BAND_NAMES)), core["fwds"], "action stance")
    if qlab is not None:
        bk += bucket_rows(S, qlab, {i: f"Q{i + 1}" for i in range(5)}, core["fwds"], "quintile (IS edges)")
    pd.DataFrame(bk).round(3).to_csv(os.path.join(a.out, "forward_returns_by_bucket.csv"), index=False)
    icr = ic_rows(S, comp, core["fwds"], "Composite")
    all_p = list(dict.fromkeys(m["pillar"] for m in METRICS if m["id"] in core["scores"]))
    for p in all_p:
        icr += ic_rows(S, compose(S, core["scores"], drop=tuple(q for q in all_p if q != p))["base"], core["fwds"], f"{p} (alone)")
    pd.DataFrame(icr).round(3).to_csv(os.path.join(a.out, "backtest_ic.csv"), index=False)
    pd.DataFrame(rules_rows(S, core, a.base)).round(3).to_csv(os.path.join(a.out, "backtest_rules.csv"), index=False)
    core["sel"]["table"].to_csv(os.path.join(a.out, "selection_gate.csv"), index=False)
    items = ([("composite", "Composite score"), ("composite_change_13week", "Composite, 13-week change")]
             + [(p, f"Pillar: {p}") for p in pil.columns]
             + [(f"{m['id']}_score", f"{m['id']} score{' (not selected)' if m['pillar'] in core['drop'] else ''}: {m['label']}") for m in METRICS]
             + [(f"{m['id']}_value", f"{m['id']} value{' (not selected)' if m['pillar'] in core['drop'] else ''}: {m['label']}") for m in METRICS])
    cvh = current_vs_history(hist, items)
    cvh.to_csv(os.path.join(a.out, "current_vs_history.csv"), index=False)

    # ----- charts
    plot_levels(S, comp, action, live if len(live) else None, os.path.join(a.out, "chart_score_vs_spx_ndx.png"), note)
    plot_changes(S, comp, pil, os.path.join(a.out, "chart_score_changes.png"), note)
    plot_technicals(S, core, os.path.join(a.out, "chart_technicals.png"), note)

    # ----- current reading
    last, t_last = hist.iloc[-1], hist.index[-1]
    lrow = live.iloc[-1] if len(live) and live.index[-1] == t_last else None
    act_b = lrow["action_band"] if lrow is not None else last["action_band"]
    data_used = []
    for m in METRICS:
        if m["id"] in S["vals"]:
            s = S["vals"][m["id"]]
            s = s[s.index <= t_last]
            if len(s):
                age = (t_last - s.index[-1]).days
                data_used.append({"id": m["id"], "label": m["label"], "pillar": m["pillar"], "selected": m["pillar"] not in core["drop"],
                                  "public_date": str(s.index[-1].date()), "value": s.iloc[-1], "score": last.get(f"{m['id']}_score"),
                                  "age_days": age, "stale": age > m["stale"]})
    techn = {k: {tid: {"value": tech.at[t_last, f"{k}_{tid}"] if f"{k}_{tid}" in tech else None,
                       "score": tech.at[t_last, f"{k}_{tid}_score"] if f"{k}_{tid}_score" in tech else None}
                 for tid in ("T1", "T2", "T3", "T4", "T5")} for k in INDICES if f"{k}_T2" in tech}
    reading = {"as_of": str(t_last.date()), "version": VERSION, "mode": mode, "note": note,
               "core": {"score": last["composite"], "stance": last["stance"], "band": last["band"], "coverage": last["coverage"],
                        "pillar_average": last["pillar_average"], "momentum_score": last["momentum_score"],
                        "change_13week": last.get("composite_change_13week"), "pillars": {p: last[p] for p in pil.columns}},
               "overrides": {o: {"label": OVERRIDES[o]["label"], "in_use": o in core["sel"]["overrides"],
                                 "active_now": bool(last.get(f"{o}_active") == 1)} for o in OVERRIDES},
               "technicals": {"pillar": tech.at[t_last, "technicals_pillar"] if "technicals_pillar" in tech else None, "by_index": techn,
                              "vix_vix3m": {"ratio": core["vals"]["T6"].get(t_last) if "T6" in core["vals"] else None,
                                            "score": last.get("T6_score")}},
               "live": None if lrow is None else {"raw": lrow["live_raw"], "capped": lrow["live_capped"], "stance": lrow["live_stance"],
                                                  "gap": lrow["gap_live_minus_core"], "inputs_used": lrow["inputs_used"],
                                                  "stale_or_missing": lrow["inputs_stale_or_missing"],
                                                  "context": {"fwd_pe": lrow["context_fwd_pe"], "fwd_ey_minus_real_yield": lrow["context_fwd_ey_minus_real_yield"],
                                                              "score": lrow["context_score"]}},
               "action": {"stance": stance_name(act_b), "equity_weight": lrow["equity_weight"] if lrow is not None else last["equity_weight"],
                          "tilt_enabled": decision["tilt_enabled"], "validation_status": decision["status"],
                          **{f"{k}_above_200dma": (None if pd.isna(last[f'{k}_above_200dma']) else bool(last[f'{k}_above_200dma'])) for k in S["px"]}},
               "selection": {"pillars": list(pil.columns), "not_selected": list(core["drop"]), "momentum": core["sel"]["momentum"],
                             "overrides": list(core["sel"]["overrides"]), "none_selected": core["sel"]["none_selected"]},
               "percentile_rank": cvh.set_index("item").loc["Composite score", ["pct_rank_full_history", "pct_rank_last_10y", "pct_rank_last_5y"]].to_dict()
               if "Composite score" in set(cvh["item"]) else {},
               "valuation_context": vctx, "data_used": data_used}
    with open(os.path.join(a.out, "current_reading.json"), "w") as f:
        json.dump(jsonable(reading), f, indent=2)

    # ----- append-only live log (real weekly runs only)
    if a.command == "weekly" and mode == "full" and not a.asof and len(live):
        os.makedirs(os.path.dirname(a.log) or ".", exist_ok=True)
        old = pd.read_csv(a.log) if os.path.exists(a.log) else pd.DataFrame(columns=["week"])
        new = live[~live.index.strftime("%Y-%m-%d").isin(old["week"].astype(str))]
        if len(new):
            add = pd.DataFrame({"week": new.index.strftime("%Y-%m-%d"), "core_score": new["core_composite"].values,
                                "core_stance": new["core_stance"].values, "live_capped": new["live_capped"].values,
                                "live_stance": new["live_stance"].values, "gap": new["gap_live_minus_core"].values,
                                "action_stance": new["action_stance"].values, "inputs_used": new["inputs_used"].values,
                                "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "code_sha256": sha256_file(os.path.abspath(__file__))[:16]})
            add.to_csv(a.log, mode="a", header=not os.path.exists(a.log), index=False)
            print(f"Appended {len(add)} week(s) to {a.log}")

    # ----- manifest
    outputs = ["core_scores_weekly.csv", "live_scores_weekly.csv", "technicals_weekly.csv", "valuation_context_monthly.csv",
               "chart_score_vs_spx_ndx.png", "chart_score_changes.png", "chart_technicals.png", "forward_returns_by_bucket.csv",
               "current_reading.json", "current_vs_history.csv", "backtest_ic.csv", "backtest_rules.csv", "selection_gate.csv"] + \
              (["validation_report.json", "validation_report.md"] if a.command == "validate" else [])
    manifest = {"version": VERSION, "command": a.command, "mode": mode, "asof": a.asof, "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "code_sha256": sha256_file(os.path.abspath(__file__)), "gate_sha256": GATE_SHA256, "fred_api_key_used": bool(key) if mode == "full" else None,
                "decision": decision, "score_weeks": int(hist["composite"].notna().sum()), "first_score": str(first.date()), "last_score": str(lv.date()),
                "live_weeks": int(len(live)), "index_first_dates": {k: str(v.date()) for k, v in S["raw_first"].items()},
                "outputs": [o for o in outputs if os.path.exists(os.path.join(a.out, o))]}
    with open(os.path.join(a.out, "manifest.json"), "w") as f:
        json.dump(jsonable(manifest), f, indent=2)

    # ----- console summary
    pd.set_option("display.width", 240)
    pd.set_option("display.max_columns", 20)
    print(f"\n=== Current reading: {t_last.date()} ===")
    print(f"Core {last['composite']:.2f} -> {last['stance']}  (coverage {last['coverage']:.0%}; pillars {list(pil.columns)}; "
          f"momentum {'on' if core['sel']['momentum'] else 'off'})")
    act_now = [o for o in OVERRIDES if last.get(f"{o}_active") == 1 and o in core["sel"]["overrides"]]
    print(f"Overrides active now: {act_now or 'none'}   Action stance: {stance_name(act_b)}")
    if lrow is not None:
        print(f"Live {lrow['live_capped']:.2f} (raw {lrow['live_raw']:.2f}, gap {lrow['gap_live_minus_core']:+.2f})")
    print(f"Equity weight {reading['action']['equity_weight']:.0%}  (tilt {'on' if decision['tilt_enabled'] else 'OFF'}; validation {decision['status']})")
    if vctx.get("latest"):
        v = vctx["latest"]
        print(f"Long-horizon context: CAPE {v['cape']:.1f} (pct rank {v['cape_pct_rank_full_history']:.0f}), earnings yield {v['ey_pct']:.2f}%, "
              f"quintile {v['ey_quintile_1_low_to_5_high']}; credible {vctx.get('credible')}")
    print("\nToday vs history (percentile rank; 0 = lowest, 100 = highest):")
    print(cvh[["item", "today", "pct_rank_full_history", "pct_rank_last_10y", "pct_rank_last_5y"]].head(6).to_string(index=False))
    print("\nData used:")
    for d in data_used:
        print(f"  {d['id']} {d['label']:<52} public {d['public_date']}  value {d['value']:9.2f}  score {d['score'] if d['score'] is None else round(d['score'], 2)!s:>5}  "
              f"age {d['age_days']:4d}d  {'STALE' if d['stale'] else 'ok'}{'' if d['selected'] else '  (not selected)'}")
    print(f"\nWrote {len(manifest['outputs'])} outputs to {a.out}/ (see manifest.json)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
