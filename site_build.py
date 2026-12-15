#!/usr/bin/env python3
"""
site_build.py - builds the public dashboard in docs/ from risk score v3.4.

It imports riskscore_v3 and runs its `weekly` command unchanged. It does not score, re-weight or re-tune anything: it
only reshapes what v3.4 computes into JSON for the static page, and adds a few clearly separated context series.

Rules enforced here (the build stops and docs/ is left untouched if one fails):
  - the pre-registered gate hash matches, and the frozen decision/report in validation/ are byte-identical to the originals;
  - the in-sample selection recomputed by the run equals the frozen one;
  - every required source downloaded (a fresh runner has no cache to fall back on);
  - licensed raw values (Moody's Baa spread, ICE BofA, AAII) are never written to docs/ or printed (CI logs are public);
  - FRED_API_KEY does not appear in any output.

Usage:  python site_build.py [--asof YYYY-MM-DD (a Friday)] [--out out_site] [--docs docs] [--refresh]
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import riskscore_v3 as rs

ROOT = os.path.dirname(os.path.abspath(__file__))
FROZEN_DIR = os.path.join(ROOT, "validation")
FROZEN_SHA256 = {
    "validation_decision.json": "feb871dd75654abedc209d5838c6b8a3db5d2fb15759c51767dbdcdcad4e1129",
    "validation_report.json": "de0dd90702e586944c3e6c0eb2327e1b757204c3cc6ca7dad5278b6569f57b79",
    "validation_report.md": "9fca4d40a26a308023215d0bf0bb9f72f1f64c9841385698c092e89cc800f112",
}
GAUGE_LABELS = ["Strong headwinds", "Headwinds", "Neutral", "Tailwinds", "Strong tailwinds"]     # one per v3.4 stance band
LOOKBACKS = [("Last week", 1), ("1 month ago", 4), ("3 months ago", 13), ("1 year ago", 52)]
CHARTS = ["chart_score_vs_spx_ndx.png", "chart_score_changes.png", "chart_technicals.png"]
INDEX_NAMES = {"SPX": "S&P 500", "NDX": "Nasdaq-100", "RUT": "Russell 2000"}
PILLARS = list(dict.fromkeys(m["pillar"] for m in rs.METRICS))

# Raw values of these metrics are licensed and must not be published: score, percentile and direction only.
RESTRICTED = {"E1": "Moody's", "E2": "Moody's", "G2": "AAII"}

FRED_URL = "https://fred.stlouisfed.org/series/"
COT_URL = "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm"
SHILLER_URL = "https://github.com/datasets/s-and-p-500"
YAHOO = ("Yahoo Finance ^GSPC, ^NDX, ^RUT", "https://finance.yahoo.com/quote/%5EGSPC/")
# metric -> (source, url, raw key, observation kind, short name, unit)
SOURCES = {
    "B1": ("BLS via FRED: CPILFESL", FRED_URL + "CPILFESL", "V:CPILFESL", "month", "Core CPI, 3m annualized", "%"),
    "B2": ("BEA via FRED: PCEPILFE", FRED_URL + "PCEPILFE", "V:PCEPILFE", "month", "Core PCE, y/y", "%"),
    "C1": ("Philadelphia Fed via FRED: GACDFNA066MNFRBPHI", FRED_URL + "GACDFNA066MNFRBPHI", "V:GACDFNA066MNFRBPHI", "month",
           "Philly Fed activity, 3m avg", ""),
    "C2": ("BLS via FRED: PAYEMS", FRED_URL + "PAYEMS", "V:PAYEMS", "month", "Payrolls, 3m avg change", "k"),
    "C3": ("US DOL via FRED: ICNSA", FRED_URL + "ICNSA", "V:ICNSA", "week", "Initial claims, 4wk y/y", "%"),
    "C4": ("Sahm via FRED: SAHMREALTIME", FRED_URL + "SAHMREALTIME", "V:SAHMREALTIME", "month", "Sahm rule, real time", "pp"),
    "E1": ("Moody's / St. Louis Fed via FRED: BAA10Y", FRED_URL + "BAA10Y", "BAA10Y", "next_bday", "Baa minus 10y Treasury spread", "pp"),
    "E2": ("Moody's / St. Louis Fed via FRED: BAA10Y", FRED_URL + "BAA10Y", "BAA10Y", "next_bday", "Baa spread, 63-day change", "bp"),
    "R1": ("Federal Reserve H.15 via FRED: DFII10", FRED_URL + "DFII10", "DFII10", "next_bday", "10y TIPS real yield", "yield"),
    "R2": ("Federal Reserve H.15 via FRED: DFII10", FRED_URL + "DFII10", "DFII10", "next_bday", "10y TIPS yield, 63-day change", "bp"),
    "T1": (*YAHOO, "SPX", "day", "S&P 500 vs 50-day average", "%"),
    "T2": (*YAHOO, "SPX", "day", "S&P 500 vs 200-day average", "%"),
    "T3": (*YAHOO, "SPX", "day", "S&P 500 50/200-day cross", "cross"),
    "T4": (*YAHOO, "SPX", "day", "S&P 500 12-1 month momentum", "%"),
    "T5": (*YAHOO, "SPX", "day", "S&P 500 drawdown from 52-week high", "%"),
    "T6": ("Cboe via FRED: VIXCLS / VXVCLS", FRED_URL + "VIXCLS", "VIXCLS", "next_bday", "VIX / VIX3M ratio", "ratio"),
    "G1": ("CFTC Commitments of Traders (legacy, futures only)", COT_URL, "CFTC", "cot", "S&P 500 speculators, net % of open interest", "%"),
    "G2": ("AAII survey", "https://www.aaii.com/sentimentsurvey", "AAII", "day", "AAII bull minus bear, 4wk avg", "pp"),
}
COT_API = "https://publicreporting.cftc.gov/resource/6dca-aqww.json?"
CONTEXT_FRED = [
    ("NFCI", "Chicago Fed NFCI", "Financial conditions; above 0 = tighter than average", "Chicago Fed via FRED: NFCI"),
    ("ANFCI", "Chicago Fed adjusted NFCI", "Same, adjusted for growth and inflation", "Chicago Fed via FRED: ANFCI"),
    ("STLFSI4", "St. Louis Fed Financial Stress Index", "Above 0 = above-average stress", "St. Louis Fed via FRED: STLFSI4"),
]
CONTEXT_COT = [
    ("209742", "Nasdaq-100 E-mini speculators", "Net non-commercial position, % of open interest"),
    ("239742", "Russell 2000 E-mini speculators", "Net non-commercial position, % of open interest"),
    ("1170E1", "VIX futures speculators", "Net % of open interest; deeply short = complacent"),
]


class BuildError(SystemExit):
    pass


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def num(x, nd=2):
    """JSON-safe rounded float; None for missing."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return round(x, nd) + 0.0 if np.isfinite(x) else None


