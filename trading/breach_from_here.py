#!/usr/bin/env python3
"""How close is this account to dead, from the balance it actually has?

The desk publishes a pass rate over 2023+ — 63.1% at 2R — and the owner's real question is
a different one: given $856 of room, a $250 stop and the leg's own distribution of trades,
what happens next? Those two numbers are not the same and one of them is much more useful on
a Monday morning.

This simulates the actual race from the current ledger state:

    balance   $25,106.98
    peak      $25,250.71   ->  floor $24,250.71 (end-of-day trailing, locks at $25,100)
    target    +$1,250, with the 50% consistency add-on

using the leg's own 2023+ trades resampled with replacement, one draw per traded session at
the leg's measured 43.8% hit rate. It reports P(pass), P(breach), the horizon at which
breach risk is already material, and the distribution of drawdown before either happens.

    python3 breach_from_here.py            # writes desk/breach-from-here.md
    python3 breach_from_here.py --paths 50000
    python3 breach_from_here.py --selftest

Paper only, read-only. It reads the live ledger for the balance and the ES book for the rule.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
from pathlib import Path

import edge_causal as E
import exits_cons as X

ROOT = Path(__file__).resolve().parent
DESK = ROOT / "desk"
LEDGER = DESK / "live-ledger-es-pdlow1-anygap-05atr-tp2.json"
OUT = DESK / "breach-from-here.md"
ERA = "2023-01-01"
PATHS = 20000
SEED = 20261207
HORIZON = 240


def state_from_ledger(path: Path = LEDGER) -> dict:
    s = json.loads(path.read_text())
    bal = E.START_BAL + s.get("equity", 0.0)
    peak = s.get("peak_eod", E.START_BAL)
    floor = (max(peak - E.MAX_LOSS, E.LOCK_AT) if peak >= E.LOCK_TRIGGER
             else peak - E.MAX_LOSS)
    return {"balance": bal, "peak": peak, "floor": floor, "room": bal - floor,
            "equity": s.get("equity", 0.0), "largest_day": s.get("largest_day", 0.0),
            "n": len(s.get("ledger", []))}


def path(bal: float, peak: float, pool: list[float], p_trade: float,
         rng: random.Random, horizon: int = HORIZON,
         cushion: float = 0.0) -> dict:
    """One account walk from the current state; returns the outcome and its length."""
    largest = 0.0
    start = bal
    trough = bal
    for j in range(horizon):
        x = rng.choice(pool) if rng.random() < p_trade else 0.0
        bal += x
        trough = min(trough, bal)
        largest = max(largest, x)
        peak = max(peak, bal)
        floor = (max(peak - E.MAX_LOSS, E.LOCK_AT) if peak >= E.LOCK_TRIGGER
                 else peak - E.MAX_LOSS)
        if bal < floor:
            return {"outcome": "breach", "sessions": j + 1, "bal": bal,
                    "dd": trough - start}
        if bal - E.START_BAL >= E.TARGET and largest <= cushion + E.CONSISTENCY * (
                bal - E.START_BAL):
            return {"outcome": "pass", "sessions": j + 1, "bal": bal,
                    "dd": trough - start}
    return {"outcome": "unfinished", "sessions": horizon, "bal": bal,
            "dd": trough - start}


def simulate(bal: float, peak: float, pool: list[float], p_trade: float,
             paths: int = PATHS, seed: int = SEED, horizon: int = HORIZON,
             cushion: float = 0.0) -> dict:
    rng = random.Random(seed)
    res = [path(bal, peak, pool, p_trade, rng, horizon, cushion) for _ in range(paths)]
    c = {"pass": 0, "breach": 0, "unfinished": 0}
    for r in res:
        c[r["outcome"]] += 1
    passed = sorted(r["sessions"] for r in res if r["outcome"] == "pass")
    by_h = {}
    for h in (20, 60, 120, 240):
        by_h[h] = 100.0 * sum(1 for r in res
                              if r["outcome"] == "breach" and r["sessions"] <= h) / paths
    bal = sorted(r["bal"] - E.START_BAL for r in res)
    dd = sorted(r["dd"] for r in res)
    q = lambda v, p: v[min(len(v) - 1, int(p * len(v)))]
    return {"paths": paths, "pass": 100.0 * c["pass"] / paths,
            "breach": 100.0 * c["breach"] / paths,
            "unfinished": 100.0 * c["unfinished"] / paths,
            "median_pass": statistics.median(passed) if passed else None,
            "breach_by": by_h, "bal_p05": q(bal, .05), "bal_med": q(bal, .50),
            "bal_p95": q(bal, .95), "dd_p05": q(dd, .05), "dd_med": q(dd, .50),
            "dd_p95": q(dd, .95)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", type=int, default=PATHS)
    ap.add_argument("--horizon", type=int, default=HORIZON)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return

    st = state_from_ledger()
    tr, D = X.trades("ES=F", "tp2")
    trades = [t for t in tr if t["d"] >= ERA]
    pool = [t["usd"] for t in trades]
    # the denominator is every session that existed, not the sessions that traded:
    # using the traded count made the hit rate 100% and doubled the simulated activity
    sessions = sum(1 for d in D["d"] if d >= ERA)
    p_trade = len(trades) / max(1, sessions)
    res = simulate(st["balance"], st["peak"], pool, p_trade, a.paths,
                   horizon=a.horizon)
    # the same walk at the means the other tools measured, because the daily engine's
    # +$30.91 is the optimistic reading of the exit (stop_audit.py, intraday_fill.py)
    SCENARIOS = [("close-resolved backtest (today's engine)", None),
                 ("stop triggers on the session low", 17.91),
                 ("tape-calibrated on NQ 1-minute", 6.13)]
    scen = []
    for name, mu in SCENARIOS:
        if mu is None:
            r = res
        else:
            shift = mu - statistics.fmean(pool)
            r = simulate(st["balance"], st["peak"], [x + shift for x in pool], p_trade,
                         a.paths, horizon=a.horizon)
        scen.append((name, mu, r))
    stops = int(st["room"] // 250.0)

    L = ["# From $%.2f of room: pass, breach, and when" % st["room"], "",
         "Generated by `trading/breach_from_here.py`. The desk's published pass rate is a "
         "distribution over every 2023+ starting session; this is the same walk started "
         "from the balance on disk today.", "",
         "| quantity | value |", "|---|---|",
         f"| balance | ${st['balance']:,.2f} |",
         f"| end-of-day floor | ${st['floor']:,.2f} |",
         f"| room above the floor | **${st['room']:,.2f}** |",
         f"| full stops the room absorbs | {stops} |",
         f"| settled trades so far | {st['n']} |",
         f"| evaluated on | {len(pool)} trades, 2023+, one micro, {100.0 * p_trade:.1f}% of "
         f"sessions traded |",
         f"| paths | {a.paths:,} x {a.horizon} sessions |", "",
         "## Outcome", "",
         "| outcome | share |", "|---|---:|",
         f"| pass (+$1,250, consistency held) | **{res['pass']:.1f}%** |",
         f"| breach (floor) | **{res['breach']:.1f}%** |",
         f"| neither within {a.horizon} sessions | {res['unfinished']:.1f}% |", ""]
    if res["median_pass"]:
        L.append(f"Conditional on passing, the median is {res['median_pass']:.0f} sessions.")
    L += ["", "## The same walk at the means the other tools measured", "",
          "The daily engine resolves the exit on the close, which `stop_audit.py` and "
          "`intraday_fill.py` both show is the optimistic reading. This is what the account "
          "looks like if the smaller numbers are the true ones.", "",
          "| world | $/trade | pass% | breach% | median sessions to pass |",
          "|---|---:|---:|---:|---:|"]
    for name, mu, r in scen:
        med = "-" if r["median_pass"] is None else f"{r['median_pass']:.0f}"
        m = statistics.fmean(pool) if mu is None else mu
        L.append(f"| {name} | ${m:+.2f} | {r['pass']:.1f}% | {r['breach']:.1f}% | {med} |")
    L += ["", "## When the floor would be hit", "",
          "| sessions from now | P(breached by then) |", "|---:|---:|"]
    for h, v in res["breach_by"].items():
        L.append(f"| {h} | {v:.1f}% |")
    L += ["", "## What the distribution looks like", "",
          "| statistic | 5th | median | 95th |", "|---|---:|---:|---:|",
          f"| change in balance after {a.horizon} sessions | ${res['bal_p05']:+,.0f} | "
          f"${res['bal_med']:+,.0f} | ${res['bal_p95']:+,.0f} |",
          f"| worst drawdown along the way | ${res['dd_p05']:+,.0f} | "
          f"${res['dd_med']:+,.0f} | ${res['dd_p95']:+,.0f} |", "",
          "## The number to keep in view", "",
          f"The room is {stops} full stops and some change. Three consecutive losing trades "
          f"at the $250 ceiling are ${3 * 250:,.0f}; four are ${4 * 250:,.0f}. The leg's own "
          f"record includes runs longer than that, which is why the breach share above is "
          "not zero at any horizon. This is the argument for trading one micro and for the "
          "floor-room ratchet in `sizer.py`, not an argument about edge.", "",
          "## Limits", "",
          "- Resampling the trade list assumes the trades are exchangeable with today's "
          "volatility. They are not: the list spans 2023-2026 and each trade's stop was "
          "narrowed to the $250 ceiling, so the dollars are comparable, but the tails are "
          "thinner than a genuinely bad week.",
          "- One draw per session at a fixed 43.8% hit rate ignores clustering (the leg's "
          "losses arrive in runs). The breach share is therefore a floor, not a ceiling.",
          "- The consistency cushion is modelled at $0, as everywhere else in the book.",
          ""]
    text = "\n".join(L)
    print(text)
    if not a.no_write:
        OUT.write_text(text + "\n")
        print(f"wrote {OUT.relative_to(ROOT)}")


def selftest() -> None:
    # a pool of flat trades never passes and never breaches
    r = simulate(25_100.0, 25_100.0, [0.0], 1.0, paths=20, horizon=10)
    assert r["unfinished"] == 100.0, r
    # a pool of pure losses breaches
    r2 = simulate(25_100.0, 25_100.0, [-250.0], 1.0, paths=20, horizon=10)
    assert r2["breach"] == 100.0 and r2["breach_by"][20] == 100.0, r2
    # a pool of pure wins passes
    r3 = simulate(25_100.0, 25_100.0, [400.0], 1.0, paths=20, horizon=10)
    assert r3["pass"] == 100.0, r3
    # the floor is the trailing one, not the start balance: a peak above the lock raises it
    st = state_from_ledger(Path(ROOT / "desk" / "live-ledger-es-pdlow1-anygap-05atr-tp2.json"))
    want = (max(st["peak"] - E.MAX_LOSS, E.LOCK_AT) if st["peak"] >= E.LOCK_TRIGGER
            else st["peak"] - E.MAX_LOSS)
    assert st["floor"] == want, st
    print("selftest ok: flat never resolves, losses breach, wins pass, and the floor trails "
          "the peak")


if __name__ == "__main__":
    main()
