#!/usr/bin/env python3
"""Refuse to settle a bar that is not a finished session.

On 2026-12-03 a bar downloaded after 23:00 UTC — the hour Yahoo relabels the futures daily
bar to the *next* session — was settled as if it were the session that had just closed. The
ledger booked a loss that the finished bar did not support, and nothing in the repo could
tell the two readings apart until the bars were refetched (RESEARCH-LOG (xviii), (xxv)).

`paper_causal.py` has one guard: it will not settle a bar whose date is today. That is not
enough, because "today" is a UTC date and a futures session closes at 17:00 New York, so a
bar can be dated yesterday, incomplete, and still pass the guard. This module is the
missing check. It answers three questions about the bar on disk:

   1. is the bar's session over?          (bar date + 17:00 ET + grace <= now)
   2. does the bar look finished?         (volume against the trailing 20-session median)
   3. is the series itself sane?          (ordered dates, no future rows, valid OHLC,
                                           gap outliers that would be a contract roll)

It returns findings, not exceptions, so a caller can decide. `desk_run.py` treats any FAIL
as a reason not to settle or to print an order.

    python3 bar_guard.py                    # check the live ES bars
    python3 bar_guard.py --audit            # dataset-level checks, with the gap list
    python3 bar_guard.py --selftest

Paper only, read-only.
"""
from __future__ import annotations

import argparse
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import edge_causal as E

ROOT = Path(__file__).resolve().parent
ET = ZoneInfo("America/New_York")
# the CME equity-index futures session that a Yahoo daily bar closes with
SESSION_CLOSE_ET = (17, 0)
GRACE = timedelta(minutes=20)
# a finished session's volume is never this far below its own recent median
MIN_VOLUME_RATIO = 0.35
MEDIAN_WINDOW = 20
# a roll between contracts can print a large gap; it is a data question, not a signal
GAP_WARN = 0.03


def session_close_utc(day: str) -> datetime:
    """The UTC instant at which a daily bar dated `day` is final."""
    d = datetime.strptime(day, "%Y-%m-%d").replace(
        hour=SESSION_CLOSE_ET[0], minute=SESSION_CLOSE_ET[1], tzinfo=ET)
    return d.astimezone(timezone.utc)


def volumes(path: Path) -> dict[str, float]:
    """date -> volume, read straight from the CSV (build() drops the column)."""
    import csv
    out: dict[str, float] = {}
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                out[row["date"].strip()[:10]] = float(row.get("volume") or 0.0)
            except (KeyError, ValueError):
                continue
    return out


def check(D: dict, now: datetime | None = None, vol: dict[str, float] | None = None,
          grace: timedelta = GRACE) -> list[dict]:
    """Findings for the bar series, newest bar last. `ok` False means do not settle."""
    now = now or datetime.now(timezone.utc)
    out: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"check": name, "ok": bool(ok), "detail": detail})

    last = D["d"][-1]
    add("last bar date is not in the future",
        datetime.strptime(last, "%Y-%m-%d").date() <= now.date(),
        f"last bar {last}, today {now.date().isoformat()} UTC")

    close = session_close_utc(last)
    add("the last bar's session has closed", now >= close + grace,
        f"bar {last} is final at {close:%Y-%m-%d %H:%M} UTC; now {now:%Y-%m-%d %H:%M} UTC")

    dated = [d for d in D["d"] if d <= now.date().isoformat()]
    add("no bar is dated after today", len(dated) == len(D["d"]),
        f"{len(D['d']) - len(dated)} future-dated row(s)")

    add("dates are strictly increasing", all(a < b for a, b in zip(D["d"], D["d"][1:])),
        f"{D['n']} rows")

    bad = [i for i in range(D["n"])
           if not (D["h"][i] >= max(D["o"][i], D["c"][i]) - 1e-9
                   and D["l"][i] <= min(D["o"][i], D["c"][i]) + 1e-9)]
    add("every bar has valid OHLC", not bad,
        "all rows consistent" if not bad else f"{len(bad)} invalid row(s)")

    if vol:
        prior = [vol.get(d, 0.0) for d in D["d"][-MEDIAN_WINDOW - 1:-1]]
        med = statistics.median(prior) if prior else 0.0
        v = vol.get(last, 0.0)
        ratio = (v / med) if med else 0.0
        add("the last bar's volume looks like a full session", ratio >= MIN_VOLUME_RATIO,
            f"{v:,.0f} vs median {med:,.0f} ({ratio:.0%})")
    else:
        add("the last bar's volume looks like a full session", True,
            "no volume column in this file; check skipped")
    return out