def day(t):
    return None if t is None or pd.isna(t) else str(pd.Timestamp(t).date())


# ------------------------------------------------------------------------------------------------
# Guards and downloads
# ------------------------------------------------------------------------------------------------
def check_frozen():
    if rs.gate_hash() != rs.GATE_SHA256:
        raise BuildError("GATE does not match its pre-registered hash. Refusing to build.")
    for f, h in FROZEN_SHA256.items():
        if sha(os.path.join(FROZEN_DIR, f)) != h:
            raise BuildError(f"validation/{f} differs from the frozen v3.4 original. Refusing to build.")
    with open(os.path.join(FROZEN_DIR, "validation_decision.json")) as f:
        dec = json.load(f)
    with open(os.path.join(FROZEN_DIR, "validation_report.json")) as f:
        return dec, json.load(f)


def latest_friday(now=None):
    """Latest Friday whose US cash session is over."""
    now = now or datetime.now(ZoneInfo("America/New_York"))
    back = (now.weekday() - 4) % 7
    if back == 0 and (now.hour, now.minute) < (16, 30):
        back = 7
    return pd.Timestamp(now.date()) - pd.Timedelta(days=back)


def problems(raw, friday):
    """Download problems that would silently change the score. riskscore_v3 itself only prints them."""
    bad = {k: "missing" for k in rs.GATE["preconditions"]["required_sources"] if k not in raw}
    for k in rs.INDICES:
        if k in raw and raw[k].index.max() < friday - pd.Timedelta(days=3):
            bad[k] = f"last price {day(raw[k].index.max())}"
    if "CFTC" in raw:
        c = raw["CFTC"]
        gaps = sorted(set(range(1986, friday.year)) - set(c.index.year))
        if gaps:
            bad["CFTC"] = f"no data for {gaps}"
    return bad


