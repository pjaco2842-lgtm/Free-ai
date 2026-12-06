#!/usr/bin/env python3
"""Replace "cut it after ten trades" with a number that can actually decide.

The desk wrote a ten-trade review trigger into the book. Measured against the leg's own
forward record it cannot work: 21 settled trades have a standard deviation of about $180,
so the standard error of the mean is about $39 and the smallest mean this sample could
distinguish from zero is about $65 a trade. The leg's measured edge is +$30.63. Ten
trades, or twenty-one, cannot separate that edge from noise in either direction, so a
"cut it after ten" rule fires on luck and calls it evidence.

This script states the rule the sample supports:

  * execution/bug check  -- unchanged and immediate. A missing stop, a fill outside the
                            ticket, a settlement that does not reconcile, a leg that is
                            not in the book: stop that day. That is not statistics.
  * edge check           -- no edge-based change before n trades, where n is the number
                            needed to detect the effect the desk cares about at 80%
                            power. Before that, the forward ledger's job is detection of
                            bugs, not measurement of edge.
  * retirement           -- one-sided: retire when the 95% upper bound on the mean is
                            below the book's break-even, at the required n.

    python3 power.py                 # the ledger's numbers and the written rule
    python3 power.py --effect 10     # sessions needed for a $10/trade effect
    python3 power.py --selftest

Paper only. Reads the live ledger; writes desk/stopping-rule.md.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DESK = ROOT / "desk"
LEDGER = DESK / "live-ledger-es-pdlow1-anygap-05atr-tp2.json"
OUT = DESK / "stopping-rule.md"

# two-sided 5% test, 80% power
Z_ALPHA = 1.959964
Z_POWER = 0.8416212
# the effect the desk is trying to detect: the leg's own measured edge, one micro
EFFECT = 30.63
# a $10/trade edge is the smallest the desk would still trade for; it needs a huge sample
SMALL_EFFECT = 10.0


def required_n(effect: float, sd: float, power: float = 0.80,
               alpha: float = 0.05) -> int:
    """Trades needed to detect `effect` at `power` with a two-sided `alpha` test."""
    if effect <= 0 or sd <= 0:
        raise ValueError("effect and sd must be positive")
    z_a = abs(_norm_ppf(alpha / 2))
    z_b = abs(_norm_ppf(1 - power))
    return math.ceil(((z_a + z_b) * sd / effect) ** 2)


def _norm_ppf(p: float) -> float:
    """Inverse normal CDF, Acklam's rational approximation (no scipy here)."""
    if not 0.0 < p < 1.0:
        raise ValueError(p)
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00)
    pl = 0.02425
    if p < pl:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
               ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    if p > 1 - pl:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
               ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    q = p - 0.5
    r = q * q
    return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / \
           (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)


def summarize(usd: list[float], effect: float = EFFECT) -> dict:
    n = len(usd)
    if n < 2:
        return {"n": n, "mean": (usd[0] if usd else 0.0), "sd": None, "se": None,
                "t": None, "lo": None, "hi": None, "need": None,
                "min_detectable": None}
    mean = statistics.fmean(usd)
    sd = statistics.stdev(usd)
    se = sd / math.sqrt(n)
    half = Z_ALPHA * se
    return {"n": n, "mean": mean, "sd": sd, "se": se, "t": mean / se,
            "lo": mean - half, "hi": mean + half,
            "need": required_n(effect, sd), "min_detectable": half}


def ledger_usd(path: Path = LEDGER) -> list[float]:
    if not path.exists():
        return []
    return [t["usd"] for t in json.loads(path.read_text()).get("ledger", [])]


