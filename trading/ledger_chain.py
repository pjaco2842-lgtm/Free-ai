#!/usr/bin/env python3
"""Settlement telemetry and a hash-chained ledger.

The live ledger is a JSON file that the runner rewrites whole on every run. That is fine
for reading and bad for trusting: an edited or truncated file looks exactly like a real
one, and nothing records which bars, which runner and which rule produced a row.

This adds two things next to it, never replacing it:

  * telemetry  -- for each settlement batch, the sha256 of the bars file, the last bar it
                  contained, the runner's git commit, the rule's parameters and a UTC time;
  * a chain    -- one JSON line per settled trade, each carrying the previous line's hash,
                  so a changed, inserted or removed row breaks every later link.

The ledger stays the record. The chain is the proof that the record was not edited after
the fact, and the telemetry says what it was computed from.

    python3 ledger_chain.py --append     # chain any settled trade not yet chained
    python3 ledger_chain.py --verify     # walk every link; exit 1 if broken
    python3 ledger_chain.py --status
    python3 ledger_chain.py --selftest

Paper only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DESK = ROOT / "desk"
CHAIN = DESK / "settlement-chain.jsonl"
LIVE = DESK / "live-ledger-es-pdlow1-anygap-05atr-tp2.json"


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def digest(obj) -> str:
    return hashlib.sha256(_canon(obj).encode()).hexdigest()


def sha256_file(path: Path) -> str | None:
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return "unknown"


def records(path: Path = CHAIN) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def head(path: Path = CHAIN) -> str:
    recs = records(path)
    return recs[-1]["hash"] if recs else ""


def telemetry(symbol: str = "ES=F", leg: dict | None = None) -> dict:
    csv = ROOT / "data" / f"{symbol.replace('=', '')}_F_1d.csv"
    return {"data_file": csv.name, "data_sha256": sha256_file(csv),
            "data_last_bar": _last_bar(csv), "runner_commit": git_commit(),
            "leg": {k: (leg or {}).get(k) for k in
                    ("id", "symbol", "family", "n", "stop", "exit", "gap", "micros",
                     "max_stop_usd")}}


def _last_bar(path: Path) -> str | None:
    if not path.exists():
        return None
    last = None
    with path.open() as fh:
        for line in fh:
            s = line.strip()[:10]
            if len(s) == 10 and s[4] == "-" and s[:4].isdigit():
                last = s
    return last


def append_trades(leg_id: str, trades: list[dict], tel: dict,
                  path: Path = CHAIN) -> int:
    """Chain trades not already present (leg + date is the key). Returns rows added."""
    seen = {(r.get("leg"), r.get("trade", {}).get("date")) for r in records(path)}
    added = 0
    prev = head(path)
    rows = records(path)
    seq = rows[-1]["seq"] if rows else 0
    with path.open("a") as fh:
        for t in trades:
            key = (leg_id, t.get("date"))
            if key in seen:
                continue
            seq += 1
            rec = {"seq": seq, "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "kind": "settlement", "leg": leg_id, "trade": t,
                   "telemetry": tel, "prev": prev}
            rec["hash"] = digest(rec)
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
            prev = rec["hash"]
            seen.add(key)
            added += 1
    return added


def verify(path: Path = CHAIN) -> dict:
    recs = records(path)
    prev = ""
    for i, r in enumerate(recs):
        body = {k: v for k, v in r.items() if k != "hash"}
        if body.get("prev") != prev:
            return {"ok": False, "n": len(recs), "broken_at": i + 1,
                    "reason": "prev does not match the previous hash"}
        if digest(body) != r.get("hash"):
            return {"ok": False, "n": len(recs), "broken_at": i + 1,
                    "reason": "hash does not match the record"}
        if r.get("seq") != i + 1:
            return {"ok": False, "n": len(recs), "broken_at": i + 1,
                    "reason": f"seq {r.get('seq')} at position {i + 1}"}
        prev = r["hash"]
    return {"ok": True, "n": len(recs), "broken_at": None, "reason": None}


def status(path: Path = CHAIN) -> dict:
    recs = records(path)
    return {"rows": len(recs), "head": head(path),
            "first": recs[0]["trade"]["date"] if recs else None,
            "last": recs[-1]["trade"]["date"] if recs else None,
            "legs": sorted({r["leg"] for r in recs}),
            "commits": sorted({r.get("telemetry", {}).get("runner_commit", "?")
                               for r in recs}),
            "verify": verify(path)}


def selftest() -> None:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "chain.jsonl"
        tel = {"data_sha256": "abc", "runner_commit": "deadbeef"}
        assert append_trades("leg", [{"date": "2026-01-02", "usd": 5.0},
                                     {"date": "2026-01-05", "usd": -3.0}], tel, p) == 2
        assert verify(p)["ok"]
        # idempotent
        assert append_trades("leg", [{"date": "2026-01-02", "usd": 5.0}], tel, p) == 0
        # tampering breaks the chain
        lines = p.read_text().splitlines()
        rec = json.loads(lines[0])
        rec["trade"]["usd"] = 500.0
        lines[0] = json.dumps(rec, sort_keys=True)
        p.write_text("\n".join(lines) + "\n")
        v = verify(p)
        assert not v["ok"] and v["broken_at"] == 1, v
    print("selftest ok: rows chain, re-appending is a no-op, editing a row is detected")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--append", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    if a.append:
        if not LIVE.exists():
            raise SystemExit("no live ledger to chain")
        state = json.loads(LIVE.read_text())
        leg = {"id": state["book"], "symbol": "ES=F", "family": "limit_low", "n": 1,
               "stop": 0.5, "exit": "tp2", "gap": "any", "micros": 1,
               "max_stop_usd": 250}
        n = append_trades(state["book"], state.get("ledger", []), telemetry("ES=F", leg))
        print(f"chained {n} new trade(s); {status()['rows']} rows total")
        return
    if a.verify:
        v = verify()
        print(f"{'ok' if v['ok'] else 'BROKEN'}: {v['n']} rows"
              + ("" if v["ok"] else f", first bad row {v['broken_at']}: {v['reason']}"))
        raise SystemExit(0 if v["ok"] else 1)
    s = status()
    print(json.dumps(s, indent=2))


if __name__ == "__main__":
    main()