def preflight(key, data_dir, friday, refresh, attempts=5):
    """Fill the download cache, retrying only what failed (Yahoo in particular rate-limits CI machines)."""
    for n in range(attempts):
        raw = rs.load_full(key, data_dir, refresh and n == 0)
        bad = problems(raw, friday)
        if not bad:
            return
        print(f"Attempt {n + 1}/{attempts}: {bad}")
        for k in bad:
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(data_dir, "cache", k.replace(":", "_") + ".pkl"))
        if n + 1 < attempts:
            time.sleep(30 * 2 ** n)
    raise BuildError(f"Required sources failed: {bad}. docs/ was not changed.")


def redact(text):
    """Console lines that are safe in a public CI log: no raw values of licensed series."""
    return "\n".join(ln for ln in text.splitlines() if not re.match(rf"\s+({'|'.join(RESTRICTED)})\b", ln))


def run_weekly(out, data_dir, friday):
    """Run `riskscore_v3.py weekly` in-process and keep the objects it builds, so nothing is recomputed here."""
    os.makedirs(out, exist_ok=True)
    shutil.copyfile(os.path.join(FROZEN_DIR, "validation_decision.json"), os.path.join(out, "validation_decision.json"))
    keep, build_core = {}, rs.build_core

    def capture(S):
        keep["S"], keep["core"] = S, build_core(S)
        return keep["core"]
    buf = io.StringIO()
    rs.build_core = capture
    try:
        with contextlib.redirect_stdout(buf):
            # Core score only: the manual Live tier holds licensed inputs (ICE BofA, AAII), so it is not read here.
            rs.main(["weekly", "--out", out, "--data-dir", data_dir, "--asof", day(friday),
                     "--live-csv", os.path.join(out, "no_live_inputs.csv"), "--log", os.path.join(out, "live_log.csv")])
    finally:
        rs.build_core = build_core
        print(redact(buf.getvalue()))
    if sha(os.path.join(out, "validation_decision.json")) != FROZEN_SHA256["validation_decision.json"]:
        raise BuildError("The frozen decision changed during the run.")
    return keep["S"], keep["core"]


# ------------------------------------------------------------------------------------------------
# Payload pieces
# ------------------------------------------------------------------------------------------------
def observed(S, mid, t):
    """The period the latest reading describes (not its release date)."""
    _, _, key, kind, _, _ = SOURCES[mid]
    x = S["raw"][key]
    if kind in ("month", "week"):
        d = x.loc[x["realtime_start"] <= t, "date"].max()
        return d.strftime("%b %Y") if kind == "month" else f"week ending {day(d)}"
    idx = x.dropna().index
    if kind == "next_bday":
        idx = idx[idx + pd.offsets.BDay(1) <= t]
    elif kind == "cot":
        idx = idx[idx + pd.Timedelta(days=3) <= t]
    return day(idx[idx <= t].max())


def show(v, unit, signed=False):
    if v is None or not np.isfinite(v):
        return None
    s = "+" if signed else ""
    if unit == "cross":
        return ("no change" if v == 0 else "crossed") if signed else ("Golden (50d > 200d)" if v == 1 else "Death (50d < 200d)")
    if unit == "ratio":
        return f"{v:{s}.3f}"
    if unit == "pp":
        return f"{v:{s}.2f} pp"
    if unit == "yield":
        return f"{v:{s}.2f}" + (" pp" if signed else "%")
    if unit == "%" and signed:                     # a change between two percentages is in percentage points
        return f"{v:+.1f} pp"
    if unit == "k":
        return f"{v:{s},.0f}k"
    if unit == "bp":
        return f"{v:{s}.0f} bp"
    return f"{v:{s}.1f}{unit}"


def direction(d, eps=0.005):
    return None if d is None or not np.isfinite(d) else "up" if d > eps else "down" if d < -eps else "flat"


def trust_of(pillar, dec):
    if pillar in dec["trusted_pillars"]:
        return "trusted"
    if pillar in dec["untrusted_selected_pillars"]:
        return "untrusted"
    return "not_in_score"


