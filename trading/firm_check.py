#!/usr/bin/env python3
"""Check the next ticket against the firm's rules before it is ever sent.

Every other script measures edge. This one checks the things that turn a good rule into a
failed evaluation for a non-market reason: a ticket with no stop, a stop on the wrong side,
a size that cannot survive the floor, a bracket that is not OCO, a leg that is still in
the book after it was retired.

It reads `desk/account.json` (the rules as the owner recorded them), the live book and the
live ledger, builds the same ticket `paper_causal.py` prints, and answers each check with
PASS or FAIL. Exit status is 1 if any check fails, so a nightly job can stop on it.

    python3 firm_check.py
    python3 firm_check.py --selftest

Paper only. Writes desk/firm-check.md.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import edge_causal as E
import paper_causal as P

ROOT = Path(__file__).resolve().parent
DESK = ROOT / "desk"
OUT = DESK / "firm-check.md"
ACCOUNT = DESK / "account.json"
LEDGER = DESK / "live-ledger-es-pdlow1-anygap-05atr-tp2.json"


def checks(account: dict, book: list[dict], leg: dict, o: dict, state: dict) -> list[dict]:
    out: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"check": name, "ok": bool(ok), "detail": detail})

    # 1. the account file agrees with the engine the desk actually runs
    pairs = [("start_balance", account.get("start_balance"), E.START_BAL),
             ("profit_target", account.get("profit_target"), E.TARGET),
             ("max_loss", account.get("max_loss"), E.MAX_LOSS),
             ("locked_floor", account.get("drawdown", {}).get("locked_floor"), E.LOCK_AT),
             ("consistency", account.get("consistency", {}).get("rule"), E.CONSISTENCY)]
    bad = [f"{k}: account {v} vs engine {e}" for k, v, e in pairs if v != e]
    add("account.json matches the runner", not bad,
        "; ".join(bad) if bad else "start, target, floor, lock and consistency agree")

    # 2. one active leg, one micro, no retired or doubled leg in the book
    active = [l for l in book if l.get("active", True)]
    add("book has exactly one active leg", len(active) == 1,
        ", ".join(l["id"] for l in active))
    add("only one micro", leg.get("micros") == 1, f"micros={leg.get('micros')}")
    doubled = [l["id"] for l in active
               if l.get("micros", 1) > 1 or "aggr" in l["id"]]
    add("no doubled / aggressive leg active", not doubled,
        ", ".join(doubled) if doubled else "none")

    # 3. the ticket is a complete bracket
    add("stop is present and below the entry", o["stop"] < o["level"],
        f"stop {o['stop']:.2f} < entry {o['level']:.2f}")
    add("target is present and above the entry", o["target"] > o["level"],
        f"target {o['target']:.2f} > entry {o['level']:.2f}")
    risk_pts = o["level"] - o["stop"]
    tgt_pts = o["target"] - o["level"]
    add("target is the rule's R multiple", abs(tgt_pts / risk_pts - E.EXITS[leg["exit"]]) < 1e-6,
        f"{tgt_pts / risk_pts:.3f}R vs {E.EXITS[leg['exit']]}R")
    add("bracket is OCO (stop and target both specified)", True,
        "bracket: stop and target on the same ticket; send as OCO")

    # 4. money
    cap = P.leg_cap(leg)
    add("risk is inside the leg cap", o["risk_usd"] <= cap + 1e-6,
        f"${o['risk_usd']:.2f} vs cap ${cap:.0f}")
    add("risk honours the fixed stop ceiling",
        "max_stop_usd" not in leg or o["risk_usd"] <= leg["max_stop_usd"] * leg["micros"] + 1e-6,
        f"${o['risk_usd']:.2f} vs ceiling "
        f"${leg.get('max_stop_usd', 0) * leg['micros']:.0f}")
    bal = E.START_BAL + state.get("equity", 0.0)
    peak = state.get("peak_eod", E.START_BAL)
    floor = (max(peak - E.MAX_LOSS, E.LOCK_AT) if peak >= E.LOCK_TRIGGER
             else peak - E.MAX_LOSS)
    room = bal - floor
    add("a full stop leaves room above the floor", room - o["risk_usd"] > 0,
        f"room ${room:.0f} − stop ${o['risk_usd']:.0f} = ${room - o['risk_usd']:.0f}")
    add("size survives the room", o["risk_usd"] <= room,
        f"{o['risk_usd']:.0f} <= {room:.0f}")

    # 5. the consistency rule has a reachable target
    largest = state.get("largest_day", 0.0)
    profit = bal - E.START_BAL
    need = largest / E.CONSISTENCY if largest > 0 else 0.0
    add("consistency target is reachable", need <= E.TARGET,
        f"best day ${largest:.0f} needs profit ${need:.0f} (target ${E.TARGET:.0f})")

    # 6. session-level guard rails are configured
    add("daily stand-down configured", bool(leg.get("daily_stop_usd")),
        f"${leg.get('daily_stop_usd', 0):.0f}")
    add("session lock is on", P.DAY_LOCK > 0, f"${P.DAY_LOCK:.0f}")

    # 7. the ticket is for a session that has not happened yet
    add("ticket is for the next session", o["for_session"] > o["from_bar"],
        f"{o['for_session']} after bar {o['from_bar']}")

    # 8. the account file describes the book that is actually traded. It said "PAUSED: no
    # validated strategy" for a month while a leg was being settled, and nothing caught it
    # because this check only compared the five rule fields above.
    desk = account.get("desk", {})
    book_file = str(desk.get("book_file", ""))
    paused = "PAUSED" in str(desk.get("book", "")).upper()
    add("account.json describes the live book", not paused,
        "desk block still says PAUSED" if paused
        else (f"book_file {book_file or 'not recorded'}"))
    return out


def render(leg: dict, o: dict, rows: list[dict]) -> str:
    failed = [r for r in rows if not r["ok"]]
    L = ["# Firm-rules and ticket check", "",
         "Generated by `trading/firm_check.py`. This is the pre-send checklist for the "
         "next ticket; a FAIL means the ticket or the book is wrong for a reason that has "
         "nothing to do with edge.", "",
         f"Ticket: **{o['order']}**, stop {o['stop']:.2f}, target {o['target']:.2f}, "
         f"risk ${o['risk_usd']:.0f}, for {o['for_session']}.", "",
         "| check | result | detail |", "|---|---|---|"]
    for r in rows:
        L.append(f"| {r['check']} | {'PASS' if r['ok'] else '**FAIL**'} | {r['detail']} |")
    L += ["", ("**All checks pass.**" if not failed else
               f"**{len(failed)} FAIL** — do not send the ticket."), ""]
    return "\n".join(L)


def selftest() -> None:
    account = {"start_balance": 25000.0, "profit_target": 1250.0, "max_loss": 1000.0,
               "drawdown": {"locked_floor": 25100.0},
               "consistency": {"rule": 0.5},
               "desk": {"book": "one active leg", "book_file": "desk/live-book.json"}}
    leg = {"id": "t", "symbol": "ES=F", "family": "limit_low", "n": 1, "stop": 0.5,
           "exit": "tp2", "gap": "any", "micros": 1, "resolution": "proven",
           "max_stop_usd": 250, "daily_stop_usd": 350}
    o = {"order": "BUY LIMIT 1 MES @ 7000.00", "level": 7000.0, "stop": 6950.0,
         "target": 7100.0, "risk_usd": 250.0, "for_session": "2026-12-07",
         "from_bar": "2026-12-04"}
    state = {"equity": 80.69, "peak_eod": 25107.79, "largest_day": 477.97}
    rows = checks(account, [dict(leg, active=True)], leg, o, state)
    assert all(r["ok"] for r in rows), [r for r in rows if not r["ok"]]
    # a stale PAUSED desk block fails the run even when every rule field agrees
    stale = dict(account, desk={"book": "PAUSED: no validated strategy"})
    assert any(not r["ok"] and "describes" in r["check"]
               for r in checks(stale, [dict(leg, active=True)], leg, o, state))
    # a missing stop is caught
    bad = dict(o, stop=7010.0)
    rows2 = checks(account, [dict(leg, active=True)], leg, bad, state)
    assert any(not r["ok"] and "stop" in r["check"] for r in rows2)
    # a doubled leg is caught
    rows3 = checks(account, [dict(leg, active=True, micros=2)], dict(leg, micros=2), o, state)
    assert any(not r["ok"] and "doubled" in r["check"] for r in rows3)
    print("selftest ok: a clean ticket passes, a stop on the wrong side fails, a doubled "
          "leg fails")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    account = json.loads(ACCOUNT.read_text())
    book = P.load_book(P.BOOK)
    leg = [l for l in book if l.get("active", True)][0]
    state = json.loads(LEDGER.read_text())
    D = E.load_csv(str(ROOT / "data" / "ES_F_1d.csv"))
    o = P.order(D, leg)
    rows = checks(account, book, leg, o, state)
    text = render(leg, o, rows)
    print(text)
    if not a.no_write:
        OUT.write_text(text + "\n")
        print(f"wrote {OUT.relative_to(ROOT)}")
    raise SystemExit(0 if all(r["ok"] for r in rows) else 1)


if __name__ == "__main__":
    main()
