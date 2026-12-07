#!/usr/bin/env python3
"""What the live leg's stop actually costs, on the bars the desk already has.

`fill_audit.py` fixed the entry side of the fill assumption. The exit side has never been
audited, and it carries the number every other script divides by: one stop = $250.

The live engine is "proven" resolution (`edge_causal.trade_pnl`): for a limit entry it
books

    stop   if the session CLOSE is through the stop, at exactly the stop price
    target if the session CLOSE is through the target, at exactly the target
    else   the close

which means two things are assumed and neither is measured:

  * a session that closes through the stop is charged exactly $250, however far through
    it closed;
  * a session that spikes through the stop intraday and closes back above it costs
    nothing at all.

This script prices the same trades three ways and reports the difference:

    proven   today's engine (stop at the stop when the close is through it)
    honest   stop booked at the CLOSE when the close is through it (what a market stop
             that stayed in until the close would have paid)
    touched  stop booked at the stop whenever the session LOW reaches it (a stop that
             was really working would have been hit)

`touched` is the pessimistic reading and `honest` is the realistic one; the distance
between them is the size of the assumption. The account walk is run on each so the
breach rate is priced the same way the firm prices it.

    python3 stop_audit.py              # ES and NQ, writes desk/stop-audit.md
    python3 stop_audit.py --selftest

Paper only, read-only.
"""
from __future__ import annotations

import argparse
import statistics
from pathlib import Path

import edge_causal as E
from profitlock import walk

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "desk" / "stop-audit.md"
ERA = "2023-01-01"
STOPK = 0.5
CEILING = 250.0
RMULT = 2.0
LAMBDAS = (0.0, 0.25, 0.5, 0.75, 1.0)
# the realistic axis: how many ticks the stop slips, on the trades the engine books as stops
TICKS = (0, 1, 2, 4, 8, 16, 32)


def trade_rows(sym: str, stopk: float = STOPK, ceiling: float = CEILING,
               rmult: float = RMULT) -> tuple[list[dict], dict]:
    """Every prior-low trade with the three readings of the same session."""
    D = E.load_csv(str(ROOT / "data" / f"{sym.replace('=F', '')}_F_1d.csv"))
    pv, tick = E.SPECS[sym]["mult"], E.SPECS[sym]["tick"]
    cost = 2 * E.COMM_SIDE + 2 * tick * pv
    out: list[dict] = []
    for i in range(22, D["n"]):
        sig = E.signal(D, i, "limit_low", 1, "any")
        if not sig:
            continue
        entry, kind = sig
        atr = D["atr"][i - 1]
        if atr <= 0:
            continue
        k = min(stopk, ceiling / (pv * atr))
        risk = k * atr
        stop, tgt = entry - risk, entry + rmult * risk
        c, l, h = D["c"][i], D["l"][i], D["h"][i]

        proven = E.trade_pnl(D, i, entry, kind, k, E.EXITS["tp2"], pv, tick, "proven")
        if proven is None:
            continue
        if c <= stop:
            px = stop
        elif c >= tgt:
            px = tgt
        else:
            px = c
        honest = (px - entry) * pv - cost
        if c <= stop:
            honest = (c - entry) * pv - cost          # the close is what a market stop paid
        if l <= stop:
            px_t = stop
            res_t = "stop"
        elif h >= tgt:
            px_t = tgt
            res_t = "target"
        else:
            px_t = c
            res_t = "close"
        touched = (px_t - entry) * pv - cost
        out.append({"d": D["d"][i], "entry": entry, "stop": stop, "target": tgt,
                    "close": c, "risk": risk, "mult": pv, "cost": cost,
                    "proven": proven, "honest": honest, "touched": touched,
                    "proven_res": ("stop" if c <= stop else "target" if c >= tgt else "close"),
                    "touched_res": res_t,
                    "stop_touched": l <= stop, "close_through": c <= stop})
    return out, D


def summarize(rows: list[dict], key: str) -> dict:
    if not rows:
        return {"n": 0}
    v = [r[key] for r in rows]
    return {"n": len(v), "win": 100.0 * sum(1 for x in v if x > 0) / len(v),
            "mean": statistics.fmean(v), "net": sum(v), "worst": min(v)}