def pillar_series(S, core, p):
    return rs.compose(S, core["scores"], drop=tuple(q for q in PILLARS if q != p))["pil"][p]


def ranks(s, t):
    s = s[s.index <= t]
    return {"full": num(rs.pct_rank(s, s.iloc[-1]), 1),
            "10y": num(rs.pct_rank(s[s.index > t - pd.DateOffset(years=10)], s.iloc[-1]), 1)}


def build_pillars(S, core, reading, cvh, dec, rep, t):
    used = {d["id"]: d for d in reading["data_used"]}
    prev, first = t - pd.Timedelta(weeks=1), core["comp"].first_valid_index()
    out, series = [], {}
    for p in PILLARS:
        ps = series[p] = pillar_series(S, core, p)
        rows = []
        for m in (m for m in rs.METRICS if m["pillar"] == p and m["id"] in used):
            i, d = m["id"], used[m["id"]]
            src, url, _, _, name, unit = SOURCES[i]
            v, sc = core["vals"][i], core["scores"][i]
            dv, ds = v[t] - v[prev], sc[t] - sc[prev]
            c = cvh[cvh["item"].str.startswith(f"{i} value")]
            lic = RESTRICTED.get(i)
            rows.append({
                "id": i, "name": name, "definition": m["label"], "weight_in_pillar": m["w"],
                "value": None if lic else num(v[t], 3), "value_text": None if lic else show(v[t], unit),
                "value_change_text": None if lic else show(dv, unit, signed=True), "value_direction": direction(dv),
                "withheld": f"Raw value not shown ({lic} licence)" if lic else None,
                "pct_10y": num(c["pct_rank_last_10y"].iloc[0], 1) if len(c) else None,
                "pct_full": num(c["pct_rank_full_history"].iloc[0], 1) if len(c) else None,
                "score": num(sc[t]), "score_change_1w": num(ds), "score_direction": direction(ds),
                "source": src, "source_url": url, "observed": observed(S, i, t), "published": d["public_date"],
                "age_days": d["age_days"], "stale": d["stale"]})
        r = ranks(ps[ps.index >= first], t)
        ds = ps[t] - ps[prev]
        out.append({"name": p, "in_score": p in dec["selection"]["selected_pillars"], "trust": trust_of(p, dec), "oos_test_pass": rep["pillars"][p]["PASS"],
                    "score": num(ps[t]), "score_change_1w": num(ds), "score_direction": direction(ds),
                    "pct_10y": r["10y"], "pct_full": r["full"], "as_of": day(t), "metrics": rows})
    return out, series


def drivers(pillars):
    """Points each scored metric adds to or takes from a neutral 5.0, using the v3.4 weights."""
    live, rows = [p for p in pillars if p["in_score"]], []
    for p in live:
        w = sum(m["weight_in_pillar"] for m in p["metrics"] if m["score"] is not None)
        rows += [{"id": m["id"], "name": m["name"], "pillar": p["name"], "score": m["score"],
                  "points": num(m["weight_in_pillar"] / w / len(live) * (m["score"] - 5))}
                 for m in p["metrics"] if m["score"] is not None]
    return sorted(rows, key=lambda r: r["points"])


def override_conditions(S, core, o, t):
    """Where each leg of an override stands. Thresholds as in riskscore_v3.override_flags; dropped if they ever disagree with it."""
    e2, b1 = core["scores"]["E2"][t], core["scores"]["B1"][t]
    if o == "O1":
        legs = [("Baa spread 63-day change in its widest 20% (E2 score at or below 2.0)", f"E2 score {e2:.2f}", e2 <= 2.0),
                ("S&P 500 below its 200-day average", f"{core['vals']['T2'][t]:+.1f}% vs average", S["aux"]["SPX_below_200"][t] == 1)]
    else:
        p = S["dgs10_pct"][t]
        legs = [("Core CPI 3m pace in its top 20% (B1 score at or below 2.0)", f"B1 score {b1:.2f}", b1 <= 2.0),
                ("10y Treasury 63-day rise in its top 20%", f"percentile {100 * p:.0f}", p >= 0.8)]
    if all(x[2] for x in legs) != bool(core["flags"][o][t] == 1):
        return []
    return [{"text": a, "now": b, "met": bool(c)} for a, b, c in legs]