def verdict(s: dict, effect: float = EFFECT) -> str:
    """The only three verdicts a sample this size can support, at this effect size."""
    if s["n"] < 2 or s["sd"] is None:
        return "collect more: fewer than two settled trades"
    need = required_n(effect, s["sd"])
    if s["n"] < need:
        lo = "" if s["lo"] is None else f" (95% CI ${s['lo']:+.2f} to ${s['hi']:+.2f})"
        return (f"**uninformative**{lo}: {s['n']} trades, {need} needed to detect "
                f"${effect:.2f}/trade. Do not change the leg on this record.")
    if s["hi"] < 0:
        return (f"**retire**: at n={s['n']} the 95% upper bound ${s['hi']:+.2f} is below "
                "zero, so the edge is negative at the required sample.")
    if s["lo"] > 0:
        return (f"**keep**: the 95% lower bound ${s['lo']:+.2f} is above zero at the "
                f"required sample of {need}.")
    return (f"**undecided but adequately sampled**: at n={need}, CI ${s['lo']:+.2f} to "
            f"${s['hi']:+.2f} still contains zero; keep one micro and let it run.")


def render(s: dict, effect: float = EFFECT, small: int | None = None) -> str:
    L = ["# The stopping rule, as a number", "",
         "Replaces the book's \"review after ten trades\" trigger. Generated by "
         "`trading/power.py`; reads the live ledger only.", ""]
    if s["n"] < 2:
        L += ["No settled trades yet; nothing to size a rule against.", ""]
        return "\n".join(L)
    L += ["| quantity | value |", "|---|---|",
          f"| settled trades | {s['n']} |",
          f"| mean | ${s['mean']:+.2f}/trade |",
          f"| standard deviation | ${s['sd']:.2f} |",
          f"| standard error of the mean | ${s['se']:.2f} |",
          f"| t | {s['t']:+.2f} |",
          f"| 95% CI on the mean | ${s['lo']:+.2f} to ${s['hi']:+.2f} |",
          f"| trades needed to detect ${effect:.2f}/trade at 80% power | "
          f"**{s['need']}** |",
          f"| smallest mean this sample can distinguish from zero | "
          f"${s['min_detectable']:.2f} |"]
    if small:
        L.append(f"| trades needed to detect ${SMALL_EFFECT:.0f}/trade | {small} |")
    L += ["", "## Verdict", "", verdict(s, effect), "", "## The written rule", "",
          "1. **Execution and bug check, immediate.** A missing or wrong stop, a fill "
          "outside the ticket, a settlement that does not reconcile to the order sheet, "
          "a leg that is not in the book: stand the leg down the same day and journal it. "
          "This is not a statistical question and the sample size does not apply.",
          f"2. **No edge-based change before {s['need']} settled trades.** Before that, the "
          "forward ledger detects bugs and measures execution; it does not measure edge.",
          "3. **Retirement is one-sided.** Retire when the 95% upper bound on the mean is "
          "below the book's break-even, at the required sample. Do not retire on the "
          "point estimate, on a fortnight, or on a written trigger that the sample cannot "
          "support.",
          "4. **A qualifying loss is not a reason to resize.** Resizing on a losing streak "
          "is the same error as resizing on a winning one; the size rule is the floor-room "
          "ratchet in `sizer.py`, not the recent P&L.",
          ""]
    return "\n".join(L)


def selftest() -> None:
    assert abs(_norm_ppf(0.975) - 1.959964) < 1e-5
    assert abs(_norm_ppf(0.2) + 0.8416212) < 1e-5
    # a $180 sd and a $30 effect need roughly 280 trades
    n = required_n(30.0, 180.0)
    assert 270 <= n <= 295, n
    assert required_n(10.0, 180.0) > required_n(30.0, 180.0)
    s = summarize([10.0, -10.0, 10.0, -10.0])
    assert s["n"] == 4 and abs(s["mean"]) < 1e-12
    # a $1 effect at that spread needs far more than 4 trades
    assert "uninformative" in verdict(s, 1.0), verdict(s, 1.0)
    big = summarize([40.0] * 10 + [-40.0] * 2)
    assert big["hi"] > 0
    print("selftest ok: the inverse normal matches its table, a $30 effect needs ~280 "
          "trades at $180 sd, and a 4-trade sample is called uninformative")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--effect", type=float, default=EFFECT)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    usd = ledger_usd()
    s = summarize(usd, a.effect)
    small = required_n(SMALL_EFFECT, s["sd"]) if s["sd"] else None
    text = render(s, a.effect, small)
    print(text)
    if not a.no_write:
        OUT.write_text(text + "\n")
        print(f"\nwrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