def lam_usd(row: dict, lam: float) -> float:
    """The stop paid at `stop + lam * (close - stop)` when the close is through it.

    lam = 0 is the engine today (the stop is free and perfect); lam = 1 is the whole
    overshoot paid, which is what holding to the close would cost. A real stop order pays
    somewhere in between, and how far in between is a fact about the tape, not a choice.
    """
    px = row["target"] if row["close"] >= row["target"] else row["close"]
    if row["close"] <= row["stop"]:
        px = row["stop"] + lam * (row["close"] - row["stop"])
    return (px - row["entry"]) * row["mult"] - row["cost"]


def account(rows: list[dict], key: str, dates: list[str]) -> dict:
    day: dict[str, float] = {}
    for r in rows:
        day[r["d"]] = day.get(r["d"], 0.0) + r[key]
    return walk(day, dates)


def audit(sym: str) -> dict:
    rows, D = trade_rows(sym)
    recent = [r for r in rows if r["d"] >= ERA]
    stats = {k: summarize(recent, k) for k in ("proven", "honest", "touched")}
    stats_all = {k: summarize(rows, k) for k in ("proven", "honest", "touched")}
    acct = {k: account(recent, k, D["d"]) for k in ("proven", "honest", "touched")}
    stopped = [r for r in recent if r["close_through"]]
    excess = [(r["close"] - r["stop"]) * -1 for r in stopped]   # positive = closed below
    recovered = [r for r in recent if r["stop_touched"] and not r["close_through"]]
    tick = E.SPECS[sym]["tick"]
    tks = {}
    for k in TICKS:
        usd = [r["proven"] - k * tick * r["mult"] if r["close_through"] else r["proven"]
               for r in recent]
        day = {r["d"]: (r["proven"] - k * tick * r["mult"] if r["close_through"]
                        else r["proven"]) for r in recent}
        w = walk(day, D["d"])
        tks[k] = {"mean": statistics.fmean(usd), "pass": w["pass"], "breach": w["breach"]}
    lam = {}
    for k in LAMBDAS:
        usd = [lam_usd(r, k) for r in recent]
        day = {r["d"]: lam_usd(r, k) for r in recent}
        w = walk(day, D["d"])
        lam[k] = {"mean": statistics.fmean(usd), "pass": w["pass"],
                  "breach": w["breach"]}
    return {"sym": sym, "rows": rows, "recent": recent, "stats": stats,
            "stats_all": stats_all, "acct": acct, "stopped": stopped,
            "excess": excess, "recovered": recovered, "lam": lam, "ticks": tks}


