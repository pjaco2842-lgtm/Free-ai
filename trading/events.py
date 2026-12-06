#!/usr/bin/env python3
"""Do session shape and the calendar change the live rule?

Everything the desk has measured treats every session as exchangeable. Three things say
they are not, and all three are free to test on data already on disk:

  * weekday          -- Monday and Friday sessions are not Tuesday's;
  * month position   -- the first and last sessions of a month carry flows the middle does
                        not (index rebalancing, window dressing);
  * half sessions    -- the early closes before Independence Day, Thanksgiving and
                        Christmas are short, thin sessions, and the session after them is
                        the first full one.

The rule is the live one: buy limit at the prior low, 0.5 ATR stop with a $250 ceiling,
2R target, one micro, proven fills. Each bucket is compared with the mean of all trades,
and a bucket is only worth acting on if its difference is large relative to its own
standard error. Nothing here is adopted; this is the measurement the conditioning idea
needed.

    python3 events.py
    python3 events.py --selftest

Paper only. Writes desk/events.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import math
import statistics
from pathlib import Path

import edge_causal as E

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "desk" / "events.md"
ERA = "2023-01-01"
STOPK, CEILING, EXIT = 0.5, 250.0, "tp2"


# ------------------------------------------------------------------ the calendar
def _nth_weekday(year: int, month: int, week: int, weekday: int) -> dt.date:
    """The `week`-th `weekday` (Mon=0) of a month; week=-1 means the last one."""
    if week > 0:
        d = dt.date(year, month, 1)
        d += dt.timedelta(days=(weekday - d.weekday()) % 7)
        return d + dt.timedelta(days=7 * (week - 1))
    d = dt.date(year, month + 1, 1) - dt.timedelta(days=1) if month < 12 \
        else dt.date(year, 12, 31)
    while d.weekday() != weekday:
        d -= dt.timedelta(days=1)
    return d


def holidays(year: int) -> set[dt.date]:
    """Full-day US equity holidays that shape the sessions around them."""
    return {
        dt.date(year, 1, 1), _nth_weekday(year, 1, 3, 0),      # New Year, MLK
        _nth_weekday(year, 2, 3, 0),                            # Presidents
        dt.date(year, 6, 19), dt.date(year, 7, 4),              # Juneteenth, July 4
        _nth_weekday(year, 9, 1, 0),                            # Labor
        _nth_weekday(year, 11, 4, 3),                           # Thanksgiving
        dt.date(year, 12, 25),
    }


def half_and_post(dates: list[str]) -> tuple[set[str], set[str]]:
    """The session before each early-closing holiday, and the session after it."""
    idx = {d: i for i, d in enumerate(dates)}
    half: set[str] = set()
    post: set[str] = set()
    for d in dates:
        day = dt.date.fromisoformat(d)
        for h in holidays(day.year):
            if h <= day:
                continue
            gap = (h - day).days
            # only the three holidays the CME actually closes early for
            early = (h.month == 7 and h.day == 4) or \
                    (h.month == 11 and h.weekday() == 3) or \
                    (h.month == 12 and h.day == 25)
            if early and 1 <= gap <= 4:
                half.add(d)
                if d in idx and idx[d] + 1 < len(dates):
                    post.add(dates[idx[d] + 1])
    return half, post


def month_edges(dates: list[str]) -> tuple[set[str], set[str]]:
    by_month: dict[str, list[str]] = {}
    for d in dates:
        by_month.setdefault(d[:7], []).append(d)
    first: set[str] = set()
    last: set[str] = set()
    for days in by_month.values():
        first.update(days[:3])
        last.update(days[-3:])
    return first, last


def bucket(d: str, half: set[str], post: set[str], first: set[str],
           last: set[str]) -> list[str]:
    out = ["weekday:" + dt.date.fromisoformat(d).strftime("%a")]
    if d in half:
        out.append("half-session")
    elif d in post:
        out.append("post-half-session")
    if d in first:
        out.append("month-first-3")
    elif d in last:
        out.append("month-last-3")
    else:
        out.append("month-mid")
    return out


# --------------------------------------------------------------------- the trades
def trades(sym: str = "ES=F") -> tuple[list[dict], dict]:
    D = E.load_csv(str(ROOT / "data" / f"{sym.replace('=F', '')}_F_1d.csv"))
    pv, tick = E.SPECS[sym]["mult"], E.SPECS[sym]["tick"]
    out = []
    for i in range(22, D["n"]):
        sig = E.signal(D, i, "limit_low", 1, "any")
        if not sig:
            continue
        entry, kind = sig
        atr = D["atr"][i - 1]
        if atr <= 0:
            continue
        k = min(STOPK, CEILING / (pv * atr))
        usd = E.trade_pnl(D, i, entry, kind, k, E.EXITS[EXIT], pv, tick, "proven", side=1)
        if usd is None:
            continue
        out.append({"d": D["d"][i], "usd": usd})
    return out, D


def bucket_rows(tr: list[dict], labels: dict[str, list[str]], base: float) -> list[dict]:
    groups: dict[str, list[float]] = {}
    for t in tr:
        for b in labels.get(t["d"], []):
            groups.setdefault(b, []).append(t["usd"])
    rows = []
    for name, v in sorted(groups.items()):
        mean = statistics.fmean(v)
        se = statistics.stdev(v) / math.sqrt(len(v)) if len(v) > 1 else 0.0
        rows.append({"bucket": name, "n": len(v), "mean": mean,
                     "win": 100.0 * sum(1 for x in v if x > 0) / len(v),
                     "delta": mean - base, "t": (mean - base) / se if se else 0.0})
    return rows


def render(sym: str, rows: list[dict], n_all: int, base: float) -> str:
    L = [f"# Calendar and session conditioning — {sym}", "",
         "Generated by `trading/events.py`. The live rule (prior-low limit, 0.5 ATR stop "
         "with a $250 ceiling, 2R, one micro, proven fills), 2023+ only. `delta` is "
         "against the mean of every trade in the sample; `t` is that difference over its "
         "own standard error and is a screen, not a test.", "",
         f"{n_all} trades, ${base:+.2f}/trade. With this many buckets, |t| above about "
         "2.5 in a single bucket is what chance alone produces; treat anything below 3 as "
         "description.", "",
         "| bucket | n | win | $/trade | delta | t |", "|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        L.append(f"| {r['bucket']} | {r['n']} | {r['win']:.0f}% | ${r['mean']:+.2f} | "
                 f"${r['delta']:+.2f} | {r['t']:+.2f} |")
    L += ["", "## Verdict", "",
          "No bucket is adopted from this table. With 15 buckets scanned on the same "
          "sample, the largest |t| is expected to be around 2.5 even when nothing is "
          "there, and every bucket here is a slice of the same trades. A bucket becomes a "
          "rule only after it survives a held-out half, which the shadow book is for.", ""]
    return "\n".join(L)


def selftest() -> None:
    assert _nth_weekday(2026, 11, 4, 3) == dt.date(2026, 11, 26)     # Thanksgiving
    assert _nth_weekday(2026, 5, -1, 0) == dt.date(2026, 5, 25)      # Memorial
    assert dt.date(2026, 7, 4) in holidays(2026)
    dates = ["2026-06-30", "2026-07-01", "2026-07-02", "2026-07-06", "2026-12-24",
             "2026-12-28"]
    half, post = half_and_post(dates)
    assert "2026-07-02" in half and "2026-07-06" in post, (half, post)
    first, last = month_edges(dates)
    assert "2026-06-30" in last and "2026-07-01" in first
    b = bucket("2026-07-02", half, post, first, last)
    assert "half-session" in b and "month-first-3" in b, b
    print("selftest ok: Thanksgiving and Memorial are found by rule, July 2 is a half "
          "session, July 6 is the post-half session, month edges split")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sym", default="ES=F")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    tr, D = trades(a.sym)
    recent = [t for t in tr if t["d"] >= ERA]
    half, post = half_and_post(D["d"])
    first, last = month_edges(D["d"])
    labels = {t["d"]: bucket(t["d"], half, post, first, last) for t in recent}
    base = statistics.fmean(t["usd"] for t in recent) if recent else 0.0
    rows = bucket_rows(recent, labels, base)
    text = render(a.sym, rows, len(recent), base)
    print(text)
    if not a.no_write:
        OUT.write_text(text + "\n")
        print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
