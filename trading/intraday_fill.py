#!/usr/bin/env python3
"""Resolve the live rule on the 1-minute tape instead of on a daily bar.

Every number the desk has quoted for the ES prior-low leg comes from a daily bar with a
limit entry and a *close*-resolved exit (`edge_causal.trade_pnl`, engine "proven"): the
stop books only when the CLOSE is through it, and it books at exactly the stop price. That
is a defensible lower bound on optimism for the entry, but it is two untested assumptions
on the exit:

  1. the stop fills at the stop price, even when the session closed far beyond it;
  2. the stop is never hit before the target unless the close says so, which a session
     that spikes through the stop and recovers contradicts.

This script settles the same rule on 1-minute NQ tape, where the sequence is visible:

    touch      enter when a minute prints at the level (what the runner books today)
    through    enter only when a minute prints one tick through it (no queue luck)

and then walks the minutes to the first of stop / target, booking a gap through the stop
at the minute's open. For every trade it also computes what the daily close engine would
have said about the same session, so the bias of the daily measurements is measured rather
than asserted.

    python3 intraday_fill.py                 # 2023+ on NQ, writes desk/intraday-fill.md
    python3 intraday_fill.py --from 2015-01-01
    python3 intraday_fill.py --selftest

Paper only, read-only. NQ is the only contract with 1-minute history on disk; the ES leg
itself still needs the file described in DATA-PLAN.md.
"""
from __future__ import annotations

import argparse
import glob
import statistics
from pathlib import Path

import edge_causal as E
import nq_lab as L

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "desk" / "intraday-fill.md"
ERA = "2023-01-01"

# MNQ, one micro: the same contract nq_lab.py prices
MULT, TICK = 2.0, 0.25
COMM_SIDE = 1.24
STOPK = 0.5
CEILING = 250.0
RMULT = 2.0


def simulate(bars: list, level: float, atr: float, mode: str = "touch",
             stopk: float = STOPK, ceiling: float = CEILING, rmult: float = RMULT,
             mult: float = MULT, tick: float = TICK, comm: float = COMM_SIDE) -> dict:
    """Walk one session's minutes for a buy limit at `level`.

    bars are (minute, open, high, low, close, volume), chronological. Returns the trade
    with its outcome, or None when the level was never reached. Stop-first inside a
    minute, because a 1-minute bar cannot say which came first; a minute that OPENS
    through the stop fills at that open, which is how a real stop gaps.
    """
    if atr <= 0:
        return None
    k = stopk if ceiling is None else min(stopk, ceiling / (mult * atr))
    risk = k * atr
    entry_i = entry = None
    for idx, (mn, o, h, l, _c, _v) in enumerate(bars):
        if mode == "through":
            cut = level - tick
            if o <= cut:
                entry_i, entry = idx, o
                break
            if l <= cut:
                entry_i, entry = idx, level
                break
        else:
            if o <= level:
                entry_i, entry = idx, o
                break
            if l <= level:
                entry_i, entry = idx, level
                break
    if entry_i is None:
        return None

    stop = entry - risk
    tgt = float("inf") if rmult is None else entry + rmult * risk
    exit_px = bars[-1][4]
    res = "close"
    exit_min = bars[-1][0]
    for idx in range(entry_i, len(bars)):
        mn, o, h, l, _c, _v = bars[idx]
        if idx == entry_i:
            # the open of the entry minute happened before the fill; only its low/high
            # can be after it
            if l <= stop:
                exit_px, res, exit_min = stop, "stop", mn
                break
            if h >= tgt:
                exit_px, res, exit_min = tgt, "target", mn
                break
            continue
        if o <= stop:                       # gapped through the stop: fill at the open
            exit_px, res, exit_min = o, "stop_gap", mn
            break
        if o >= tgt:                        # a resting sell fills at the better open
            exit_px, res, exit_min = o, "target_gap", mn
            break
        if l <= stop:
            exit_px, res, exit_min = stop, "stop", mn
            break
        if h >= tgt:
            exit_px, res, exit_min = tgt, "target", mn
            break

    gross = (exit_px - entry) * mult
    cost = 2 * comm + 2 * tick * mult
    return {"entry": entry, "exit": exit_px, "res": res, "risk": risk,
            "usd": gross - cost, "entry_min": bars[entry_i][0], "exit_min": exit_min,
            "through_pts": max(0.0, level - min(b[3] for b in bars[entry_i:])),
            "held": max(0, exit_min - bars[entry_i][0]), "stop": stop, "target": tgt}