def audit(D: dict, vol: dict[str, float] | None = None) -> dict:
    """Dataset-level questions: gaps that look like rolls, and the volume profile."""
    gaps = []
    for i in range(1, D["n"]):
        prev = D["c"][i - 1]
        if prev:
            g = (D["o"][i] - prev) / prev
            if abs(g) >= GAP_WARN:
                gaps.append((D["d"][i], g))
    gaps.sort(key=lambda x: -abs(x[1]))
    quarters = {"03": "Mar", "06": "Jun", "09": "Sep", "12": "Dec"}
    rollish = [g for g in gaps
               if g[0][5:7] in quarters and 1 <= int(g[0][8:10]) <= 15]
    zero = [d for d, v in (vol or {}).items() if v == 0]
    return {"gaps": gaps, "rollish": len(rollish), "zero_volume_days": len(zero),
            "n": D["n"], "first": D["d"][0], "last": D["d"][-1]}


def render(rows: list[dict], aud: dict | None = None) -> str:
    failed = [r for r in rows if not r["ok"]]
    L = ["# Bar preflight", "",
         "Generated by `trading/bar_guard.py`. A FAIL means the bars on disk are not a "
         "finished session, and settling them would put a number in the ledger that the "
         "tape does not support — the 2026-12-03 incident in one line.", "",
         "| check | result | detail |", "|---|---|---|"]
    for r in rows:
        L.append(f"| {r['check']} | {'PASS' if r['ok'] else '**FAIL**'} | {r['detail']} |")
    L += ["", ("**Bars are final; settling is safe.**" if not failed else
               f"**{len(failed)} FAIL — do not settle.**"), ""]
    if aud:
        L += ["## Dataset", "",
              f"{aud['n']} bars, {aud['first']} to {aud['last']}. "
              f"{len(aud['gaps'])} overnight gaps of {GAP_WARN:.0%} or more, of which "
              f"{aud['rollish']} fall in a roll window (1st-15th of Mar/Jun/Sep/Dec). "
              f"{aud['zero_volume_days']} zero-volume rows.", ""]
        if aud["gaps"]:
            L += ["| date | gap |", "|---|---:|"]
            for d, g in aud["gaps"][:10]:
                L.append(f"| {d} | {100.0 * g:+.2f}% |")
            L += ["", "A gap in a roll window is the continuous series splicing two "
                  "contracts, not the market. It does not invalidate a trade whose level "
                  "and stop are on the same side of it, but it is the reason a level taken "
                  "from an unadjusted continuous series can be wrong by the roll spread.",
                  ""]
    return "\n".join(L)


def selftest() -> None:
    now = datetime(2026, 12, 7, 22, 0, tzinfo=timezone.utc)
    D = {"d": ["2026-12-03", "2026-12-04"], "o": [100.0, 101.0], "h": [102.0, 103.0],
         "l": [99.0, 100.0], "c": [101.0, 102.0], "atr": [1.0, 1.0], "n": 2}
    rows = check(D, now=now, vol={"2026-12-03": 1_000_000.0, "2026-12-04": 900_000.0})
    assert all(r["ok"] for r in rows), [r for r in rows if not r["ok"]]
    # a bar dated today at 18:00 UTC is not final (17:00 ET is 22:00 UTC in December)
    early = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    rows = check(D, now=early, vol={"2026-12-03": 1_000_000.0, "2026-12-04": 900_000.0})
    assert any(not r["ok"] and "closed" in r["check"] for r in rows)
    # a bar with a fifth of the usual volume is not a session
    rows = check(D, now=now, vol={"2026-12-03": 1_000_000.0, "2026-12-04": 100_000.0})
    assert any(not r["ok"] and "volume" in r["check"] for r in rows)
    # a future-dated row fails
    bad = dict(D, d=["2026-12-03", "2026-12-08"], n=2)
    rows = check(bad, now=now)
    assert any(not r["ok"] for r in rows)
    # a rolled continuous series shows up as a roll-window gap
    aud = audit({"d": ["2026-03-05", "2026-03-06"], "o": [100.0, 104.0],
                 "h": [101.0, 105.0], "l": [99.0, 103.0], "c": [100.5, 104.5],
                 "atr": [1.0, 1.0], "n": 2})
    assert aud["gaps"] and aud["rollish"] == 1, aud
    print("selftest ok: a closed, full-volume bar passes; a bar before the 17:00 ET close, "
          "a thin bar and a future row fail; a roll-window gap is flagged")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(ROOT / "data" / "ES_F_1d.csv"))
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    p = Path(a.csv)
    D = E.load_csv(str(p))
    v = volumes(p)
    rows = check(D, vol=v)
    aud = audit(D, v) if a.audit else None
    text = render(rows, aud)
    print(text)
    if not a.no_write:
        out = ROOT / "desk" / "bar-guard.md"
        out.write_text(text + "\n")
        print(f"wrote {out.relative_to(ROOT)}")
    raise SystemExit(0 if all(r["ok"] for r in rows) else 1)


if __name__ == "__main__":
    main()