def gauge_point(comp, band, t):
    s = comp.get(t)
    if s is None or not np.isfinite(s):
        return None
    return {"date": day(t), "score": num(s), "gauge": num(s * 10, 1), "label": GAUGE_LABELS[rs.band_of(s)], "stance": rs.stance_name(band[t])}


def context_series(key, t):
    """Extra free series, shown next to v3.4's own metrics and never scored. A failure here does not stop the build."""
    out = []

    def add(id_, name, note, source, url, lag_days, nd, unit, fetch):
        row = {"id": id_, "name": name, "note": note, "source": source, "source_url": url, "available": False}
        try:
            s = fetch()
            s = s[s.index + pd.Timedelta(days=lag_days) <= t]
            if not len(s) or (t - s.index[-1]).days > 30:
                raise RuntimeError("no recent observation")
            win = s[s.index > t - pd.DateOffset(years=10)]
            d = s.iloc[-1] - s.iloc[-2]
            row.update(available=True, value=num(s.iloc[-1], nd), value_text=f"{s.iloc[-1]:.{nd}f}{unit}", change_text=f"{d:+.{nd}f}{' pp' if unit == '%' else unit}",
                       direction=direction(d, 0.5 * 10 ** -nd), pct_10y=num(rs.pct_rank(win, s.iloc[-1]), 1), window_start=day(win.index[0]),
                       observed=day(s.index[-1]),
                       spark=[num(x, nd) for x in s.iloc[-52:]])
        except Exception as e:  # noqa: BLE001
            print(f"  ! context {id_}: {type(e).__name__}; shown as not available")
        out.append(row)

    def cot(code):
        q = {"$select": "report_date_as_yyyy_mm_dd,open_interest_all,noncomm_positions_long_all,noncomm_positions_short_all",
             "$where": f"cftc_contract_market_code='{code}'", "$order": "report_date_as_yyyy_mm_dd", "$limit": "5000"}
        df = pd.DataFrame(json.loads(rs.http_get(COT_API + urllib.parse.urlencode(q))))
        x = df.drop(columns="report_date_as_yyyy_mm_dd").apply(pd.to_numeric, errors="coerce")
        x.index = pd.to_datetime(df["report_date_as_yyyy_mm_dd"])
        return (100 * (x["noncomm_positions_long_all"] - x["noncomm_positions_short_all"]) / x["open_interest_all"]).dropna()
    for sid, name, note, src in CONTEXT_FRED:       # weekly to Friday, released the following Wednesday
        add(sid, name, note, src, FRED_URL + sid, 5, 2, "",
            lambda sid=sid: rs.fred_observations(sid, key, False) if key else rs.fred_csv(sid))
    for code, name, note in CONTEXT_COT:            # Tuesday positions, released Friday
        add(f"COT-{code}", name, note, f"CFTC Commitments of Traders, contract {code}", COT_URL, 3, 1, "%", lambda code=code: cot(code))
    return out


def history_vs_today(cvh):
    """current_vs_history.csv with the raw levels of licensed metrics blanked."""
    rows = []
    for r in cvh.to_dict("records"):
        lic = any(r["item"].startswith(f"{i} value") for i in RESTRICTED)
        raw = ("today", "history_min", "history_median", "history_max")
        rows.append({k: (None if lic and k in raw else (num(v) if isinstance(v, float) else v)) for k, v in r.items()} | {"withheld": lic})
    return rows


def near_today(v, band=0.25):
    """Completed 10-year windows that started at a CAPE earnings yield close to today's (context, not part of v3.4)."""
    now = v["ey_pct"][-1]
    hit = [(m, r) for m, e, r in zip(v["months"], v["ey_pct"], v["fwd_10y_real_ann_pct"]) if r is not None and abs(e - now) <= band]
    r = [x for _, x in hit]
    return {"band_pp": band, "months": len(hit), **({"first": hit[0][0], "last": hit[-1][0], "mean": num(np.mean(r), 1),
                                                     "min": min(r), "max": max(r)} if hit else {})}