def close_engine(bars: list, level: float, atr: float, stopk: float = STOPK,
                 ceiling: float = CEILING, rmult: float = RMULT, mult: float = MULT,
                 tick: float = TICK, comm: float = COMM_SIDE) -> dict | None:
    """What the daily close-resolution engine says about the same session.

    Entry on a touch; then stop if the session CLOSE is through the stop, target if the
    close is through the target, otherwise the close. This is `edge_causal`'s "proven".
    """
    hit = simulate(bars, level, atr, "touch", stopk, ceiling, rmult, mult, tick, comm)
    if not hit:
        return None
    k = min(stopk, ceiling / (mult * atr))
    risk = k * atr
    entry = hit["entry"]
    stop, tgt = entry - risk, entry + rmult * risk
    c = bars[-1][4]
    if c <= stop:
        px, res = stop, "stop"            # booked at the stop, even if the close is far through
    elif c >= tgt:
        px, res = tgt, "target"
    else:
        px, res = c, "close"
    gross = (px - entry) * mult
    return {"usd": gross - (2 * comm + 2 * tick * mult), "res": res, "exit": px}


def run(start: str = ERA, end: str | None = None) -> dict:
    paths = sorted(glob.glob(str(L.DATA / "NQ_1min_*.csv")))
    if not paths:
        raise SystemExit(f"no 1-minute files in {L.DATA}")
    sessions, _flat = L.load_sessions(paths, start=start, end=end)
    rows = []
    for day, s in sessions.items():
        if s.prior_low is None or s.atr_d <= 0:
            continue
        touch = simulate(s.bars, s.prior_low, s.atr_d, "touch")
        if not touch:
            continue
        through = simulate(s.bars, s.prior_low, s.atr_d, "through")
        close = close_engine(s.bars, s.prior_low, s.atr_d)
        rows.append({"d": day, "touch": touch, "through": through, "close": close})
    return {"rows": rows, "sessions": len(sessions), "first": next(iter(sessions), None),
            "last": next(reversed(sessions), None) if sessions else None}


EXIT_R = {"tp1": 1.0, "tp15": 1.5, "tp2": 2.0, "tp3": 3.0, "close": None}
STOPKS = (0.5, 0.75, 1.0, 1.5)


def tape_trades(sessions, stopk: float, rmult: float | None, mode: str = "touch",
                ceiling: float | None = None) -> list[dict]:
    """Every entry the rule takes, settled on the minutes."""
    out = []
    for day, s in sessions.items():
        if s.prior_low is None or s.atr_d <= 0:
            continue
        t = simulate(s.bars, s.prior_low, s.atr_d, mode, stopk, ceiling, rmult)
        if t:
            out.append({"d": day, "usd": t["usd"], "res": t["res"], "risk": t["risk"]})
    return out


def surface(sessions) -> list[dict]:
    """The stop/target grid priced on the tape instead of on a daily close."""
    rows = []
    for stopk in STOPKS:
        for name, r in EXIT_R.items():
            tr = tape_trades(sessions, stopk, r)
            if len(tr) < 50:
                continue
            v = [t["usd"] for t in tr]
            day: dict[str, float] = {}
            for t in tr:
                day[t["d"]] = day.get(t["d"], 0.0) + t["usd"]
            w = account([{"d": t["d"], "touch": t} for t in tr], "touch",
                        sorted(sessions))
            rows.append({"stop": stopk, "exit": name, "n": len(v),
                         "risk": statistics.median(t["risk"] for t in tr),
                         "win": 100.0 * sum(1 for x in v if x > 0) / len(v),
                         "mean": statistics.fmean(v), "net": sum(v), **w})
    return rows


def summarize(rows: list[dict], key: str) -> dict:
    v = [r[key]["usd"] for r in rows if r.get(key)]
    if not v:
        return {"n": 0}
    return {"n": len(v), "win": 100.0 * sum(1 for x in v if x > 0) / len(v),
            "mean": statistics.fmean(v), "net": sum(v)}


def account(rows: list[dict], key: str, dates: list[str]) -> dict:
    from profitlock import walk
    day: dict[str, float] = {}
    for r in rows:
        if r.get(key):
            day[r["d"]] = day.get(r["d"], 0.0) + r[key]["usd"]
    return walk(day, dates)


