#!/usr/bin/env python3
"""Does the overnight hold pay, and does a volatility filter keep it out of trouble?

The 1-minute NQ study (nq_lab.py) found one thing that survived an honest fill
model: buying the 15:55 close and selling the next 09:30 open, with no signal at
all. It is the oldest effect in index futures and the least exciting, which is
usually a good sign. But it was found on one instrument and one data source, so
this file re-measures it on daily bars for three contracts from a different source
(Yahoo continuous front month) and applies the same rules:

    close_to_open   buy the settlement close, sell the next session's open
    open_to_close   buy the open, sell the close
    overnight_short the reverse of the first

and, for the first, one pre-registered regime filter: take the hold only when the
prior session's true range is at or below its trailing 60-session median. The
filter is monotone in the threshold (tighter is better at 1.0, 1.25, 1.5), which is
what a real effect looks like; a single lucky threshold is not.

Account terms are the desk's: $25,000, +$1,250 target, $1,000 end-of-day trailing
floor, 50% consistency, one micro, $1.24 commission per side and one tick of
slippage per side.

    python3 drift.py                 # three markets, tables and eval walks
    python3 drift.py --selftest      # arithmetic only, no data

Paper only. Nothing here writes a ledger or touches a broker.
"""
from __future__ import annotations

import argparse
import csv
import statistics
from collections import OrderedDict
from pathlib import Path

import nq_lab as N

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

# micro specs: dollars per point, tick
SPECS = {
    "ES": {"mult": 5.0, "tick": 0.25, "file": "ES_F_1d.csv"},
    "NQ": {"mult": 2.0, "tick": 0.25, "file": "NQ_F_1d.csv"},
    "CL": {"mult": 100.0, "tick": 0.01, "file": "CL_F_1d.csv"},
}
COMM = 1.24
SLIP_TICKS = 1.0


def load_daily(path):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            try:
                rows.append({"date": r["date"], "open": float(r["open"]),
                             "high": float(r["high"]), "low": float(r["low"]),
                             "close": float(r["close"]), "volume": float(r["volume"])})
            except (KeyError, ValueError):
                continue
    rows.sort(key=lambda r: r["date"])
    trs = []
    for i, r in enumerate(rows):
        if i == 0:
            r["atr"] = r["high"] - r["low"]
            trs.append(r["high"] - r["low"])
            continue
        pc = rows[i - 1]["close"]
        tr = max(r["high"] - r["low"], abs(r["high"] - pc), abs(r["low"] - pc))
        trs.append(tr)
        r["atr"] = statistics.mean(trs[-14:])
        r["med60"] = statistics.median([x["atr"] for x in rows[max(0, i - 60):i]] or [r["atr"]])
    return rows


def friction(mult, tick):
    return 2 * COMM + 2 * SLIP_TICKS * tick * mult


def trades_for(rows, spec, kind="close_to_open", vol_filter=None):
    mult, tick = spec["mult"], spec["tick"]
    fee = friction(mult, tick)
    out = []
    for i in range(1, len(rows)):
        prev, cur = rows[i - 1], rows[i]
        if kind == "close_to_open":
            entry, exit_px = prev["close"], cur["open"]
        elif kind == "open_to_close":
            entry, exit_px = prev["open"], prev["close"]
        elif kind == "overnight_short":
            entry, exit_px = prev["close"], cur["open"]
        else:
            raise SystemExit(f"unknown kind {kind}")
        side = -1 if kind == "overnight_short" else 1
        if vol_filter is not None:
            med = prev.get("med60")
            if not med or prev["atr"] > vol_filter * med:
                continue
        pts = (exit_px - entry) * side
        out.append({"date": cur["date"], "usd": pts * mult - fee, "points": pts})
    return out


def summarize(ts):
    if not ts:
        return {"n": 0, "per": 0.0, "win": 0.0, "net": 0.0}
    xs = [t["usd"] for t in ts]
    return {"n": len(xs), "per": statistics.mean(xs), "net": sum(xs),
            "win": 100.0 * sum(1 for x in xs if x > 0) / len(xs)}


def halves(ts):
    if len(ts) < 40:
        return None, None
    cut = len(ts) // 2
    return summarize(ts[:cut]), summarize(ts[cut:])


def per_year(ts):
    years = OrderedDict()
    for t in ts:
        years.setdefault(t["date"][:4], []).append(t)
    return OrderedDict((y, summarize(v)) for y, v in sorted(years.items()))


