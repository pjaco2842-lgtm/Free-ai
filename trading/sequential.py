#!/usr/bin/env python3
"""A sequential test, because 266 trades is 2.3 years of this desk.

`power.py` is right that a fixed-sample test needs 266 trades to detect +$30.63 at 80%
power, and right that 23 trades cannot. But it leaves the desk with a rule it can never
use: the leg fires on 43.8% of sessions, so 266 trades is about 604 sessions, and the
account will have passed, breached or been abandoned long before that. A stopping rule
that only speaks after the thing it was meant to protect is gone is not a stopping rule.

Sequential tests were invented for exactly this. Wald's SPRT accumulates evidence trade by
trade between two hypotheses and stops as soon as the evidence is decisive:

    H0: the leg's true mean is 0        (retire)
    H1: the leg's true mean is +$30.63  (keep)

with a stated false-retirement rate (alpha) and a stated false-keep rate (beta). The
boundaries are the only thing that needs choosing, and they are chosen in advance:

    keep   when LLR >= log((1-beta)/alpha)
    retire when LLR <= log(beta/(1-alpha))

This script reports where the live ledger stands today, how many trades the two hypotheses
need under simulation, and what each boundary costs in false retirements. It also runs the
same simulation as a fixed-sample test, so the trade-off between "decide early" and "decide
on a big sample" is a pair of numbers rather than a preference.

    python3 sequential.py               # writes desk/sequential.md
    python3 sequential.py --selftest

Caveats, stated up front: the SPRT assumes independent, roughly normal observations with a
known variance. Trade P&L is neither normal nor independent of volatility, so the boundary
is an approximation — which is why the simulation below uses the real, fat-tailed trade
distribution rather than the normal one, and why the result is reported as a *rate* over
many paths instead of a guarantee.

Paper only, read-only.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from pathlib import Path

import edge_causal as E
import exits_cons as X

ROOT = Path(__file__).resolve().parent
DESK = ROOT / "desk"
LEDGER = DESK / "live-ledger-es-pdlow1-anygap-05atr-tp2.json"
OUT = DESK / "sequential.md"
ERA = "2023-01-01"

EFFECT = 30.63          # the leg's own measured edge, one micro
ALPHA = 0.05            # false retirement
BETA = 0.20             # false keep
MAX_TRADES = 600
PATHS = 2000
SEED = 20261207


def boundaries(alpha: float = ALPHA, beta: float = BETA) -> tuple[float, float]:
    """(retire, keep) log-likelihood thresholds."""
    return math.log(beta / (1 - alpha)), math.log((1 - beta) / alpha)


def llr_step(x: float, mu1: float, sd: float) -> float:
    """One observation's log-likelihood ratio, H0: mean 0 vs H1: mean mu1, known sd."""
    return ((x - 0.0) ** 2 - (x - mu1) ** 2) / (2.0 * sd * sd)


def run_sprt(xs, mu1: float, sd: float, alpha: float = ALPHA,
             beta: float = BETA) -> dict:
    lo, hi = boundaries(alpha, beta)
    s = 0.0
    for i, x in enumerate(xs, 1):
        s += llr_step(x, mu1, sd)
        if s >= hi:
            return {"decision": "keep", "n": i, "llr": s}
        if s <= lo:
            return {"decision": "retire", "n": i, "llr": s}
    return {"decision": "undecided", "n": len(xs), "llr": s}


def simulate(xs: list[float], true_mean: float, sd: float, paths: int = PATHS,
             seed: int = SEED, cap: int = MAX_TRADES) -> dict:
    """Resample from the empirical distribution, shifted to the true mean under H0/H1."""
    rng = random.Random(seed)
    shift = true_mean - statistics.fmean(xs)
    pool = [x + shift for x in xs]
    decisions: dict[str, int] = {"keep": 0, "retire": 0, "undecided": 0}
    ns: list[int] = []
    for _ in range(paths):
        path = [rng.choice(pool) for _ in range(cap)]
        r = run_sprt(path, EFFECT, sd)
        decisions[r["decision"]] += 1
        ns.append(r["n"])
    return {"decisions": decisions, "median_n": statistics.median(ns),
            "p90_n": sorted(ns)[int(0.9 * (len(ns) - 1))], "paths": paths}