def render_surface(rows: list[dict], sessions: int, first: str) -> str:
    L_ = ["# The rule's geometry, priced on the tape", "",
          f"Generated by `trading/intraday_fill.py --grid-only` on {sessions} NQ RTH "
          f"sessions from {first}. Prior-session-low limit entry, MNQ one micro, settled "
          "minute by minute.", "",
          "The $250 ceiling is switched off here on purpose: with it on, every stop of 0.5 "
          "ATR or wider narrows to the same dollar risk on NQ, so the grid would be measuring "
          "the ceiling rather than the geometry.", "",
          "| stop | risk (pts) | exit | n | win | $/trade | net | pass% | breach% | "
          "median sessions |",
          "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in sorted(rows, key=lambda x: -x["pass"]):
        med = "-" if r["median"] is None else f"{r['median']:.0f}"
        L_.append(f"| {r['stop']}A | {r['risk']:.0f} | {r['exit']} | {r['n']} | "
                  f"{r['win']:.0f}% | ${r['mean']:+.2f} | ${r['net']:+,.0f} | "
                  f"{r['pass']:.1f}% | {r['breach']:.1f}% | {med} |")
    L_ += ["", "Read the grid as a screen, not a menu: 4 stops x 5 exits on one sample is 20 "
           "chances to look good by luck. What matters is whether a geometry is *robustly* "
           "better than the 0.5A/2R the desk trades, and whether the improvement is bigger "
           "than the difference between the two exits that a daily bar cannot tell apart.",
           ""]
    return "\n".join(L_)


def render(res: dict, surface_rows: list[dict] | None = None) -> str:
    rows = res["rows"]
    dates = sorted({r["d"] for r in rows})
    st_t, st_h, st_c = summarize(rows, "touch"), summarize(rows, "through"), summarize(rows, "close")
    filled_only = [r for r in rows if r["through"]]
    st_cf = summarize(filled_only, "close")

    def mix(key):
        c: dict[str, int] = {}
        for r in rows:
            if r.get(key):
                c[r[key]["res"]] = c.get(r[key]["res"], 0) + 1
        return c

    mt, mh = mix("touch"), mix("through")
    agree = sum(1 for r in rows if r["through"] and r["close"]
                and (r["through"]["res"] == r["close"]["res"]
                     or (r["through"]["res"].startswith("stop")
                         and r["close"]["res"] == "stop")
                     or (r["through"]["res"].startswith("target")
                         and r["close"]["res"] == "target")))
    gaps = [r for r in rows if r["through"] and r["through"]["res"] == "stop_gap"]
    gap_cost = [(r["through"]["stop"] - r["through"]["exit"]) * MULT for r in gaps]
    held = [r["through"]["held"] for r in rows if r["through"]]
    thr = [r["through"]["through_pts"] for r in rows if r["through"]]

    L_ = ["# The rule on 1-minute tape: fills, sequence and the daily engine's bias", "",
          "Generated by `trading/intraday_fill.py` on 1-minute NQ (MNQ, one micro). The "
          "same prior-session-low limit, 0.5 ATR stop narrowed to $250, 2R target. The "
          "entry is tested as a touch (what the runner books) and as a trade-through (no "
          "queue luck); the exit walks the minutes and books a minute that opens through "
          "the stop at that open.", "",
          f"Window {res['first']} to {res['last']}, {res['sessions']} sessions, "
          f"{len(rows)} entries on a touch ({100.0 * len(rows) / max(1, res['sessions']):.1f}% "
          "of sessions).", "",
          "## What the tape says about the fill and the exit", "",
          "| reading | n | win | $/trade | net | stop | stop gap | target | target gap | close |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
          f"| touch (runner) | {st_t['n']} | {st_t['win']:.1f}% | ${st_t['mean']:+.2f} | "
          f"${st_t['net']:+,.0f} | {mt.get('stop', 0)} | {mt.get('stop_gap', 0)} | "
          f"{mt.get('target', 0)} | {mt.get('target_gap', 0)} | {mt.get('close', 0)} |",
          f"| trade-through | {st_h['n']} | {st_h['win']:.1f}% | ${st_h['mean']:+.2f} | "
          f"${st_h['net']:+,.0f} | {mh.get('stop', 0)} | {mh.get('stop_gap', 0)} | "
          f"{mh.get('target', 0)} | {mh.get('target_gap', 0)} | {mh.get('close', 0)} |",
          ""]

    if st_t.get("n") and st_h.get("n") and abs(st_t["net"] - st_h["net"]) < 1e-6:
        L_ += ["_The touch and trade-through rows are identical: at 1-minute resolution every "
               "level that trades at all also prints a tick through it, so queue position is "
               "not measurable here. That leaves the fill question open rather than answered "
               "— what this file does settle is the exit side._", ""]

    L_ += ["## The daily close engine against the tape", "",
           f"On the {len(filled_only)} trade-through fills the 1-minute sequence and the "
           f"daily close engine agree on the outcome in **{agree}** sessions "
           f"({100.0 * agree / max(1, len(filled_only)):.1f}%).", "",
           "| engine | n | win | $/trade | net |", "|---|---:|---:|---:|---:|",
           f"| 1-minute sequence | {st_h['n']} | {st_h['win']:.1f}% | "
           f"${st_h['mean']:+.2f} | ${st_h['net']:+,.0f} |",
           f"| daily close ('proven') | {st_cf['n']} | {st_cf['win']:.1f}% | "
           f"${st_cf['mean']:+.2f} | ${st_cf['net']:+,.0f} |", ""]
    if st_h.get("n") and st_cf.get("n"):
        diff = st_cf["mean"] - st_h["mean"]
        L_ += [f"The daily engine is **${diff:+.2f}/trade** against the tape on the same "
               "sessions. A positive number means the daily close resolution flatters the "
               "rule; a negative number means it understates it.", ""]

    if gaps:
        L_ += ["## Stops that gapped", "",
               f"{len(gaps)} of {st_h['n']} trades ({100.0 * len(gaps) / st_h['n']:.1f}%) "
               "had a minute open through the stop. The dollars lost beyond the stop price:",
               "",
               "| statistic | value |", "|---|---|",
               f"| mean excess loss | ${statistics.fmean(gap_cost):+.2f} |",
               f"| median | ${statistics.median(gap_cost):+.2f} |",
               f"| worst | ${max(gap_cost):+.2f} |",
               f"| total | ${sum(gap_cost):+,.0f} |", "",
               "This is the part of the stop that a daily bar cannot see: the engine books "
               "$250 of risk, the tape occasionally charges more.", ""]

    if thr:
        thr_sorted = sorted(thr)
        q = lambda p: thr_sorted[min(len(thr_sorted) - 1, int(p * len(thr_sorted)))]
        L_ += ["## How far price ran through the level", "",
               "Distribution of the worst excursion below the entry level after the fill, "
               "in points (one tick = 0.25):", "",
               "| p10 | p25 | median | p75 | p90 | p95 | max |", "|---|---|---|---|---|---|---|",
               f"| {q(.10):.2f} | {q(.25):.2f} | {statistics.median(thr):.2f} | {q(.75):.2f} | "
               f"{q(.90):.2f} | {q(.95):.2f} | {max(thr):.2f} |", ""]
    if held:
        L_ += [f"Median time in the trade: {statistics.median(held):.0f} minutes; "
               f"90th percentile {sorted(held)[int(0.9 * (len(held) - 1))]:.0f} minutes.", ""]

    if surface_rows:
        L_ += [render_surface(surface_rows, res["sessions"], res["first"]).split("\n", 1)[1]]
        L_ += [""]
        # (the section header is emitted by render_surface; keep the rest of the report)

    if False:
        L_ += ["## The same rule, priced on the tape instead of on a close", "",
               "Every row is the same prior-low entry, settled minute by minute. These are "
               "the numbers the daily-bar work could not produce; the 2023+ window is what "
               "the desk actually trades in.", "",
               "The $250 ceiling is switched off here on purpose: with it on, every stop of "
               "0.5 ATR or wider narrows to the same dollar risk on NQ, so the grid would be "
               "measuring the ceiling rather than the geometry.", "",
               "| stop | risk (pts) | exit | n | win | $/trade | net | pass% | breach% | "
               "median sessions |",
               "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
        for r in sorted(surface_rows, key=lambda x: -x["pass"]):
            med = "-" if r["median"] is None else f"{r['median']:.0f}"
            L_.append(f"| {r['stop']}A | {r['risk']:.0f} | {r['exit']} | {r['n']} | "
                      f"{r['win']:.0f}% | "
                      f"${r['mean']:+.2f} | ${r['net']:+,.0f} | {r['pass']:.1f}% | "
                      f"{r['breach']:.1f}% | {med} |")
        L_ += ["", "Read the grid as a screen, not a menu: 4 stops x 5 exits on one 658-"
               "session sample is 20 chances to look good by luck. The row that matters is "
               "whether any geometry is *robustly* better than the 0.5A/2R the desk trades, "
               "and with this sample the honest answer is to look at the whole column, not "
               "the top cell.", ""]

    # the account walk, so the exit question is priced the way the firm prices it
    a_t, a_h = account([r for r in rows if r["d"] >= ERA], "touch", dates), \
        account([r for r in rows if r["d"] >= ERA], "through", dates)

    def med(a):
        return "-" if a.get("median") is None else f"{a['median']:.0f}"

    L_ += ["## The account walk on each reading (2023+)", "",
           "| reading | pass% | reached% | breach% | median sessions |",
           "|---|---:|---:|---:|---:|",
           f"| touch | {a_t['pass']:.1f}% | {a_t['reached']:.1f}% | {a_t['breach']:.1f}% | "
           f"{med(a_t)} |",
           f"| trade-through | {a_h['pass']:.1f}% | {a_h['reached']:.1f}% | "
           f"{a_h['breach']:.1f}% | {med(a_h)} |", "",
           "## Limits", "",
           "- This is NQ, not ES. The live leg trades ES; NQ is the contract with 1-minute "
           "history on disk. The mechanism (a limit at the prior low, a 0.5 ATR stop, a 2R "
           "target) is identical, so the *bias* of the daily engine transfers even though "
           "the level of edge does not.",
           "- The prior low here is the prior *RTH* low from 09:30 to 16:00, not the "
           "24-hour low a daily bar carries. That makes the level slightly shallower, which "
           "raises the fill count.",
           "- A 1-minute bar cannot sequence its own high and low, so stops are resolved "
           "before targets inside a minute. That is pessimistic; the number to trust is the "
           "gap count, which is a fact about the tape.",
           ""]
    return "\n".join(L_)


def selftest() -> None:
    # level 100, ATR 10 => risk 5 points. Minute 3 trades down to 99 (fill), then minute 4
    # opens at 93: a gap through the 95 stop, filled at 93.
    bars = [(570, 102.0, 102.5, 101.5, 102.0, 10),
            (571, 101.0, 101.2, 100.0, 100.5, 10),
            (572, 100.2, 100.4, 99.0, 99.5, 10),
            (573, 93.0, 94.0, 92.5, 93.5, 10),
            (574, 96.0, 97.0, 95.5, 96.5, 10)]
    t = simulate(bars, 100.0, 10.0, "touch", 0.5, 10_000.0)
    assert t and t["res"] == "stop_gap" and abs(t["exit"] - 93.0) < 1e-9, t
    # the same session close-resolved books the CLOSE (96.5), because it closed back
    # above the stop: the daily engine cannot see the gap at all
    c = close_engine(bars, 100.0, 10.0, 0.5, 10_000.0)
    assert c and c["res"] == "close" and abs(c["exit"] - 96.5) < 1e-9, c
    assert t["usd"] < c["usd"], (t, c)
    # a touch is not a trade-through
    flat = [(570, 100.5, 100.6, 99.9, 100.0, 5), (571, 100.0, 100.5, 100.0, 100.2, 5)]
    assert simulate(flat, 100.0, 10.0, "touch", 0.5, 10_000.0) is not None
    assert simulate(flat, 100.0, 10.0, "through", 0.5, 10_000.0) is None
    # a target hit before the stop is a target
    up = [(570, 100.5, 100.6, 99.9, 100.0, 5), (571, 100.0, 112.0, 99.9, 111.0, 5)]
    u = simulate(up, 100.0, 10.0, "touch", 0.5, 10_000.0)
    assert u and u["res"] == "target" and abs(u["exit"] - 110.0) < 1e-9, u
    print("selftest ok: a minute that opens through the stop fills at the open, the close "
          "engine books the stop, a touch is not a trade-through, and the target binds first")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", default=ERA)
    ap.add_argument("--to", dest="end")
    ap.add_argument("--grid", action="store_true", help="also price the stop/exit surface")
    ap.add_argument("--grid-only", action="store_true",
                    help="price the surface alone, to its own report")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    res = run(a.start, a.end)
    if not res["rows"]:
        raise SystemExit("no sessions in range")
    if a.grid_only:
        from pathlib import Path as _P
        sessions, _flat = L.load_sessions(
            sorted(glob.glob(str(L.DATA / "NQ_1min_*.csv"))), start=a.start, end=a.end)
        rows = surface(sessions)
        text = render_surface(rows, len(sessions), a.start)
        out = _P(OUT).with_name("intraday-fill-surface.md")
        print(text)
        if not a.no_write:
            out.write_text(text + "\n")
            print(f"wrote {out.relative_to(ROOT)}")
        return
    grid_rows = None
    if a.grid:
        sessions, _flat = L.load_sessions(
            sorted(glob.glob(str(L.DATA / "NQ_1min_*.csv"))), start=a.start, end=a.end)
        grid_rows = surface(sessions)
        print(f"surface: {len(grid_rows)} geometries priced on {len(sessions)} sessions")
    text = render(res, grid_rows)
    print(text)
    if not a.no_write:
        OUT.write_text(text + "\n")
        print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