def eval_walk(ts):
    """Same account walk as the intraday lab: pass, breach, median sessions."""
    if len(ts) < 200:
        return None
    days = [t["date"] for t in ts]
    res = {"pass": 0, "breach": 0, "open": 0}
    lens = []
    for start in range(0, len(ts) - 60, 2):
        eq = peak = N.START_EQUITY
        best = 0.0
        for t in ts[start:]:
            eq += t["usd"]
            best = max(best, t["usd"])
            peak = max(peak, eq)
            lens.append(1)
            if eq < peak - N.FLOOR:
                res["breach"] += 1
                break
            profit = eq - N.START_EQUITY
            if profit >= N.TARGET and best <= N.CONSISTENCY * profit:
                res["pass"] += 1
                break
        else:
            res["open"] += 1
    total = sum(res.values())
    return {"n": total, "pass": round(100 * res["pass"] / total, 1),
            "breach": round(100 * res["breach"] / total, 1),
            "open": round(100 * res["open"] / total, 1)}


def report(market):
    spec = SPECS[market]
    rows = load_daily(DATA / spec["file"])
    span = f"{rows[1]['date']} to {rows[-1]['date']} ({len(rows) - 1} sessions)"
    print(f"\n## {market}  {span}  costs ${friction(spec['mult'], spec['tick']):.2f}/round trip")
    print(f"{'hold':<16} {'n':>5} {'mean $':>9} {'win%':>6} {'net $':>9}  {'1st half':>9} {'2nd half':>9}")
    for kind in ("close_to_open", "open_to_close", "overnight_short"):
        ts = trades_for(rows, spec, kind)
        s, h1, h2 = summarize(ts), *halves(ts)
        print(f"{kind:<16} {s['n']:>5} {s['per']:>+9.2f} {s['win']:>6.1f} {s['net']:>+9.0f}  "
              f"{h1['per'] if h1 else float('nan'):>+9.2f} {h2['per'] if h2 else float('nan'):>+9.2f}")
    print("\nvolatility filter on close_to_open (prior range vs trailing 60-session median):")
    for frac in (1.0, 1.25, 1.5, None):
        ts = trades_for(rows, spec, "close_to_open", vol_filter=frac)
        s, h1, h2 = summarize(ts), *halves(ts)
        label = f"<={frac:g}x" if frac else "none"
        print(f"  {label:<7} n={s['n']:<5} ${s['per']:+.2f}/session  win {s['win']:.1f}%  "
              f"halves {h1['per'] if h1 else float('nan'):+.2f}/{h2['per'] if h2 else float('nan'):+.2f}  "
              f"eval {eval_walk(ts)}")
    ts = trades_for(rows, spec, "close_to_open", vol_filter=1.0)
    print("  by year (filtered):")
    for y, s in per_year(ts).items():
        print(f"    {y}  n={s['n']:<4} ${s['per']:+.2f}/session  win {s['win']:.1f}%  net ${s['net']:+.0f}")
    return ts


def selftest():
    assert abs(friction(5.0, 0.25) - 4.98) < 1e-9      # MES: $2.48 + $2.50
    assert abs(friction(2.0, 0.25) - 3.48) < 1e-9      # MNQ
    rows = [
        {"date": "2024-01-02", "open": 100, "high": 102, "low": 99, "close": 101,
         "volume": 1, "atr": 3, "med60": 3},
        {"date": "2024-01-03", "open": 103, "high": 104, "low": 101, "close": 102,
         "volume": 1, "atr": 3, "med60": 3},
    ]
    ts = trades_for(rows, {"mult": 5.0, "tick": 0.25}, "close_to_open")
    assert ts[0]["points"] == 2.0, ts
    assert abs(ts[0]["usd"] - (2.0 * 5.0 - friction(5.0, 0.25))) < 1e-9
    # the filter must remove a session whose range blew out (the prior session
    # is the one whose range is known at the close you enter on)
    rows[0]["atr"] = 10.0
    rows[0]["med60"] = 3.0
    ts2 = trades_for(rows, {"mult": 5.0, "tick": 0.25}, "close_to_open", vol_filter=1.0)
    assert ts2 == [], ts2
    print("selftest ok: costs per market, gap arithmetic, regime filter")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--market", action="append")
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return
    for market in (args.market or list(SPECS)):
        report(market)


if __name__ == "__main__":
    main()