def build_payload(S, core, out, dec, rep, key, friday):
    with open(os.path.join(out, "current_reading.json")) as f:
        reading = json.load(f)
    with open(os.path.join(out, "manifest.json")) as f:
        man = json.load(f)
    cvh = pd.read_csv(os.path.join(out, "current_vs_history.csv"))
    tech = pd.read_csv(os.path.join(out, "technicals_weekly.csv"), parse_dates=["date"], index_col="date")
    val = pd.read_csv(os.path.join(out, "valuation_context_monthly.csv"), parse_dates=["month", "public_date"])
    fwd = pd.read_csv(os.path.join(out, "forward_returns_by_bucket.csv"))
    t = pd.Timestamp(reading["as_of"])

    sel, fro = reading["selection"], dec["selection"]
    if (sel["pillars"], sel["momentum"], sel["overrides"]) != (fro["selected_pillars"], fro["momentum"], fro["overrides"]):
        raise BuildError(f"In-sample selection {sel} no longer matches the frozen v3.4 selection {fro}. Not publishing.")
    if reading["action"]["tilt_enabled"] or dec["tilt_enabled"] or reading["mode"] != "full":
        raise BuildError("Expected a real-data run with the tilt off.")

    comp, band = core["comp"], core["band"]
    pillars, pser = build_pillars(S, core, reading, cvh, dec, rep, t)
    stale = [m["id"] for p in pillars for m in p["metrics"] if m["stale"]]
    px_date = min(S["raw"][k].index.max() for k in rs.INDICES)
    notices = []
    if stale:
        notices.append(f"Stale inputs: {', '.join(stale)}.")
    if t < friday:
        notices.append(f"No score for {day(friday)}: coverage was below 60%. Showing {day(t)}.")
    if px_date < friday:
        notices.append(f"Latest index close is {day(px_date)}, not Friday {day(friday)} (market holiday or late data).")

    prevw = t - pd.Timedelta(weeks=1)
    idx_rows = []
    for k in rs.INDICES:
        cells = {tid: {"text": show(c["value"], SOURCES[tid][5]), "score": c["score"],
                       "score_change_1w": num(c["score"] - tech.at[prevw, f"{k}_{tid}_score"])}
                 for tid, c in reading["technicals"]["by_index"][k].items()}
        close = S["px"][k]
        idx_rows.append({"id": k, "name": INDEX_NAMES[k], "close": num(close[t]), "change_1w_pct": num((close[t] / close[prevw] - 1) * 100, 1),
                         "above_200dma": reading["action"][f"{k}_above_200dma"], "cells": cells})
    flags = core["flags"]
    ov = []
    for o, d in reading["overrides"].items():
        past = flags.index[(flags[o] == 1) & (flags.index <= t)]
        ov.append({"id": o, **d, "cap": rs.BAND_NAMES[rs.OVERRIDES[o]["cap"]], "last_active": day(past[-1]) if len(past) else None,
                   "conditions": override_conditions(S, core, o, t)})

    latest = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "as_of": day(t), "price_date": day(px_date),
        "version": reading["version"], "mode": reading["mode"], "notices": notices,
        "headline": {**gauge_point(comp, band, t), "change_13week": reading["core"]["change_13week"], "coverage": reading["core"]["coverage"],
                     "action_stance": reading["action"]["stance"], "percentile": reading["percentile_rank"],
                     "history_starts": man["first_score"], "equity_weight": reading["action"]["equity_weight"],
                     "comparisons": [{"name": n, **(gauge_point(comp, band, t - pd.Timedelta(weeks=w)) or {})} for n, w in LOOKBACKS]},
        "bands": [{"label": g, "stance": s, "from": a, "to": b} for g, s, a, b in
                  zip(GAUGE_LABELS, rs.BAND_NAMES, [0] + [e * 10 for e in rs.BAND_EDGES], [e * 10 for e in rs.BAND_EDGES] + [100])],
        "hysteresis": rs.HYSTERESIS * 10,
        "validation": {**{k: dec[k] for k in ("status", "tilt_enabled", "trusted_pillars", "untrusted_selected_pillars", "decided_utc",
                                              "gate_sha256", "valuation_context_credible")},
                       "selected_pillars": fro["selected_pillars"], "momentum": fro["momentum"],
                       "oos_ic_spx": rep["composite"]["OOS_IC_SPX"], "oos_ic_ndx": rep["composite"]["OOS_IC_NDX"],
                       "oos_ic_mean": rep["composite"]["OOS_IC_mean"], "composite_pass": rep["composite"]["PASS"]},
        "pillars": pillars, "drivers": drivers(pillars), "overrides": ov,
        "technicals": {"pillar": reading["technicals"]["pillar"], "indices": idx_rows, "vix_vix3m": reading["technicals"]["vix_vix3m"],
                       "source": YAHOO[0], "source_url": YAHOO[1], "price_date": day(px_date)},
        "context": context_series(key, t),
        "valuation": {**reading["valuation_context"], "source": "Robert Shiller data via datasets/s-and-p-500", "source_url": SHILLER_URL},
        "today_vs_history": history_vs_today(cvh),
        "forward_returns": json.loads(fwd.to_json(orient="records")),
        "manifest": {k: man[k] for k in ("version", "run_utc", "code_sha256", "gate_sha256", "first_score", "score_weeks", "index_first_dates")},
    }

    h = comp[comp.notna()].index
    h = h[h <= t]
    arr = lambda s, nd=2: [num(x, nd) for x in s.reindex(h)]  # noqa: E731
    r5 = h[h > t - pd.DateOffset(years=5)]
    arr5 = lambda s, nd=2: [num(x, nd) for x in s.reindex(r5)]  # noqa: E731
    history = {
        "as_of": day(t), "frequency": "weekly (Friday)",
        "source": "Risk score v3.4; index closes from Yahoo Finance (price only, no dividends)",
        "dates": [day(d) for d in h], "score": arr(comp), "gauge": arr(comp * 10, 1),
        "band": [int(x) for x in band.reindex(h)], "action_band": [int(x) for x in core["action"].reindex(h)],
        "change_13week": arr(comp.diff(S["chg"])), "change_13week_sd": num(comp.diff(S["chg"]).std()), "pillars": {p: arr(s) for p, s in pser.items()},
        "SPX": arr(S["px"]["SPX"]), "NDX": arr(S["px"]["NDX"]), "RUT": arr(S["px"]["RUT"]),
        "recent": {"dates": [day(d) for d in r5], **{f"{k}_{c}": arr5(tech[f"{k}_{c}"], 1) for k in rs.INDICES for c in ("T2", "T4")},
                   "technicals_pillar": arr5(tech["technicals_pillar"]), "vix_vix3m": arr5(core["vals"]["T6"], 3), "cftc_spx": arr5(core["vals"]["G1"], 1)},
    }
    val = val[(val["public_date"] <= t) & val["cape"].notna()]
    col = lambda c, nd: [num(x, nd) for x in val[c]]  # noqa: E731
    valuation = {"as_of": day(t), "source": latest["valuation"]["source"], "months": [day(d)[:7] for d in val["month"]], "cape": col("cape", 1),
                 "ey_pct": col("ey_pct", 2), "ecy_pct": col("ecy_pct", 2),
                 # blank the forward window where it had not finished on the as-of date
                 "fwd_10y_real_ann_pct": [num(x, 1) if pd.notna(e) and pd.Timestamp(e) <= t else None
                                          for x, e in zip(val["fwd_10y_real_ann_pct"], val["fwd_10y_window_end"])]}
    latest["valuation"]["near_today"] = near_today(valuation)
    return latest, history, valuation