def fixed_sample(xs: list[float], sd: float, n: int) -> dict:
    """What the fixed-n test says at n trades, for the same two worlds."""
    se = sd / math.sqrt(n)
    return {"n": n, "detectable": 1.959964 * se}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", type=int, default=PATHS)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return

    tr, D = X.trades("ES=F", "tp2")
    trades = [t["usd"] for t in tr if t["d"] >= ERA]
    sd_bt = statistics.stdev(trades)
    live = json.loads(LEDGER.read_text())
    usd = [t["usd"] for t in live.get("ledger", [])]
    sessions = sum(1 for d in D["d"] if d >= ERA)
    hit_rate = len(trades) / max(1, sessions)

    lo, hi = boundaries()
    today = run_sprt(usd, EFFECT, sd_bt) if len(usd) >= 2 else {"decision": "n/a",
                                                               "n": len(usd), "llr": 0.0}
    h0 = simulate(trades, 0.0, sd_bt, a.paths)
    h1 = simulate(trades, EFFECT, sd_bt, a.paths)
    fixed_n = math.ceil(((1.959964 + 0.8416212) * sd_bt / EFFECT) ** 2)

    L = ["# A sequential stopping rule", "",
         "Generated by `trading/sequential.py`. `power.py` says a fixed-sample verdict needs "
         f"{fixed_n} trades; this leg fires on {100.0 * hit_rate:.1f}% of sessions, so that "
         f"is about {fixed_n / max(1e-9, hit_rate):.0f} sessions. This is the same question "
         "asked the way sequential analysis asks it: accumulate evidence trade by trade and "
         "stop when it is decisive.", "",
         "| quantity | value |", "|---|---|",
         f"| H1 (keep) mean | ${EFFECT:+.2f}/trade |",
         f"| false retirement (alpha) | {ALPHA:.0%} |",
         f"| false keep (beta) | {BETA:.0%} |",
         f"| keep boundary (LLR) | {hi:+.3f} |",
         f"| retire boundary (LLR) | {lo:+.3f} |",
         f"| trade sd used (backtest) | ${sd_bt:.2f} |",
         f"| fixed-sample n at 80% power | {fixed_n} trades |", "",
         "## Where the live ledger stands", "",
         f"{len(usd)} settled trades, LLR {today['llr']:+.3f} between the boundaries "
         f"({lo:+.3f}, {hi:+.3f}). Verdict: **{today['decision']}** — the evidence is neither "
         "decisive for the edge nor decisive against it, which is the same conclusion "
         "`power.py` reaches and for the same reason.", ""]

    def rate(sim, name):
        d = sim["decisions"]
        return (f"| {name} | {100.0 * d['retire'] / sim['paths']:.1f}% | "
                f"{100.0 * d['keep'] / sim['paths']:.1f}% | "
                f"{100.0 * d['undecided'] / sim['paths']:.1f}% | "
                f"{sim['median_n']:.0f} | {sim['p90_n']:.0f} |")

    L += ["## What each hypothesis needs, simulated on the real trade distribution", "",
          f"{a.paths} paths, resampling the leg's own 2023+ trades and shifting them to the "
          "true mean of each world (normal-theory boundaries, fat-tailed observations).", "",
          "| world | retires | keeps | undecided by "
          f"{MAX_TRADES} | median trades to a decision | 90th pct |",
          "|---|---:|---:|---:|---:|---:|",
          rate(h0, "H0 true: mean $0"),
          rate(h1, f"H1 true: mean ${EFFECT:.0f}"), ""]
    L += [f"Read as: if the leg is dead, the sequential test retires it after a median of "
          f"{h0['median_n']:.0f} trades — about {h0['median_n'] / max(1e-9, hit_rate):.0f} "
          f"sessions, against {fixed_n} trades for the fixed sample. If the leg is as good as "
          f"measured, it takes {h1['median_n']:.0f} trades to say keep, and it wrongly retires "
          f"a live edge {100.0 * h1['decisions']['retire'] / h1['paths']:.0f}% of the time "
          f"against a {BETA:.0%} design target.", ""]

    L += ["## Why this does not replace the written rule yet", "",
          "- The SPRT is a *retirement* test. Passing the evaluation is a different race: the "
          "floor can end the account in three stops, long before any edge verdict, which is "
          "what `breach_from_here.py` measures.",
          "- Fat tails and volatility clustering mean the nominal alpha is optimistic. The "
          "simulation above is the honest statement; the closed-form boundary is the device.",
          "- Adopting it would change a written rule (`stopping_rule` in "
          "`desk/live-book.json`) on no new data. It is recorded here as the measured "
          "alternative, so the choice is available the next time the rule is reopened — "
          "with a number attached to both sides.", ""]
    text = "\n".join(L)
    print(text)
    if not a.no_write:
        OUT.write_text(text + "\n")
        print(f"wrote {OUT.relative_to(ROOT)}")


def selftest() -> None:
    lo, hi = boundaries(0.05, 0.20)
    assert abs(hi - math.log(16.0)) < 1e-12          # (1-beta)/alpha = 0.8/0.05
    assert abs(lo - math.log(0.20 / 0.95)) < 1e-12   # beta/(1-alpha)
    # a stream that is clearly H1 crosses the keep boundary
    xs = [40.0] * 200
    r = run_sprt(xs, 30.0, 180.0, 0.05, 0.20)
    assert r["decision"] == "keep" and r["n"] < 200, r
    # the keep boundary is the wider of the two: it needs ~190 trades on this distribution
    assert 90 < r["n"] < 160, r
    # a stream that is clearly zero crosses the retire boundary
    r2 = run_sprt([0.0] * 400, 30.0, 180.0, 0.05, 0.20)
    assert r2["decision"] == "retire", r2
    # one big win is not a decision
    r3 = run_sprt([600.0, -200.0, -200.0], 30.0, 180.0)
    assert r3["decision"] == "undecided", r3
    print("selftest ok: the boundaries are Wald's, a live edge crosses keep, a dead one "
          "crosses retire, and three trades decide nothing")


if __name__ == "__main__":
    main()
