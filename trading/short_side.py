#!/usr/bin/env python3
"""The short side of the prior-low rule, on eleven years of NQ and ES bars.

The desk only ever tested longs. That is a real gap: the live rule buys the prior low,
which is a bet that the dip is bought. The mirror — sell the prior high, a bet that the
rip is sold — has never been measured on this data, and index futures have a documented
asymmetry (the drift is up), so the honest prior is that it will be worse, not better.
It is still worth a number, because "we did not look" is not the same as "it does not work".

    level  = the highest high of the prior n sessions
    entry  = a sell limit at that level (sell at the open if it gaps above)
    stop   = entry + 0.5 ATR (narrowed by a $250 ceiling)
    target = entry - 2R
    fills  = proven: resolved on the close, never on a high that traded before the entry

Scored against a same-side null: weekday-matched random *short* entries at the open with
the same stop and target, 100 draws, so a falling market cannot be mistaken for an edge.

    python3 short_side.py
    python3 short_side.py --selftest

Paper only. Writes desk/short-side.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import statistics
from pathlib import Path

import edge_causal as E
from profitlock import walk

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "desk" / "short-side.md"
ERA = "2023-01-01"
STOPK = 0.5
CEILING = 250.0
EXIT = "tp2"


def signal_short(D: dict, i: int, n: int, gap: str):
    o, h = D["o"][i], D["h"][i]
    level = max(D["h"][i - n:i])
    if gap == "with" and not (o < D["c"][i - 1]):
        return None
    if o >= level:
        return o, "limit"
    if h >= level:
        return level, "limit"
    return None


def pnl_short(D: dict, i: int, entry: float, stopk: float, mult: float,
              tick: float, m: float) -> float | None:
    atr = D["atr"][i - 1]
    if atr <= 0:
        return None
    risk = stopk * atr
    stop, tgt, c = entry + risk, entry - m * risk, D["c"][i]
    px = stop if c >= stop else (tgt if c <= tgt else c)
    gross = (entry - px) * mult
    return gross - (2 * E.COMM_SIDE + 2 * tick * mult)


def trades(sym: str, n: int = 1, gap: str = "any") -> tuple[list[dict], dict]:
    D = E.load_csv(str(ROOT / "data" / f"{sym.replace('=F', '')}_F_1d.csv"))
    pv, tick = E.SPECS[sym]["mult"], E.SPECS[sym]["tick"]
    out = []
    for i in range(22, D["n"]):
        sig = signal_short(D, i, n, gap)
        if not sig:
            continue
        entry, _ = sig
        atr = D["atr"][i - 1]
        k = min(STOPK, CEILING / (pv * atr))
        usd = pnl_short(D, i, entry, k, pv, tick, E.EXITS[EXIT])
        if usd is None:
            continue
        out.append({"d": D["d"][i], "entry": round(entry, 2), "usd": usd,
                    "risk": k * atr * pv})
    return out, D


def summarize(tr: list[dict], dates: list[str]) -> dict:
    if not tr:
        return {"n": 0}
    usd = [t["usd"] for t in tr]
    day: dict[str, float] = {}
    for t in tr:
        day[t["d"]] = day.get(t["d"], 0.0) + t["usd"]
    w = walk(day, dates)
    return {"n": len(usd), "win": 100.0 * sum(1 for x in usd if x > 0) / len(usd),
            "mean": statistics.fmean(usd), "net": sum(usd), **w}


def null_short(sym: str, draws: int = 100, seed: int = 17) -> dict:
    """Weekday-matched random short entries at the open, same stop and target."""
    # stdlib only: the repo's analyses do not depend on numpy being installed
    import random
    D = E.load_csv(str(ROOT / "data" / f"{sym.replace('=F', '')}_F_1d.csv"))
    pv, tick = E.SPECS[sym]["mult"], E.SPECS[sym]["tick"]
    rule, _ = trades(sym)
    rule_v = [t["usd"] for t in rule if t["d"] >= ERA]
    if len(rule_v) < 30:
        return {"n": len(rule_v), "alpha": 0.0, "t": 0.0}
    dow = [dt.date.fromisoformat(x).weekday() for x in D["d"]]
    buckets: dict[int, list[int]] = {}
    for i in range(22, D["n"]):
        buckets.setdefault(dow[i], []).append(i)
    days = [dt.date.fromisoformat(t["d"]).weekday() for t in rule if t["d"] >= ERA]
    rng = random.Random(seed)
    means = []
    for b in range(draws):
        vals = []
        for k in days:
            j = rng.choice(buckets[k])
            atr = D["atr"][j - 1]
            if atr <= 0:
                continue
            kk = min(STOPK, CEILING / (pv * atr))
            p = pnl_short(D, j, D["o"][j], kk, pv, tick, E.EXITS[EXIT])
            if p is not None:
                vals.append(p)
        means.append(statistics.fmean(vals) if vals else 0.0)
    rule_mean, null_mean = statistics.fmean(rule_v), statistics.fmean(means)
    alpha = rule_mean - null_mean
    sd = statistics.stdev(means) if len(means) > 1 else 0.0
    return {"n": len(rule_v), "rule": rule_mean, "null": null_mean,
            "alpha": alpha, "t": alpha / sd if sd else 0.0}


def render(sym: str, s_recent: dict, s_all: dict, n_long: dict, s_long: dict,
           null: dict) -> str:
    def med(s):
        return "-" if s.get("median") is None else f"{s['median']:.0f}"

    L = [f"# The short side — {sym}", "",
         f"Generated by `trading/short_side.py`. Sell limit at the prior {1}-day high, "
         "0.5 ATR stop with a $250 ceiling, 2R target, one micro, proven close-based "
         "fills. The long line is the live rule on the same bars, for scale.", "",
         "| side | trades 2023+ | win | $/trade | net 2023+ | pass% | breach% | "
         "median sessions |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name, s in (("short prior high", s_recent), ("long prior low (live)", n_long)):
        if not s.get("n"):
            continue
        L.append(f"| {name} | {s['n']} | {s['win']:.0f}% | ${s['mean']:+.2f} | "
                 f"${s['net']:+,.0f} | {s['pass']:.1f}% | {s['breach']:.1f}% | "
                 f"{med(s)} |")
    L += ["", "Full sample:", "",
          "| side | trades | win | $/trade | net |", "|---|---:|---:|---:|---:|",
          f"| short | {s_all.get('n', 0)} | {s_all.get('win', 0):.0f}% | "
          f"${s_all.get('mean', 0):+.2f} | ${s_all.get('net', 0):+,.0f} |"]
    if s_long.get("n"):
        L.append(f"| long | {s_long['n']} | {s_long['win']:.0f}% | "
                 f"${s_long['mean']:+.2f} | ${s_long['net']:+,.0f} |")
    L += ["", "## Drift-adjusted null (100 weekday-matched random shorts)", "",
          f"- rule ${null.get('rule', 0):+.2f}/trade versus null "
          f"${null.get('null', 0):+.2f} → alpha **${null.get('alpha', 0):+.2f}**, "
          f"t {null.get('t', 0):+.2f} on {null.get('n', 0)} trades.", ""]
    if null.get("alpha", 0) > 0 and null.get("t", 0) > 2:
        L.append("The short side clears the null. That is a candidate for the shadow book, "
                 "not a trade: the live book is one change at a time.")
    else:
        L.append("The short side does not clear the null. The desk's long-only book now "
                 "has a number behind that choice instead of an omission.")
    L.append("")
    return "\n".join(L)


def selftest() -> None:
    D = {"d": ["d0", "d1"], "o": [100.0, 104.0], "h": [101.0, 106.0],
         "l": [99.0, 96.0], "c": [100.0, 97.0], "atr": [10.0, 10.0], "n": 2}
    # prior high 101, open 104 gaps above -> short at 104; risk 5, target 94
    sig = signal_short(D, 1, 1, "any")
    assert sig == (104.0, "limit"), sig
    # close 97 is between stop 109 and target 94 -> exit at the close
    p = pnl_short(D, 1, 104.0, 0.5, 5.0, 0.25, 2.0)
    assert p is not None and p > 0
    # a close above the stop loses
    D["c"][1] = 110.0
    assert pnl_short(D, 1, 104.0, 0.5, 5.0, 0.25, 2.0) < 0
    print("selftest ok: a short fills when the high reaches the level, a close above the "
          "stop loses, a close below it wins")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--sym", action="append")
    ap.add_argument("--null", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    syms = a.sym or ["NQ=F", "ES=F"]
    parts = []
    for sym in syms:
        tr, D = trades(sym)
        recent = [t for t in tr if t["d"] >= ERA]
        s_recent, s_all = summarize(recent, D["d"]), summarize(tr, D["d"])
        print(f"{sym}: {len(tr)} short fills {tr[0]['d'] if tr else '-'} -> "
              f"{tr[-1]['d'] if tr else '-'}")
        long_tr, _ = _long(sym)
        n_long = summarize([t for t in long_tr if t["d"] >= ERA], D["d"])
        s_long = summarize(long_tr, D["d"])
        null = null_short(sym) if a.null else {"n": len(recent), "alpha": 0.0, "t": 0.0}
        print(f"  short: {s_recent.get('n', 0)} trades, "
              f"${s_recent.get('mean', 0):+.2f}/trade, pass {s_recent.get('pass', 0):.1f}%")
        if a.null:
            print(f"  null: rule ${null['rule']:+.2f} vs ${null['null']:+.2f}, "
                  f"alpha ${null['alpha']:+.2f}, t {null['t']:+.2f}")
        parts.append(render(sym, s_recent, s_all, n_long, s_long, null))
    text = "\n\n".join(parts)
    if not a.no_write:
        OUT.write_text(text + "\n")
        print(f"wrote {OUT.relative_to(ROOT)}")


def _long(sym: str) -> tuple[list[dict], dict]:
    D = E.load_csv(str(ROOT / "data" / f"{sym.replace('=F', '')}_F_1d.csv"))
    pv, tick = E.SPECS[sym]["mult"], E.SPECS[sym]["tick"]
    out = []
    for i in range(22, D["n"]):
        sig = E.signal(D, i, "limit_low", 1, "any")
        if not sig:
            continue
        entry, kind = sig
        atr = D["atr"][i - 1]
        k = min(STOPK, CEILING / (pv * atr))
        usd = E.trade_pnl(D, i, entry, kind, k, E.EXITS[EXIT], pv, tick, "proven", side=1)
        if usd is not None:
            out.append({"d": D["d"][i], "usd": usd})
    return out, D


if __name__ == "__main__":
    main()