# ------------------------------------------------------------------------------------------------
# Writing
# ------------------------------------------------------------------------------------------------
DOC_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><link rel="stylesheet" href="assets/style.css"><script src="assets/theme.js"></script></head>
<body><main class="doc"><p><a href="./">&larr; Dashboard</a> &middot; <a href="{raw}">Original Markdown file</a></p>
{body}
</main></body></html>
"""


def write_docs(docs, payloads, out, key):
    """Write to a temporary folder, check it, then copy over docs/, so a failed check never half-updates the site."""
    import markdown
    with tempfile.TemporaryDirectory() as tmp:
        for d in ("data", "img"):
            os.makedirs(os.path.join(tmp, d))
        for name, obj in payloads.items():
            with open(os.path.join(tmp, "data", name), "w") as f:
                json.dump(obj, f, allow_nan=False, indent=1 if name == "latest.json" else None, separators=None if name == "latest.json" else (",", ":"))
        for c in CHARTS:
            shutil.copyfile(os.path.join(out, c), os.path.join(tmp, "img", c))
        for f in ("validation_decision.json", "validation_report.json"):
            shutil.copyfile(os.path.join(FROZEN_DIR, f), os.path.join(tmp, "data", f))
        for src, stem, title in ((os.path.join(ROOT, "PREREGISTRATION.md"), "PREREGISTRATION", "Pre-registration - risk score v3.4"),
                                 (os.path.join(FROZEN_DIR, "validation_report.md"), "validation_report", "Validation report - risk score v3.4")):
            shutil.copyfile(src, os.path.join(tmp, stem + ".md"))
            with open(src) as f:
                body = markdown.markdown(f.read(), extensions=["tables", "fenced_code", "sane_lists"])
            body = body.replace("<table>", '<div class="scroll"><table>').replace("</table>", "</table></div>")
            with open(os.path.join(tmp, stem.lower() + ".html"), "w") as f:
                f.write(DOC_PAGE.format(title=title, raw=stem + ".md", body=body))
        check_public(tmp, payloads["latest.json"], key)
        shutil.copytree(tmp, docs, dirs_exist_ok=True)
    page = os.path.join(ROOT, "docs")
    if os.path.realpath(docs) != os.path.realpath(page):      # another folder needs the hand-written page as well
        shutil.copyfile(os.path.join(page, "index.html"), os.path.join(docs, "index.html"))
        shutil.copytree(os.path.join(page, "assets"), os.path.join(docs, "assets"), dirs_exist_ok=True)
    for d, _, files in os.walk(docs):               # the temporary folder is private; Pages needs world-readable files
        os.chmod(d, 0o755)
        for f in files:
            os.chmod(os.path.join(d, f), 0o644)
    open(os.path.join(docs, ".nojekyll"), "w").close()


def check_public(folder, latest, key):
    for p in latest["pillars"]:
        for m in p["metrics"]:
            if m["id"] in RESTRICTED and any(m[k] is not None for k in ("value", "value_text", "value_change_text")):
                raise BuildError(f"Licensed raw value for {m['id']} would be published.")
    for r in latest["today_vs_history"]:
        if any(r["item"].startswith(f"{i} value") for i in RESTRICTED) and any(r[k] is not None for k in ("today", "history_min", "history_median", "history_max")):
            raise BuildError("Licensed raw history would be published.")
    for d, _, files in os.walk(folder):
        for f in files:
            with open(os.path.join(d, f), "rb") as fh:
                if key and key.encode() in fh.read():
                    raise BuildError(f"API key found in {f}.")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the public dashboard (docs/) from risk score v3.4")
    ap.add_argument("--asof", default=None, help="a past Friday, YYYY-MM-DD (default: the latest completed Friday)")
    ap.add_argument("--out", default=os.path.join(ROOT, "out_site"), help="working folder for the weekly run (git-ignored)")
    ap.add_argument("--docs", default=os.path.join(ROOT, "docs"))
    ap.add_argument("--data-dir", default=os.path.join(ROOT, "data"))
    ap.add_argument("--refresh", action="store_true", help="ignore the download cache")
    a = ap.parse_args(argv)
    dec, rep = check_frozen()
    key = os.environ.get("FRED_API_KEY")
    if not key:
        raise BuildError("FRED_API_KEY is not set. Without it v3.4 falls back to revised data, which must not be published.")
    friday = pd.Timestamp(a.asof) if a.asof else latest_friday()
    if friday.weekday() != 4 or friday > latest_friday():
        raise BuildError("--asof must be a completed Friday.")
    print(f"Building for Friday {day(friday)}")
    preflight(key, a.data_dir, friday, a.refresh)
    S, core = run_weekly(a.out, a.data_dir, friday)
    latest, history, valuation = build_payload(S, core, a.out, dec, rep, key, friday)
    write_docs(a.docs, {"latest.json": latest, "history.json": history, "valuation.json": valuation}, a.out, key)
    h = latest["headline"]
    print(f"docs/ built: {h['date']}  gauge {h['gauge']:.1f}/100 ({h['label']})  core {h['score']:.2f} ({h['stance']})")
    for n in latest["notices"]:
        print("NOTICE:", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