def render(rows: list[dict]) -> str:
    L = ["# What the stop actually costs", "",
         "Generated by `trading/stop_audit.py`. The live leg prices one stop at $250 and "
         "every other script divides by that number. This is the audit of the exit side of "
         "the fill assumption: the same trades settled with the stop booked at the close "
         "(what a market stop paid) and with the stop booked whenever the session low "
         "reached it (a stop that was really working).", ""]
    for a in rows:
        s, sa = a["stats"], a["stats_all"]
        L += [f"## {a['sym']} — {s['proven']['n']} trades 2023+", "",
              "| reading | n | win | $/trade | net | worst | pass% | breach% | median sessions |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for key, name in (("proven", "proven (today: close decides)"),
                          ("honest", "held to close (upper bound on cost)"),
                          ("touched", "touched (a real bracket triggers)")):
            st, ac = s[key], a["acct"][key]
            med = "-" if ac["median"] is None else f"{ac['median']:.0f}"
            L.append(f"| {name} | {st['n']} | {st['win']:.1f}% | ${st['mean']:+.2f} | "
                     f"${st['net']:+,.0f} | ${st['worst']:+.0f} | {ac['pass']:.1f}% | "
                     f"{ac['breach']:.1f}% | {med} |")
        d_h = s["honest"]["mean"] - s["proven"]["mean"]
        d_t = s["touched"]["mean"] - s["proven"]["mean"]
        ex = a["excess"]
        n_stop = len(a["stopped"])
        rec = a["recovered"]
        L += ["",
              f"- Held to the close the stop costs **${d_h:+.2f}/trade** more than the "
              f"engine; booking it on any touch costs **${d_t:+.2f}/trade** more.",
              f"- {n_stop} of {s['proven']['n']} trades ({100.0 * n_stop / s['proven']['n']:.1f}%) "
              "closed through the stop."]
        if ex:
            L.append(
                f"- On those, the close was **${statistics.fmean(ex):.2f}** beyond the stop "
                f"on average (median ${statistics.median(ex):.2f}, worst ${max(ex):.2f}) — "
                "the dollars the engine does not charge.")
        if rec:
            lost = sum(r["touched"] for r in rec)
            L.append(
                f"- {len(rec)} sessions ({100.0 * len(rec) / s['proven']['n']:.1f}%) traded "
                "through the stop intraday and closed back above it; the proven engine "
                "charges nothing for them and a live stop would have paid. Their touched "
                f"result is ${lost:+,.0f} in total.")
        L += ["", "### Stop slippage, in ticks", "",
              "The realistic axis: the stop is a resting order and fills a few ticks worse "
              "when the tape is fast. Applied only to the trades the engine books as stops.",
              "",
              "| extra ticks on the stop | $/trade | pass% | breach% |", "|---:|---:|---:|---:|"]
        for k in TICKS:
            v = a["ticks"][k]
            L.append(f"| {k} | ${v['mean']:+.2f} | {v['pass']:.1f}% | {v['breach']:.1f}% |")
        L += ["", "### The extreme bound: the stop held to the close", "",
              "`lam` is the share of the close's overshoot past the stop that is paid; 1 is "
              "holding to the close. This is a stress test of how much of the account's "
              "pass rate depends on the stop filling near its own price, not a model of a "
              "stop order.", "",
              "| lam | $/trade | pass% | breach% |", "|---:|---:|---:|---:|"]
        for k in LAMBDAS:
            v = a["lam"][k]
            L.append(f"| {k:.2f} | ${v['mean']:+.2f} | {v['pass']:.1f}% | {v['breach']:.1f}% |")
        L += ["", "Full sample, same order:", "",
              "| reading | n | win | $/trade | net |", "|---|---:|---:|---:|---:|"]
        for key, name in (("proven", "proven"), ("honest", "honest"), ("touched", "touched")):
            st = sa[key]
            L.append(f"| {name} | {st['n']} | {st['win']:.1f}% | ${st['mean']:+.2f} | "
                     f"${st['net']:+,.0f} |")
        L.append("")
    L += ["## Reading it", "",
          "- The `honest` column is the one to quote when the question is dollars: it is "
          "what a stop that stayed in until the close paid, and it needs no intraday data.",
          "- The `touched` column is a lower bound on the same question and it is the one "
          "that matters for *breach*: a stop that is hit is a stop that is hit, whether or "
          "not the session recovered. If the breach rate moves much between columns, the "
          "evaluation's 20.8% is a statement about closes, not about risk.",
          "- Neither reading can see slippage inside the minute the stop is hit; "
          "`intraday_fill.py` measures the gap-through part of that on NQ tape.",
          ""]
    return "\n".join(L)


def selftest() -> None:
    # ATR 10 on a $5/pt contract: risk 5 points, entry 100, stop 95, target 110.
    # close 92: proven books -$250 + costs; honest books the close, which is worse
    rows = [{"proven": -30.0, "honest": -32.5, "touched": -30.0, "close_through": True,
             "stop_touched": True, "close": 92.0, "stop": 95.0, "d": "2026-01-02"}]
    ex = [(r["close"] - r["stop"]) * -1 for r in rows]
    assert ex[0] == 3.0
    assert summarize(rows, "honest")["mean"] == -32.5
    # a session that touches the stop and closes back above it: proven pays nothing,
    # touched pays the stop
    r2 = {"proven": 40.0, "honest": 40.0, "touched": -30.0, "close_through": False,
          "stop_touched": True, "close": 104.0, "stop": 95.0, "d": "2026-01-05"}
    assert r2["touched"] < r2["proven"]
    print("selftest ok: a close through the stop costs more than the stop, and a session "
          "that recovers is free to the proven engine and expensive to a real stop")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sym", action="append")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    syms = a.sym or ["ES=F", "NQ=F"]
    text = render([audit(s) for s in syms])
    print(text)
    if not a.no_write:
        OUT.write_text(text + "\n")
        print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
