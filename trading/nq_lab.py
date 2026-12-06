#!/usr/bin/env python3
"""The tier list, re-measured on 1-minute NQ futures instead of taken on trust.

A video ranks fifty popular strategies S to F on seven years of 5-minute NQ, one
micro, costs in, and six of the fifty are green in both halves of the sample. Its
S tier is two opening-range breakouts. That is a claim about *someone else's*
data and *someone else's* fill model, and this desk has already been burned once by
believing a published win rate (RESEARCH-LOG (v), item 4: a 70% win rate is a
property of where the target sits). So the tier list is treated as a set of
hypotheses to be re-measured here, not as a shopping list.

Data
    data/nq1m/NQ_1min_YYYY.csv - 1-minute NQ continuous front-month, 2019-2025,
    timestamps in UTC, sourced from the MIT-licensed Hugging Face dataset
    `mdelcristo/NQ-F_1min_OHLCV_Parquet`. Sessions are built in New York time, so
    the 09:30 open does not slide by an hour every November.

    This is unadjusted continuous data, so a roll can leave a step in the price.
    Every strategy that depends on an *opening range* is unaffected (the range is
    built inside one session, never across a roll), and gap strategies are the only
    ones that can read a roll as a gap, which is why they are reported with that
    caveat rather than adopted.

Fill model - deliberately pessimistic, because the published numbers are not
    * entry at the open of the bar after the signal (or at the stop level for a
      stop-order entry, which is a legal order you can actually leave);
    * stop-first: if one bar contains both the stop and the target, the stop is
      counted. A 5-minute bar cannot say which came first;
    * time exit at 15:55 New York, the last bar whose close is knowable inside the
      session;
    * costs: $1.24 commission per side and one tick of slippage per side, the
      desk's standing assumption. On MNQ (2.0 $/point, 0.25 tick) that is $3.48 a
      round trip, about 1.74 NQ points.

What is measured for each strategy
    * net dollars per trade, win rate, profit factor, average R;
    * the sample split in half by date - "green in both halves" is the video's own
      bar and it is the right one;
    * a random-entry null in the *same sessions*, with the same side mix, the same
      risk in points and the same target multiple: same frequency, same costs,
      same everything except the signal. If a rule cannot beat its own null, its
      win rate is decoration;
    * volume and buying/selling pressure at the entry, so the video's "see the
      volume, see the buyers" is tested as a filter rather than assumed.

Usage
    python3 nq_lab.py --all             # every strategy, halves and null
    python3 nq_lab.py --all --fast      # skip the null (quick pass)
    python3 nq_lab.py --one fc_dir_2r   # one strategy in detail
    python3 nq_lab.py --filters         # volume / pressure filter study on the S tier
    python3 nq_lab.py --eval fc_dir_2r  # Lucid eval walk: pass, breach, median sessions
    python3 nq_lab.py --selftest        # fixture checks, no data needed
"""
from __future__ import annotations

import argparse
import csv
import glob
import math
import random
import statistics
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "nq1m"
# Which contract's minutes to load. The lab was NQ-only; ES intraday, once accepted by
# data_acq.py, is the same schema in its own directory, so the pattern is a flag.
PATTERN = "NQ_1min_*.csv"
OUT = ROOT / "desk" / "nq-lab.md"

ET = ZoneInfo("America/New_York")

# ---- instrument and costs (MNQ, one micro) --------------------------------
MULT = 2.0            # dollars per NQ point, micro
TICK = 0.25           # price increment
COMM = 1.24           # commission per side
SLIP_TICKS = 1.0      # slippage per side, in ticks (--slip overrides)

RTH_OPEN, RTH_CLOSE = 9 * 60 + 30, 16 * 60
LAST_MIN = 15 * 60 + 55        # last exit minute
NO_NEW_AFTER = 15 * 60         # no new entries after 15:00

START_EQUITY = 25_000.0
TARGET = 1_250.0
FLOOR = 1_000.0
LOCK_AT = 100.0                # trailing floor unlocks $100 above start
CONSISTENCY = 0.50


def friction_usd() -> float:
    """Round-trip cost in dollars: commissions both sides plus slippage both sides."""
    return 2 * COMM + 2 * SLIP_TICKS * TICK * MULT


# --------------------------------------------------------------------------- data
@dataclass
class Session:
    date: str
    bars: list = field(default_factory=list)      # 1-min: (min, o, h, l, c, v)
    o5: list = field(default_factory=list)        # 5-min bars, same tuple shape
    idx5: dict = field(default_factory=dict)      # 5-min bar minute -> index in B5
    high: float = 0.0
    low: float = 0.0
    close: float = 0.0
    open: float = 0.0
    atr_d: float = 0.0                            # daily RTH ATR(14), points
    prior_high: float = None
    prior_low: float = None
    prior_close: float = None
    rvol_base: dict = field(default_factory=dict) # minute -> median volume, prior 20 sessions


def _f(x) -> float:
    return float(x)


def load_sessions(paths=None, start=None, end=None) -> OrderedDict:
    """Build RTH sessions from 1-minute UTC CSVs. Ordered by date."""
    paths = paths or sorted(glob.glob(str(DATA / PATTERN)))
    if not paths:
        raise SystemExit(f"no 1-minute files in {DATA} - see the module docstring")
    raw = OrderedDict()
    for path in paths:
        with open(path, newline="") as fh:
            for row in csv.DictReader(fh):
                stamp = row["date"].strip()
                try:
                    loc = datetime.strptime(stamp, "%Y-%m-%d %H:%M").replace(
                        tzinfo=timezone.utc).astimezone(ET)
                    bar = (loc.hour * 60 + loc.minute, _f(row["open"]), _f(row["high"]),
                           _f(row["low"]), _f(row["close"]), float(row["volume"]))
                except (KeyError, ValueError):
                    continue
                raw.setdefault(loc.strftime("%Y-%m-%d"), []).append(bar)

    sessions = OrderedDict()
    for day, bars in raw.items():
        if start and day < start:
            continue
        if end and day > end:
            continue
        rth = [b for b in bars if RTH_OPEN <= b[0] < RTH_CLOSE]
        if len(rth) < 60:                       # holidays and half sessions
            continue
        s = Session(date=day, bars=rth)
        s.open, s.close = rth[0][1], rth[-1][4]
        s.high = max(b[2] for b in rth)
        s.low = min(b[3] for b in rth)
        sessions[day] = s

    # prior-day fields and daily ATR
    prev = None
    trs = []
    for day, s in sessions.items():
        if prev is not None:
            s.prior_high, s.prior_low, s.prior_close = prev.high, prev.low, prev.close
            tr = max(s.high - s.low, abs(s.high - prev.close), abs(s.low - prev.close))
            trs.append(tr)
            s.atr_d = statistics.mean(trs[-14:])
        else:
            trs.append(s.high - s.low)
        prev = s

    # 5-minute bars plus a flat chronological index for indicators
    flat = []
    for day, s in sessions.items():
        buckets = OrderedDict()
        for mn, o, h, l, c, v in s.bars:
            key = RTH_OPEN + ((mn - RTH_OPEN) // 5) * 5
            if key in buckets:
                b = buckets[key]
                buckets[key] = (key, b[1], max(b[2], h), min(b[3], l), c, b[5] + v)
            else:
                buckets[key] = (key, o, h, l, c, v)
        s.o5 = list(buckets.values())
        for k, bar in enumerate(s.o5):
            s.idx5[bar[0]] = len(flat)
            flat.append((day, bar))
    return sessions, flat


def ema_series(values, span):
    k = 2.0 / (span + 1.0)
    out, prev = [], None
    for v in values:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def atr_series(bars, span=14):
    trs, out = [], []
    for i, (mn, o, h, l, c, v) in enumerate(bars):
        if i == 0:
            tr = h - l
        else:
            pc = bars[i - 1][4]
            tr = max(h - l, abs(h - pc), abs(l - pc))
        trs.append(tr)
        out.append(statistics.mean(trs[-span:]))
    return out


def rsi_series(closes, span=14):
    out = [50.0] * len(closes)
    gains = losses = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g, l = max(d, 0.0), max(-d, 0.0)
        if i <= span:
            gains += g
            losses += l
            if i == span:
                gains /= span
                losses /= span
            out[i] = 50.0
            continue
        gains = (gains * (span - 1) + g) / span
        losses = (losses * (span - 1) + l) / span
        out[i] = 100.0 if losses == 0 else 100.0 - 100.0 / (1.0 + gains / losses)
    return out


# ---------------------------------------------------------------- indicators
class Ctx:
    """Indicator context over the flat 5-minute sequence + per-session VWAP."""

    def __init__(self, sessions, flat):
        self.sessions = sessions
        self.flat = flat
        closes = [b[4] for _, b in flat]
        self.ema9 = ema_series(closes, 9)
        self.ema20 = ema_series(closes, 20)
        self.ema21 = ema_series(closes, 21)
        self.ema50 = ema_series(closes, 50)
        self.ema200 = ema_series(closes, 200)
        self.atr5 = atr_series([b for _, b in flat], 14)
        self.rsi14 = rsi_series(closes, 14)
        # bollinger 20/2 on 5-minute closes
        self.bb_mid, self.bb_up, self.bb_dn = [], [], []
        for i in range(len(closes)):
            if i < 19:
                self.bb_mid.append(closes[i])
                self.bb_up.append(closes[i])
                self.bb_dn.append(closes[i])
                continue
            window = closes[i - 19:i + 1]
            m = statistics.mean(window)
            sd = statistics.pstdev(window)
            self.bb_mid.append(m)
            self.bb_up.append(m + 2 * sd)
            self.bb_dn.append(m - 2 * sd)
        # per-session VWAP, sigma bands and volume profile, computed on 1-minute bars
        for day, s in sessions.items():
            cum_pv = cum_v = cum_p2v = 0.0
            s.vwap, s.vsig, s.clv, s.cum_delta = {}, {}, {}, {}
            run = 0.0
            for mn, o, h, l, c, v in s.bars:
                tp = (h + l + c) / 3.0
                cum_pv += tp * v
                cum_p2v += tp * tp * v
                cum_v += v
                if cum_v > 0:
                    s.vwap[mn] = cum_pv / cum_v
                    var = max(cum_p2v / cum_v - (s.vwap[mn]) ** 2, 0.0)
                    s.vsig[mn] = math.sqrt(var)
                else:
                    s.vwap[mn] = c
                    s.vsig[mn] = 0.0
                rng = h - l
                s.clv[mn] = 0.0 if rng <= 0 else ((c - l) - (h - c)) / rng
                run += v * s.clv[mn]
                s.cum_delta[mn] = run


# ------------------------------------------------------------------ resolution
def _bar_index(sess, minute):
    """Index of the first 1-minute bar at or after `minute`."""
    for i, b in enumerate(sess.bars):
        if b[0] >= minute:
            return i
    return None


def resolve(sess, i0, entry, side, stop, tgt, last_min=LAST_MIN):
    """Walk 1-minute bars from i0. Stop-first when a bar holds both. Returns (px, minute, why)."""
    if i0 is None or i0 >= len(sess.bars):
        return None
    for j in range(i0, len(sess.bars)):
        mn, o, h, l, c, v = sess.bars[j]
        if mn > last_min:
            break
        if side > 0:
            if l <= stop:
                return stop, mn, "stop"
            if tgt is not None and h >= tgt:
                return tgt, mn, "target"
        else:
            if h >= stop:
                return stop, mn, "stop"
            if tgt is not None and l <= tgt:
                return tgt, mn, "target"
    j = i0
    for k in range(i0, len(sess.bars)):
        if sess.bars[k][0] <= last_min:
            j = k
        else:
            break
    return sess.bars[j][4], sess.bars[j][0], "time"


def resolve_stop_entry(sess, from_min, level, side, stop=None, tgt=None,
                       until_min=NO_NEW_AFTER, last_min=LAST_MIN):
    """Stop-order entry at `level`; returns (entry_px, i_bar) or None.

    A buy stop left at `level` does not fill at `level` when the next bar opens
    already through it - it fills at that (worse) open. Filling at the level in
    that case is a free option and it is the single biggest way a breakout
    backtest lies: the strongest candles are exactly the ones that open through
    the level. Returns None when the setup is already invalid at the open.
    """
    i = _bar_index(sess, from_min)
    if i is None:
        return None
    for j in range(i, len(sess.bars)):
        mn, o, h, l, c, v = sess.bars[j]
        if mn > until_min:
            return None
        if side > 0 and h >= level:
            px = max(level, o)
            if stop is not None and px <= stop:
                return None
            return px, j
        if side < 0 and l <= level:
            px = min(level, o)
            if stop is not None and px >= stop:
                return None
            return px, j
    return None


def resolve_limit_entry(sess, from_min, level, side, until_min=NO_NEW_AFTER):
    """Resting limit order at `level`. A limit fills at the level or better, never worse.

    Unlike a buy stop, a buy limit that the bar opens *below* fills at that better
    open - which is the honest reading of "buy the retest". Returns (px, i_bar).
    """
    i = _bar_index(sess, from_min)
    if i is None:
        return None
    for j in range(i, len(sess.bars)):
        mn, o, h, l, c, v = sess.bars[j]
        if mn > until_min:
            return None
        if side > 0:
            if o <= level:
                return o, j
            if l <= level:
                return level, j
        else:
            if o >= level:
                return o, j
            if h >= level:
                return level, j
    return None


def valid_setup(entry, side, stop) -> bool:
    """Is the stop still on the losing side of the fill? Prior-bar stops can be stale."""
    return (entry > stop) if side > 0 else (entry < stop)


def trade(sess, entry_i, entry_px, side, stop, tgt, tag, extra=None):
    # A stop on the winning side is not a stop: it books every loss as a win. The
    # FVG module shipped that bug for one afternoon and 855 "stops" were profits.
    if not valid_setup(entry_px, side, stop):
        raise AssertionError(f"stop {stop} is not on the losing side of {entry_px} "
                             f"for side {side} ({tag})")
    r = resolve(sess, entry_i, entry_px, side, stop, tgt)
    if r is None:
        return None
    exit_px, exit_min, why = r
    points = (exit_px - entry_px) * side
    risk_pts = abs(entry_px - stop)
    usd = points * MULT - friction_usd()
    return {
        "date": sess.date, "tag": tag, "side": side, "entry": entry_px,
        "stop": stop, "target": tgt, "exit": exit_px, "exit_min": exit_min,
        "why": why, "points": points, "risk_pts": risk_pts,
        "risk_usd": risk_pts * MULT, "usd": usd,
        "r": points / risk_pts if risk_pts > 0 else 0.0,
        "entry_min": sess.bars[entry_i][0] if entry_i is not None else None,
        "extra": extra or {},
    }


# ----------------------------------------------------------------- strategies
def sig_first_candle(ctx, mode="direction", target_r=2.0, hold=False):
    """Zarattini & Aziz (2023) first-candle rule, and its breakout reading.

    direction: side is the sign of the first 5-minute candle, entry at the 09:35
               open, stop at that candle's opposite extreme.
    break:     a stop order at the first candle's high/low, same stop.
    """
    out = []
    for day, s in ctx.sessions.items():
        if not s.o5:
            continue
        mn, o, h, l, c, v = s.o5[0]
        if mn != RTH_OPEN:
            continue
        i = _bar_index(s, RTH_OPEN + 5)
        if i is None:
            continue
        if mode == "direction":
            side = 0 if c == o else (1 if c > o else -1)
            if side == 0:
                continue
            entry_px = s.bars[i][1]
            stop = l if side > 0 else h
            if not valid_setup(entry_px, side, stop):
                continue                        # 09:35 already through the candle
            risk = abs(entry_px - stop)
            if risk <= 0:
                continue
            tgt = None if hold else entry_px + side * target_r * risk
            t = trade(s, i, entry_px, side, stop, tgt, "fc_" + mode)
        else:
            side = 1
            # First side to break wins. Testing the long over the whole session and
            # only then considering the short would let the short be taken on days
            # where the high was *never* touched again - that is the future deciding
            # the entry, and it manufactured a 92% win rate on 404 trades.
            up = resolve_stop_entry(s, RTH_OPEN + 5, h, 1, l)
            dn = resolve_stop_entry(s, RTH_OPEN + 5, l, -1, h)
            if up and dn and up[1] == dn[1]:
                up = dn = None              # both sides inside one minute: ambiguous
            pick = None
            if up and (not dn or up[1] < dn[1]):
                pick = (up, 1, l, "fc_break_up")
            elif dn:
                pick = (dn, -1, h, "fc_break_dn")
            t = None
            if pick:
                (px, j), sd, stop, tag = pick
                risk = abs(px - stop)
                if risk > 0:
                    tgt = None if hold else px + sd * target_r * risk
                    t = trade(s, j, px, sd, stop, tgt, tag)
        if t:
            t["extra"]["range_pct"] = 100.0 * (h - l) / c
            out.append(t)
    return out


def sig_orb(ctx, minutes=15, target_r=2.0, hold=False, max_range_pct=None,
            delta_filter=False):
    """Classic opening range: stop order at the range edge, opposite side as stop.

    delta_filter keeps a break only when the session's cumulative signed volume
    (volume weighted by each bar's close location, the best buyer/seller proxy
    1-minute OHLCV can carry) already agrees with its direction - the video's
    "see the buyers" as a testable condition rather than a vibe.
    """
    out = []
    for day, s in ctx.sessions.items():
        end = RTH_OPEN + minutes
        bars = [b for b in s.bars if RTH_OPEN <= b[0] < end]
        if len(bars) < minutes - 5:
            continue
        hi = max(b[2] for b in bars)
        lo = min(b[3] for b in bars)
        px_ref = bars[-1][4]
        if max_range_pct and (hi - lo) / px_ref * 100.0 > max_range_pct:
            continue
        risk = hi - lo
        if risk <= 0:
            continue
        taken = None
        res = resolve_stop_entry(s, end, hi, 1, lo)
        if res:
            taken = trade(s, res[1], res[0], 1, lo,
                          None if hold else res[0] + target_r * risk, f"orb{minutes}")
            taken["extra"]["range_pts"] = risk
        res = resolve_stop_entry(s, end, lo, -1, hi)
        if res:
            t2 = trade(s, res[1], res[0], -1, hi,
                       None if hold else res[0] - target_r * risk, f"orb{minutes}")
            t2["extra"]["range_pts"] = risk
            if taken is None or (t2["entry_min"] or 9999) < (taken["entry_min"] or 9999):
                taken = t2
        if taken and delta_filter:
            mn = taken["entry_min"]
            d = s.cum_delta.get(mn)
            if d is None or (d > 0) != (taken["side"] > 0):
                taken = None
        if taken:
            out.append(taken)
    return out


def _session_atr(sess, minute, ctx):
    i = sess.idx5.get(RTH_OPEN + ((minute - RTH_OPEN) // 5) * 5)
    if i is None:
        return None
    a = ctx.atr5[i]
    return a if a > 0 else None


def sig_ema_cross(ctx, fast=20, slow=50, target_r=2.0, stop_atr=1.0):
    f = {9: ctx.ema9, 20: ctx.ema20, 21: ctx.ema21, 50: ctx.ema50, 200: ctx.ema200}[fast]
    sl = {9: ctx.ema9, 20: ctx.ema20, 21: ctx.ema21, 50: ctx.ema50, 200: ctx.ema200}[slow]
    out = []
    for day, s in ctx.sessions.items():
        prev = None
        for k, bar in enumerate(s.o5):
            i = s.idx5[bar[0]]
            if i < 1:
                continue
            a, b = f[i - 1] - sl[i - 1], f[i] - sl[i]
            if prev is None:
                prev = a
                continue
            side = 0
            if prev <= 0 < b:
                side = 1
            elif prev >= 0 > b:
                side = -1
            prev = b
            if not side:
                continue
            if bar[0] < RTH_OPEN + 20 or bar[0] > NO_NEW_AFTER:
                continue
            nxt = _bar_index(s, bar[0] + 5)
            atr = ctx.atr5[i]
            if nxt is None or atr <= 0:
                break
            entry = s.bars[nxt][1]
            stop = entry - side * stop_atr * atr
            tgt = entry + side * target_r * stop_atr * atr
            t = trade(s, nxt, entry, side, stop, tgt, f"ema{fast}_{slow}")
            if t:
                out.append(t)
            break
    return out


def sig_soldiers(ctx, target_r=2.0, n=3):
    """Three consecutive same-direction 5-minute candles from the open."""
    out = []
    for day, s in ctx.sessions.items():
        bars = s.o5[:n + 1]
        if len(bars) < n + 1 or bars[0][0] != RTH_OPEN:
            continue
        dirs = [(1 if b[4] > b[1] else -1 if b[4] < b[1] else 0) for b in bars[:n]]
        if abs(sum(dirs)) != n:
            continue
        side = dirs[0]
        entry_bar = bars[n]
        nxt = _bar_index(s, entry_bar[0])
        if nxt is None:
            continue
        entry = s.bars[nxt][1]
        lows = min(b[3] for b in bars[:n])
        highs = max(b[2] for b in bars[:n])
        stop = lows if side > 0 else highs
        if not valid_setup(entry, side, stop):
            continue
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        t = trade(s, nxt, entry, side, stop, entry + side * target_r * risk,
                  "soldiers3")
        if t:
            out.append(t)
    return out


def sig_gap_go(ctx, target_r=2.0, gap_atr=0.10):
    out = []
    for day, s in ctx.sessions.items():
        if s.prior_close is None or s.atr_d <= 0 or not s.o5:
            continue
        gap = s.open - s.prior_close
        if abs(gap) < gap_atr * s.atr_d:
            continue
        side = 1 if gap > 0 else -1
        i = _bar_index(s, RTH_OPEN + 5)
        if i is None:
            continue
        spread = [b for b in s.o5 if b[0] == RTH_OPEN]
        if not spread:
            continue
        entry = s.bars[i][1]
        stop = min(spread[0][3], spread[0][1]) if side > 0 else max(spread[0][2], spread[0][1])
        if not valid_setup(entry, side, stop):
            continue
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        t = trade(s, i, entry, side, stop, entry + side * target_r * risk, "gap_go")
        if t:
            out.append(t)
    return out


def sig_rsi(ctx, lo=30.0, hi=70.0, target_r=1.0, stop_atr=1.0):
    out = []
    for day, s in ctx.sessions.items():
        for k, bar in enumerate(s.o5):
            i = s.idx5[bar[0]]
            if i < 15 or bar[0] > NO_NEW_AFTER:
                continue
            a, b = ctx.rsi14[i - 1], ctx.rsi14[i]
            side = 1 if (a <= lo < b) else -1 if (a >= hi > b) else 0
            if not side:
                continue
            nxt = _bar_index(s, bar[0] + 5)
            atr = ctx.atr5[i]
            if nxt is None or atr <= 0:
                break
            entry = s.bars[nxt][1]
            stop = entry - side * stop_atr * atr
            t = trade(s, nxt, entry, side, stop,
                      entry + side * target_r * stop_atr * atr, "rsi")
            if t:
                out.append(t)
            break
    return out


def sig_vwap_fade(ctx, sigma=2.0, target_r=1.0, stop_atr=1.0):
    out = []
    for day, s in ctx.sessions.items():
        for k, bar in enumerate(s.o5):
            i = s.idx5[bar[0]]
            mn = bar[0]
            if mn < RTH_OPEN + 30 or mn > NO_NEW_AFTER:
                continue
            vw = s.vwap.get(mn)
            sg = s.vsig.get(mn)
            if vw is None or not sg or sg <= 0:
                continue
            side = 0
            if bar[4] > vw + sigma * sg:
                side = -1
            elif bar[4] < vw - sigma * sg:
                side = 1
            if not side:
                continue
            nxt = _bar_index(s, mn + 5)
            atr = ctx.atr5[i]
            if nxt is None or atr <= 0:
                break
            entry = s.bars[nxt][1]
            stop = entry - side * stop_atr * atr
            risk = abs(entry - stop)
            tgt = vw if abs(vw - entry) > 0.2 * risk else entry + side * target_r * risk
            t = trade(s, nxt, entry, side, stop, tgt, f"vwap{sigma:g}s")
            if t:
                t["extra"]["dist_sigma"] = (entry - vw) / sg
                out.append(t)
            break
    return out


def sig_vwap_bounce(ctx, target_r=2.0, stop_atr=1.0, band=0.25):
    out = []
    for day, s in ctx.sessions.items():
        for k, bar in enumerate(s.o5):
            mn = bar[0]
            i = s.idx5[mn]
            if mn < RTH_OPEN + 30 or mn > NO_NEW_AFTER:
                continue
            vw = s.vwap.get(mn)
            sg = s.vsig.get(mn)
            if vw is None or not sg:
                continue
            side = 0
            if bar[3] <= vw + band * sg and bar[4] > vw and bar[4] > bar[1]:
                side = 1
            elif bar[2] >= vw - band * sg and bar[4] < vw and bar[4] < bar[1]:
                side = -1
            if not side:
                continue
            nxt = _bar_index(s, mn + 5)
            atr = ctx.atr5[i]
            if nxt is None or atr <= 0:
                break
            entry = s.bars[nxt][1]
            stop = entry - side * stop_atr * atr
            t = trade(s, nxt, entry, side, stop,
                      entry + side * target_r * stop_atr * atr, "vwap_bounce")
            if t:
                out.append(t)
            break
    return out


def sig_boll(ctx, target_r=1.0, stop_atr=1.0):
    out = []
    for day, s in ctx.sessions.items():
        for k, bar in enumerate(s.o5):
            mn = bar[0]
            i = s.idx5[mn]
            if i < 20 or mn < RTH_OPEN + 30 or mn > NO_NEW_AFTER:
                continue
            pc = ctx.flat[i - 1][1][4]
            side = 0
            if pc <= ctx.bb_dn[i - 1] and bar[4] > ctx.bb_dn[i]:
                side = 1
            elif pc >= ctx.bb_up[i - 1] and bar[4] < ctx.bb_up[i]:
                side = -1
            if not side:
                continue
            nxt = _bar_index(s, mn + 5)
            atr = ctx.atr5[i]
            if nxt is None or atr <= 0:
                break
            entry = s.bars[nxt][1]
            stop = entry - side * stop_atr * atr
            mid = ctx.bb_mid[i]
            risk = abs(entry - stop)
            tgt = mid if abs(mid - entry) > 0.2 * risk else entry + side * target_r * risk
            t = trade(s, nxt, entry, side, stop, tgt, "boll")
            if t:
                out.append(t)
            break
    return out


def sig_sweep(ctx, target_r=2.0, stop_atr=0.25, window=(RTH_OPEN + 5, 14 * 60)):
    """Liquidity sweep: take out the prior session's high/low and close back inside."""
    out = []
    for day, s in ctx.sessions.items():
        if s.prior_high is None:
            continue
        for k, bar in enumerate(s.o5):
            mn = bar[0]
            i = s.idx5[mn]
            if mn < window[0] or mn > window[1]:
                continue
            atr = ctx.atr5[i]
            if atr <= 0:
                continue
            side = 0
            if bar[2] > s.prior_high and bar[4] < s.prior_high:
                side = -1
            elif bar[3] < s.prior_low and bar[4] > s.prior_low:
                side = 1
            if not side:
                continue
            nxt = _bar_index(s, mn + 5)
            if nxt is None:
                break
            entry = s.bars[nxt][1]
            stop = (bar[2] + stop_atr * atr) if side < 0 else (bar[3] - stop_atr * atr)
            if not valid_setup(entry, side, stop):
                break
            risk = abs(entry - stop)
            if risk <= 0:
                break
            t = trade(s, nxt, entry, side, stop,
                      entry + side * target_r * risk, "sweep")
            if t:
                out.append(t)
            break
    return out


def sig_fvg(ctx, target_r=2.0, window="day"):
    """Fair value gap retest, as a resting limit at the near edge of the gap.

    A gap on 5-minute bars: three bars where bar k's low is above bar k-2's high
    (bullish) or bar k's high is below bar k-2's low (bearish). The zone is the
    space between them. The entry is a limit at the edge price would touch first
    - the top of a bullish gap, the bottom of a bearish one - and the stop is the
    far edge of the zone, which is what makes the retest a defined-risk trade.

    window='silver' restricts signals to gaps forming between 10:00 and 11:00.
    """
    out = []
    tag = "fvg" + ("_sb" if window == "silver" else "")
    for day, s in ctx.sessions.items():
        for k in range(2, len(s.o5)):
            b0, b2 = s.o5[k - 2], s.o5[k]
            formed = s.o5[k][0]
            if window == "silver" and not (10 * 60 <= formed < 11 * 60):
                continue
            if b2[3] > b0[2]:                       # bullish gap
                entry_lv, stop, side = b2[3], b0[2], 1
            elif b2[2] < b0[3]:                     # bearish gap
                entry_lv, stop, side = b2[2], b0[3], -1
            else:
                continue
            risk = abs(entry_lv - stop)
            if risk <= 0:
                continue
            res = resolve_limit_entry(s, formed + 5, entry_lv, side)
            if not res:
                continue
            px, j = res
            # the stop must still be on the far side of the fill, otherwise the
            # setup is already invalid and the "risk" is fiction
            if (side > 0 and px <= stop) or (side < 0 and px >= stop):
                continue
            rk = abs(px - stop)
            t = trade(s, j, px, side, stop, px + side * target_r * rk, tag)
            if t:
                t["extra"]["gap_pts"] = round(risk, 2)
                out.append(t)
            break                                   # one trade a session
    return out


def sig_drift(ctx, side=1, target_r=2.0):
    """Control, not a strategy: enter at 09:35 on a fixed side every session.

    If a breakout rule cannot beat this, the rule is not a rule - it is the sample's
    upward drift wearing a costume. 2019-2025 NQ rose about eightfold, so this
    control is mandatory before any long-biased result is believed.
    """
    out = []
    for day, s in ctx.sessions.items():
        if not s.o5 or s.o5[0][0] != RTH_OPEN:
            continue
        i = _bar_index(s, RTH_OPEN + 5)
        if i is None:
            continue
        o, h, l = s.o5[0][1], s.o5[0][2], s.o5[0][3]
        entry = s.bars[i][1]
        stop = l if side > 0 else h
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        t = trade(s, i, entry, side, stop, entry + side * target_r * risk, "drift")
        if t:
            out.append(t)
    return out


def sig_bos(ctx, target_r=2.0, stop_atr=1.0):
    """Break of structure: 5-minute close beyond the session's own prior swing high/low."""
    out = []
    for day, s in ctx.sessions.items():
        swings_h, swings_l = [], []
        broke = False
        for k in range(3, len(s.o5)):
            bar = s.o5[k]
            mn = bar[0]
            i = s.idx5[mn]
            if mn < RTH_OPEN + 30 or mn > NO_NEW_AFTER:
                continue
            atr = ctx.atr5[i]
            if atr <= 0:
                continue
            prior = s.o5[:k]
            sh = max(b[2] for b in prior)
            sl = min(b[3] for b in prior)
            side = 0
            if bar[4] > sh:
                side = 1
            elif bar[4] < sl:
                side = -1
            if not side:
                continue
            nxt = _bar_index(s, mn + 5)
            if nxt is None:
                break
            entry = s.bars[nxt][1]
            stop = entry - side * stop_atr * atr
            t = trade(s, nxt, entry, side, stop,
                      entry + side * target_r * stop_atr * atr, "bos")
            if t:
                out.append(t)
            broke = True
            break
    return out


CONTROLS = OrderedDict([
    ("ctl_long",  lambda c: sig_drift(c, 1, 2.0)),
    ("ctl_short", lambda c: sig_drift(c, -1, 2.0)),
])

STRATEGIES = OrderedDict([
    # S tier - opening range breakouts
    ("fc_dir_10r",   lambda c: sig_first_candle(c, "direction", 10.0)),
    ("fc_dir_2r",    lambda c: sig_first_candle(c, "direction", 2.0)),
    ("fc_dir_close", lambda c: sig_first_candle(c, "direction", 0, hold=True)),
    ("fc_break_2r",  lambda c: sig_first_candle(c, "break", 2.0)),
    ("orb15_1r",     lambda c: sig_orb(c, 15, 1.0)),
    ("orb15_2r",     lambda c: sig_orb(c, 15, 2.0)),
    ("orb15_close",  lambda c: sig_orb(c, 15, 0, hold=True)),
    ("orb15_2r_f",   lambda c: sig_orb(c, 15, 2.0, max_range_pct=0.85)),
    ("orb30_1r",     lambda c: sig_orb(c, 30, 1.0)),
    ("orb30_2r",     lambda c: sig_orb(c, 30, 2.0)),
    ("orb30_close",  lambda c: sig_orb(c, 30, 0, hold=True)),
    ("orb15_delta",  lambda c: sig_orb(c, 15, 2.0, delta_filter=True)),
    ("orb30_delta",  lambda c: sig_orb(c, 30, 2.0, delta_filter=True)),
    ("orb60_delta",  lambda c: sig_orb(c, 60, 2.0, delta_filter=True)),
    # A tier
    ("soldiers3",    lambda c: sig_soldiers(c, 2.0)),
    ("silver_2r",    lambda c: sig_fvg(c, 2.0, "silver")),
    # B tier
    ("ema20_50",     lambda c: sig_ema_cross(c, 20, 50, 2.0)),
    ("gap_go",       lambda c: sig_gap_go(c, 2.0)),
    # C tier
    ("ema50_200",    lambda c: sig_ema_cross(c, 50, 200, 2.0)),
    ("fvg_2r",       lambda c: sig_fvg(c, 2.0, "day")),
    ("judas",        lambda c: sig_sweep(c, 2.0, 0.25, (10 * 60, 12 * 60))),
    # D tier
    ("rsi",          lambda c: sig_rsi(c, 30, 70, 1.0)),
    ("vwap_bounce",  lambda c: sig_vwap_bounce(c, 2.0)),
    ("ema9_21",      lambda c: sig_ema_cross(c, 9, 21, 2.0)),
    ("bos",          lambda c: sig_bos(c, 2.0)),
    # F tier
    ("vwap2s_fade",  lambda c: sig_vwap_fade(c, 2.0, 1.0)),
    ("boll_bounce",  lambda c: sig_boll(c, 1.0)),
    ("sweep",        lambda c: sig_sweep(c, 2.0, 0.25)),
])


# -------------------------------------------------------------------- metrics
def summarize(trades) -> dict:
    if not trades:
        return {"n": 0, "net": 0.0, "per": 0.0, "win": 0.0, "pf": 0.0,
                "r": 0.0, "risk": 0.0, "pts": 0.0}
    usd = [t["usd"] for t in trades]
    gross_w = sum(u for u in usd if u > 0)
    gross_l = -sum(u for u in usd if u < 0)
    return {
        "n": len(usd), "net": sum(usd), "per": sum(usd) / len(usd),
        "win": 100.0 * sum(1 for u in usd if u > 0) / len(usd),
        "pf": (gross_w / gross_l) if gross_l > 0 else float("inf"),
        "r": statistics.mean(t["r"] for t in trades),
        "risk": statistics.median(t["risk_usd"] for t in trades),
        "pts": statistics.mean(t["points"] for t in trades),
    }


def halves(trades):
    dates = sorted({t["date"] for t in trades})
    if len(dates) < 8:
        return None, None
    cut = dates[len(dates) // 2]
    a = [t for t in trades if t["date"] < cut]
    b = [t for t in trades if t["date"] >= cut]
    return summarize(a), summarize(b)


def bootstrap_ci(values, runs=1000, lo=2.5, hi=97.5, seed=7):
    rnd = random.Random(seed)
    means = []
    n = len(values)
    for _ in range(runs):
        means.append(sum(rnd.choice(values) for _ in range(n)) / n)
    means.sort()
    return means[int(lo / 100 * runs)], means[int(hi / 100 * runs)]


def null_test(ctx, trades, draws=8, seed=11, sample_cap=700):
    """Two nulls, because they answer different questions.

    random side - a coin flip for direction, random minute, same risk in points,
                  same target multiple, same session, same costs. This is the
                  desk's standing null.
    same side   - the real side, random minute. On a market that rose 8x in the
                  sample, a long-biased breakout can beat the coin flip while its
                  *timing* carries nothing. The same-side null prices that: it
                  isolates when you enter instead of which way you lean.
    """
    if not trades:
        return None
    rnd = random.Random(seed)
    pool = trades if len(trades) <= sample_cap else rnd.sample(trades, sample_cap)
    avail_cache = {}
    for t in pool:
        d = t["date"]
        if d not in avail_cache:
            s = ctx.sessions[d]
            avail_cache[d] = [b[0] for b in s.bars
                              if RTH_OPEN + 5 <= b[0] <= 14 * 60 + 30] or None
    nul = []
    for t in pool:
        s = ctx.sessions[t["date"]]
        avail = avail_cache.get(t["date"])
        if not avail:
            continue
        tgt_r = None
        if t["target"] is not None and t["risk_pts"] > 0:
            tgt_r = abs(t["target"] - t["entry"]) / t["risk_pts"]
        for _ in range(draws):
            mn = rnd.choice(avail)
            side_r = 1 if rnd.random() < 0.5 else -1
            i = _bar_index(s, mn)
            if i is None:
                continue
            entry = s.bars[i][1]
            for side, key in ((side_r, "rand"), (t["side"], "side")):
                stop = entry - side * t["risk_pts"]
                tg = None if tgt_r is None else entry + side * tgt_r * t["risk_pts"]
                nt = trade(s, i, entry, side, stop, tg, "null")
                if nt:
                    nt["null_kind"] = key
                    nul.append(nt)
    if not nul:
        return None

    def _compare(kind):
        nd = {}
        for t in nul:
            if t["null_kind"] == kind:
                nd.setdefault(t["date"], []).append(t["usd"])
        obs = {}
        for t in pool:
            obs.setdefault(t["date"], []).append(t["usd"])
        days = [d for d in obs if d in nd]
        if len(days) < 20:
            return None
        o = [statistics.mean(obs[d]) for d in days]
        n = [statistics.mean(nd[d]) for d in days]
        rnd2 = random.Random(seed + 3)
        diffs = []
        for _ in range(600):
            acc = 0.0
            for _ in range(len(days)):
                acc += n[rnd2.randrange(len(n))] - o[rnd2.randrange(len(o))]
            diffs.append(acc / len(days))
        diffs.sort()
        p = sum(1 for v in diffs if v >= 0.0) / len(diffs)
        return {"obs": statistics.mean(o), "null": statistics.mean(n),
                "alpha": statistics.mean(o) - statistics.mean(n), "p": p,
                "ci": (diffs[int(0.025 * len(diffs))], diffs[int(0.975 * len(diffs))]),
                "sessions": len(days), "null_n": len(nd and nul)}

    return {"rand": _compare("rand"), "side": _compare("side"),
            "n_null": len(nul)}


# --------------------------------------------------------- volume / pressure
def volume_study(ctx, trades):
    """Does volume or buying/selling pressure at the entry separate the winners?"""
    rows = []
    for t in trades:
        s = ctx.sessions[t["date"]]
        mn = t["entry_min"]
        if mn is None:
            continue
        # opening-range volume vs the same minutes on the prior 20 sessions
        end = mn
        vol = sum(b[5] for b in s.bars if RTH_OPEN <= b[0] <= end)
        prior = []
        for d in list(ctx.sessions.keys()):
            if d >= s.date:
                break
            ps = ctx.sessions[d]
            prior.append(sum(b[5] for b in ps.bars if RTH_OPEN <= b[0] <= end))
        rvol = vol / statistics.median(prior[-20:]) if len(prior) >= 5 else None
        delta = s.cum_delta.get(mn)
        rows.append({"t": t, "rvol": rvol, "delta": delta,
                     "clv": s.clv.get(mn)})
    return rows


def filter_report(ctx, trades, label=""):
    rows = volume_study(ctx, trades)
    out = []
    if not rows:
        return out
    med_rvol = statistics.median(r["rvol"] for r in rows if r["rvol"])
    for name, fn in [
        ("all", lambda r: True),
        ("rvol > 1.2x", lambda r: r["rvol"] and r["rvol"] > 1.2),
        ("rvol < 0.8x", lambda r: r["rvol"] and r["rvol"] < 0.8),
        ("pressure with trade", lambda r: r["delta"] and (r["delta"] > 0) == (r["t"]["side"] > 0)),
        ("pressure against", lambda r: r["delta"] and (r["delta"] > 0) != (r["t"]["side"] > 0)),
    ]:
        sub = [r["t"] for r in rows if fn(r)]
        if len(sub) < 20:
            out.append((name, len(sub), None))
            continue
        out.append((name, len(sub), summarize(sub)))
    return out


# ----------------------------------------------------------------- eval walk
def eval_walk(trades, max_per_day=1, label=""):
    """Walk the Lucid account: +$1,250 target, $1,000 end-of-day trailing floor, 50% rule."""
    by_day = OrderedDict()
    for t in trades:
        by_day.setdefault(t["date"], []).append(t)
    eq, peak, best, results = START_EQUITY, START_EQUITY, 0.0, []
    for day in sorted(by_day):
        ts = by_day[day][:max_per_day]
        pnl = sum(t["usd"] for t in ts)
        eq += pnl
        best = max(best, pnl)
        peak = max(peak, eq)
        results.append((day, eq, pnl))
        # a $1,000 end-of-day trailing floor: it starts $1,000 under the balance
        # and follows the peak up. Breach is measured on the closing balance.
        floor = peak - FLOOR
        if eq < floor - 1e-9:
            return {"outcome": "breach", "day": day, "eq": eq, "best": best,
                    "days": len(results)}
        profit = eq - START_EQUITY
        if profit >= TARGET and best <= CONSISTENCY * profit:
            return {"outcome": "pass", "day": day, "eq": eq, "best": best,
                    "days": len(results)}
    return {"outcome": "open", "day": results[-1][0] if results else None,
            "eq": eq, "best": best, "days": len(results)}


def eval_distribution(trades, max_per_day=1):
    """Same walk started at every session, so the answer is a distribution."""
    days = sorted({t["date"] for t in trades})
    if len(days) < 60:
        return None
    counts = {"pass": 0, "breach": 0, "open": 0}
    lens = []
    for i in range(0, len(days) - 40, 3):
        sub = [t for t in trades if t["date"] >= days[i]]
        r = eval_walk(sub, max_per_day)
        counts[r["outcome"]] += 1
        lens.append(r["days"])
    total = sum(counts.values())
    return {"n": total, "pass": 100.0 * counts["pass"] / total,
            "breach": 100.0 * counts["breach"] / total,
            "median_days": statistics.median(lens) if lens else None}


# --------------------------------------------------------------------- report
def table_row(name, s, h1, h2, null):
    both = "green" if (h1 and h2 and h1["net"] > 0 and h2["net"] > 0) else "no"
    nr = (null or {}).get("rand") or {}
    ns = (null or {}).get("side") or {}
    return (f"| {name} | {s['n']} | {s['win']:.1f}% | {s['per']:+.2f} | {s['net']:+.0f} | "
            f"{s['pf']:.2f} | {s['risk']:.0f} | "
            f"{(h1['per'] if h1 else float('nan')):+.1f} | "
            f"{(h2['per'] if h2 else float('nan')):+.1f} | {both} | "
            f"{nr.get('alpha', 0):+.2f} | {nr.get('p', float('nan')):.2f} | "
            f"{ns.get('alpha', 0):+.2f} | {ns.get('p', float('nan')):.2f} |")


HEADER = ("| strategy | n | win | $/trade | net $ | PF | risk $ | 1st half | 2nd half | "
          "both green | a(rand) | p | a(side) | p |\n"
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")


def run_all(ctx, fast=False, only=None):
    rows, cache = [], {}
    for name, fn in STRATEGIES.items():
        if only and name != only:
            continue
        trades = fn(ctx)
        cache[name] = trades
        s = summarize(trades)
        h1, h2 = halves(trades)
        null = None if fast or not trades else null_test(ctx, trades)
        rows.append((name, s, h1, h2, null, trades))
    return rows, cache


def overnight_report(ctx):
    """Session drift, measured directly from the bars - no rule, no signal.

    Four holds, each one contract, costs both sides:
      close-to-open  buy 15:55, sell next 09:30   (the overnight drift)
      open-to-close  buy 09:30, sell 15:55        (the intraday drift)
      first hour     buy 09:30, sell 10:30
      last hour      buy 15:00, sell 15:55
    The point is to know what the market pays for simply being long, so that a
    rule's alpha can be judged against it instead of against zero.
    """
    days = list(ctx.sessions)
    holds = OrderedDict([("close_to_open", []), ("open_to_close", []),
                         ("first_hour", []), ("last_hour", []), ("overnight_short", [])])
    fee_pts = friction_usd() / MULT
    for i, day in enumerate(days[:-1]):
        s, nxt = ctx.sessions[day], ctx.sessions[days[i + 1]]
        if not s.bars or not nxt.bars:
            continue
        c = s.bars[-1][4]
        n_open = nxt.bars[0][1]
        o = s.bars[0][1]
        first = [b for b in s.bars if b[0] <= 10 * 60 + 30]
        last = [b for b in s.bars if b[0] >= 15 * 60]
        if first:
            holds["first_hour"].append((first[-1][4] - o) * MULT - friction_usd())
        if last:
            holds["last_hour"].append((last[-1][4] - last[0][1]) * MULT - friction_usd())
        holds["open_to_close"].append((c - o) * MULT - friction_usd())
        holds["close_to_open"].append((n_open - c) * MULT - friction_usd())
        holds["overnight_short"].append((c - n_open) * MULT - friction_usd())
    print("hold            n      mean $   median $   total $    win%")
    for name, xs in holds.items():
        if not xs:
            continue
        print(f"{name:<14} {len(xs):>5}  {statistics.mean(xs):>+9.2f}  "
              f"{statistics.median(xs):>+8.2f}  {sum(xs):>+9.0f}  "
              f"{100 * sum(1 for x in xs if x > 0) / len(xs):>5.1f}")
    print(f"\ncosts per round trip: ${friction_usd():.2f} ({fee_pts:.2f} points)")
    # the same, split by year, for the one hold that matters
    xs = holds["close_to_open"]
    by_year = {}
    for (day, x) in zip(days, xs):
        by_year.setdefault(day[:4], []).append(x)
    print("\nclose_to_open by year:")
    for y in sorted(by_year):
        v = by_year[y]
        print(f"  {y} n={len(v):<4} mean ${statistics.mean(v):+.2f}  "
              f"win {100 * sum(1 for x in v if x > 0) / len(v):.1f}%")


def drift_series(ctx):
    """One synthetic trade per session: 15:55 close to next 09:30 open, no signal."""
    days = list(ctx.sessions)
    out = []
    for i, day in enumerate(days[:-1]):
        s, nxt = ctx.sessions[day], ctx.sessions[days[i + 1]]
        if not s.bars or not nxt.bars:
            continue
        entry, exit_px = s.bars[-1][4], nxt.bars[0][1]
        pts = exit_px - entry
        out.append({"date": nxt.date, "side": 1, "entry": entry, "exit": exit_px,
                    "points": pts, "risk_pts": entry * 0.004,
                    "usd": pts * MULT - friction_usd(), "why": "time",
                    "entry_min": s.bars[-1][0], "tag": "drift", "r": 0.0,
                    "target": None, "stop": None, "risk_usd": 0.0, "extra": {}})
    return out


def drift_filtered(ctx, vol_frac=1.0):
    """The overnight hold, skipped when the trailing daily range is unusually wide.

    The drift's bad years are the high-volatility ones (2022 lost $27.57 a session).
    One pre-registered filter: take the hold only when the prior session's range is
    below `vol_frac` times its trailing 60-session median. No other parameter.
    """
    base = drift_series(ctx)
    dates = [t["date"] for t in base]
    ranges = []
    for d in dates:
        s = ctx.sessions.get(d) or ctx.sessions.get(d)
        ranges.append(s.atr_d if s else 0.0)
    out = []
    for i, t in enumerate(base):
        trail = ranges[max(0, i - 60):i]
        if len(trail) < 20:
            continue
        med = statistics.median(trail)
        if med <= 0 or ranges[i] <= vol_frac * med:
            out.append(t)
    return out


def load_nights(start=None, end=None):
    """Bars from 16:00 ET to the next 09:29 ET, keyed by the session they open into.

    The overnight hold can only be made safe with a stop if the stop is resolvable,
    and the regular-hours bars in `load_sessions` cannot resolve it. This reads the
    same files again and keeps the whole 23-hour tape, so "stopped out overnight"
    stops being an assumption.
    """
    nights, cur = OrderedDict(), []
    files = sorted(glob.glob(str(DATA / PATTERN)))
    bars = []
    for path in files:
        with open(path, newline="") as fh:
            for row in csv.DictReader(fh):
                try:
                    loc = datetime.strptime(row["date"].strip(), "%Y-%m-%d %H:%M").replace(
                        tzinfo=timezone.utc).astimezone(ET)
                    bars.append((loc, float(row["open"]), float(row["high"]),
                                 float(row["low"]), float(row["close"])))
                except (KeyError, ValueError):
                    continue
    bars.sort(key=lambda b: b[0])
    for stamp, o, h, l, c in bars:
        minute = stamp.hour * 60 + stamp.minute
        if minute >= 16 * 60 or minute < RTH_OPEN:
            cur.append((stamp.strftime("%Y-%m-%d %H:%M"), o, h, l, c))
            continue
        if cur:
            nights[stamp.strftime("%Y-%m-%d")] = cur
            cur = []
    if cur:
        last = bars[-1][0].strftime("%Y-%m-%d")
        nights[last] = cur
    if start or end:
        nights = OrderedDict((d, v) for d, v in nights.items()
                             if (not start or d >= start) and (not end or d <= end))
    return nights


def drift_stop_report(ctx, ks=(0.75, 1.0, 1.5, 2.0)):
    """Overnight hold with a protective stop, resolved on the overnight tape."""
    nights = load_nights()
    days = list(ctx.sessions)
    fee = friction_usd()
    print(f"{'stop':>6} {'n':>5} {'mean $':>9} {'win%':>6} {'stopped':>8}  eval")
    for k in (None,) + tuple(ks):
        trades = []
        for i, day in enumerate(days[:-1]):
            nxt = days[i + 1]
            s = ctx.sessions[day]
            night = nights.get(nxt)
            if not night or not s.bars:
                continue
            entry = s.bars[-1][4]
            atr = s.atr_d or 0.0
            stop = None if not k else entry - k * atr
            exit_px = ctx.sessions[nxt].bars[0][1]
            why = "open"
            if stop is not None:
                for _, o, h, l, c in night:
                    if l <= stop:
                        exit_px, why = stop, "stop"
                        break
            pts = exit_px - entry
            trades.append({"date": nxt, "usd": pts * MULT - fee, "points": pts,
                           "risk_pts": atr, "risk_usd": 0.0, "r": 0.0, "why": why,
                           "side": 1, "entry_min": 0, "tag": "drift_stop",
                           "entry": entry, "exit": exit_px, "stop": stop,
                           "target": None, "extra": {}})
        if len(trades) < 200:
            continue
        s = summarize(trades)
        stopped = 100.0 * sum(1 for t in trades if t["why"] == "stop") / len(trades)
        label = "none" if not k else f"{k:g}xATR"
        print(f"{label:>6} {s['n']:>5} {s['per']:>+9.2f} {s['win']:>6.1f} {stopped:>7.1f}%  "
              f"{eval_distribution(trades)}")


def drift_eval(ctx, micros=(1, 2, 3)):
    base = drift_series(ctx)
    for frac in (1.0, 1.25, 1.5):
        f = drift_filtered(ctx, frac)
        s = summarize(f)
        print(f"vol filter <= {frac:g}x median: n={s['n']} ${s['per']:+.2f}/session "
              f"win {s['win']:.1f}%  eval {eval_distribution(f)}")
    print()
    for k in micros:
        scaled = []
        for t in base:
            u = dict(t)
            u["usd"] = t["usd"] - (1 - k) * 0.0 + (k - 1) * (t["points"] * MULT - friction_usd())
            scaled.append(u)
        s = summarize(scaled)
        d = eval_distribution(scaled)
        print(f"{k} micro(s): n={s['n']} ${s['per']:+.2f}/session  win {s['win']:.1f}%  "
              f"net ${s['net']:+.0f}  eval {d}")


def orb_surface(ctx):
    """Is the ORB edge a surface or a point? Entry cutoff x range filter x target.

    A single hand-picked configuration that happens to be green is a coin that
    landed heads. A strategy is only interesting if nearby settings agree, in both
    halves, on data the picking did not see.
    """
    rows = []
    atr_lookup = {d: s.atr_d for d, s in ctx.sessions.items()}
    for minutes in (5, 15, 30, 60):
        for target_r in (1.0, 2.0, 3.0):
            for cutoff in (11 * 60, 13 * 60, 15 * 60):
                for stop_mode in ("opp", "half"):
                    for filt in (None, "tight", "wide"):
                        trades = _orb_config(ctx, minutes, target_r, cutoff,
                                             stop_mode, filt, atr_lookup)
                        if len(trades) < 100:
                            continue
                        s = summarize(trades)
                        h1, h2 = halves(trades)
                        rows.append({"minutes": minutes, "target": target_r,
                                     "cutoff": cutoff, "stop": stop_mode,
                                     "filter": filt, "s": s,
                                     "h1": h1["per"] if h1 else None,
                                     "h2": h2["per"] if h2 else None})
    rows.sort(key=lambda r: -r["s"]["per"])
    print(f"{'min':>4} {'tgt':>4} {'cut':>5} {'stop':>5} {'filter':>7} "
          f"{'n':>5} {'$/tr':>8} {'win':>6} {'PF':>5} {'1st':>7} {'2nd':>7}")
    for r in rows[:25]:
        print(f"{r['minutes']:>4} {r['target']:>4.1f} {r['cutoff'] // 60:>5} {r['stop']:>5} "
              f"{str(r['filter']):>7} {r['s']['n']:>5} {r['s']['per']:>+8.2f} "
              f"{r['s']['win']:>5.1f}% {r['s']['pf']:>5.2f} {r['h1']:>+7.1f} {r['h2']:>+7.1f}")
    green = [r for r in rows if r["h1"] > 0 and r["h2"] > 0 and r["s"]["per"] > 0]
    print(f"\n{len(green)} of {len(rows)} configurations are green in both halves")
    if green:
        print("median $/trade among them:", round(statistics.median(r["s"]["per"] for r in green), 2))


def _orb_config(ctx, minutes, target_r, cutoff, stop_mode, filt, atr_lookup):
    out = []
    for day, s in ctx.sessions.items():
        end = RTH_OPEN + minutes
        bars = [b for b in s.bars if RTH_OPEN <= b[0] < end]
        if len(bars) < max(3, minutes // 5 - 1):
            continue
        hi = max(b[2] for b in bars)
        lo = min(b[3] for b in bars)
        rng = hi - lo
        atr = atr_lookup.get(day) or 0.0
        if rng <= 0:
            continue
        if filt and atr > 0:
            ratio = rng / atr
            if filt == "tight" and ratio > 0.35:
                continue
            if filt == "wide" and ratio < 0.35:
                continue
        stop_off = rng if stop_mode == "opp" else 0.5 * rng
        picks = []
        up = resolve_stop_entry(s, end, hi, 1, hi - stop_off, until_min=cutoff)
        dn = resolve_stop_entry(s, end, lo, -1, lo + stop_off, until_min=cutoff)
        if up and dn and up[1] == dn[1]:
            continue
        if up and (not dn or up[1] < dn[1]):
            picks.append((up, 1, hi - stop_off))
        elif dn:
            picks.append((dn, -1, lo + stop_off))
        for (px, j), side, stop in picks:
            if not valid_setup(px, side, stop):
                continue
            risk = abs(px - stop)
            t = trade(s, j, px, side, stop, px + side * target_r * risk, "orb_surface")
            if t:
                out.append(t)
    return out


def split_report(ctx, name):
    """Year by year, long versus short, and cost stress for one strategy."""
    fn = STRATEGIES[name]
    trades = fn(ctx)
    print(f"\n### {name}: {summarize(trades)}")
    years = {}
    for t in trades:
        years.setdefault(t["date"][:4], []).append(t)
    print("year   n    win%   $/trade   net$")
    for y in sorted(years):
        s = summarize(years[y])
        print(f"{y}  {s['n']:>4}  {s['win']:>5.1f}  {s['per']:>+8.2f}  {s['net']:>+8.0f}")
    longs = [t for t in trades if t["side"] > 0]
    shorts = [t for t in trades if t["side"] < 0]
    for label, sub in (("long", longs), ("short", shorts)):
        s = summarize(sub)
        print(f"{label:<5} n={s['n']:<5} win={s['win']:.1f}%  ${s['per']:+.2f}/trade  net ${s['net']:+.0f}")
    print("\nslip  $/trade   net$")
    global SLIP_TICKS
    keep = SLIP_TICKS
    try:
        for ticks in (0.0, 1.0, 2.0, 3.0):
            SLIP_TICKS = ticks
            s = summarize(fn(ctx))
            print(f"{ticks:>4.1f}  {s['per']:>+8.2f}  {s['net']:>+8.0f}")
    finally:
        SLIP_TICKS = keep
    print("eval distribution:", eval_distribution(trades))
    return trades


def report(rows, path=OUT):
    lines = ["# The tier list, measured on 1-minute NQ futures (2019-2025)", "",
             f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')} · "
             f"one MNQ · ${friction_usd():.2f} round-trip costs · stop-first fills · "
             "time exit 15:55 ET", "", HEADER]
    for name, s, h1, h2, null, _ in rows:
        lines.append(table_row(name, s, h1, h2, null))
    lines += ["", "alpha(rand) = dollars per trade above a random-side entry in the same "
                  "session with the same risk and target; alpha(side) keeps the real side "
                  "and randomises only the minute. p = share of re-draws where random does "
                  "at least as well (lower is better, 0.05 is the usual bar)."]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines) + "\n")
    return "\n".join(lines)


# ------------------------------------------------------------------ selftest
def selftest():
    """Fixture checks: resolution order, costs, session building."""
    def mk(bars):
        s = Session(date="2024-01-02", bars=bars)
        s.o5 = []
        return s

    # stop-first when one bar holds both
    s = mk([(575, 100, 101, 99, 100, 10), (576, 100, 120, 80, 100, 10)])
    px, mn, why = resolve(s, 1, 100, 1, 95, 110)
    assert why == "stop" and px == 95, (px, why)
    # a long that only reaches the target
    s = mk([(575, 100, 101, 99, 100, 10), (576, 100, 111, 99, 110, 10)])
    px, mn, why = resolve(s, 1, 100, 1, 95, 110)
    assert why == "target" and px == 110
    # a short that runs to its stop
    s = mk([(575, 100, 101, 99, 100, 10), (576, 100, 106, 99, 105, 10)])
    px, mn, why = resolve(s, 1, 100, -1, 105, 90)
    assert why == "stop" and px == 105
    # time exit at the last bar at or before 15:55
    s = mk([(575, 100, 101, 99, 100, 10), (956, 100, 101, 99, 100.5, 10),
            (957, 100, 200, 90, 190, 10)])
    px, mn, why = resolve(s, 1, 100, 1, 50, None)
    assert why == "time" and px == 100.5, (px, mn, why)
    # stop-order entry fills at the level, not at the close
    s = mk([(575, 100, 101, 99, 100, 10), (576, 100, 105, 99, 104, 10)])
    res = resolve_stop_entry(s, 575, 103, 1, 99, 110)
    assert res and res[0] == 103, res
    # ... but it fills at the worse open when the bar opens through it
    s = mk([(575, 100, 101, 99, 100, 10), (576, 106, 107, 105, 106, 10)])
    res = resolve_stop_entry(s, 575, 103, 1, 99)
    assert res and res[0] == 106, res
    # a limit fills at the level or better, never worse
    s = mk([(575, 100, 101, 99, 100, 10), (576, 98, 99, 97, 98, 10)])
    res = resolve_limit_entry(s, 576, 99, 1)
    assert res and res[0] == 98, res
    s = mk([(575, 100, 101, 99, 100, 10), (576, 100, 101, 98, 99, 10)])
    res = resolve_limit_entry(s, 576, 99, 1)
    assert res and res[0] == 99, res
    # a stop placed on the winning side is refused outright
    try:
        trade(mk([(575, 100, 101, 99, 100, 10)]), 0, 100, -1, 99, 90, "bad")
    except AssertionError:
        pass
    else:
        raise AssertionError("a stop on the winning side was accepted")
    # costs: 1.74 NQ points round trip
    assert abs(friction_usd() - 3.48) < 1e-9, friction_usd()
    # EMA and RSI sanity
    e = ema_series([1, 2, 3, 4], 3)
    assert e[0] == 1 and e[-1] > e[-2]
    r = rsi_series([float(i) for i in range(1, 40)], 14)
    assert r[-1] > 90, r[-1]
    print("selftest ok: resolution order, stop entries, time exit, costs, indicators")


# ----------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--one")
    ap.add_argument("--fast", action="store_true")
    ap.add_argument("--filters", action="store_true")
    ap.add_argument("--eval", dest="eval_tag")
    ap.add_argument("--from", dest="start")
    ap.add_argument("--to", dest="end")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--slip", type=float, default=None,
                    help="slippage per side in ticks (default 1.0)")
    ap.add_argument("--split", help="year/long-short/cost-stress report for one strategy")
    ap.add_argument("--controls", action="store_true",
                    help="drift controls: fixed-side entry every session")
    ap.add_argument("--overnight", action="store_true",
                    help="session drift: close-to-open, open-to-close, first/last hour")
    ap.add_argument("--surface", action="store_true",
                    help="ORB parameter surface: cutoff, range filter, stop, target")
    ap.add_argument("--drift-eval", action="store_true",
                    help="eval walk on the overnight drift at 1-3 micros")
    ap.add_argument("--drift-stop", action="store_true",
                    help="overnight hold with a protective stop on the night tape")
    ap.add_argument("--data", help="directory of 1-minute CSVs (default data/nq1m)")
    ap.add_argument("--pattern", default="NQ_1min_*.csv",
                    help="filename glob inside --data (default NQ_1min_*.csv)")
    args = ap.parse_args(argv)
    if args.data or args.pattern != "NQ_1min_*.csv":
        global DATA, PATTERN
        if args.data:
            DATA = Path(args.data)
        PATTERN = args.pattern
    if args.slip is not None:
        global SLIP_TICKS
        SLIP_TICKS = args.slip

    if args.selftest:
        selftest()
        return

    sessions, flat = load_sessions(start=args.start, end=args.end)
    ctx = Ctx(sessions, flat)
    span = f"{list(sessions)[0]} to {list(sessions)[-1]}, {len(sessions)} sessions"
    print(f"loaded {span}\n")

    if args.overnight:
        overnight_report(ctx)
        return

    if args.surface:
        orb_surface(ctx)
        return

    if args.drift_eval:
        drift_eval(ctx)
        return

    if args.drift_stop:
        drift_stop_report(ctx)
        return

    if args.split:
        split_report(ctx, args.split)
        return

    if args.controls:
        for name, fn in CONTROLS.items():
            trades = fn(ctx)
            s = summarize(trades)
            h1, h2 = halves(trades)
            print(f"{name}: n={s['n']} win={s['win']:.1f}% ${s['per']:+.2f}/trade "
                  f"net ${s['net']:+.0f} halves {h1['per']:+.1f}/{h2['per']:+.1f}")
            print("   eval:", eval_distribution(trades))
        # the same control split by year, so the drift is visible
        trades = CONTROLS["ctl_long"](ctx)
        by_year = {}
        for t in trades:
            by_year.setdefault(t["date"][:4], []).append(t)
        print("\nfixed long, by year:")
        for y in sorted(by_year):
            s = summarize(by_year[y])
            print(f"  {y} n={s['n']:<4} win={s['win']:.1f}% ${s['per']:+.2f}/trade")
        return

    if args.eval_tag:
        fn = STRATEGIES[args.eval_tag]
        trades = fn(ctx)
        d = eval_distribution(trades)
        print(args.eval_tag, summarize(trades))
        print("eval walk:", d)
        return

    if args.filters:
        for tag in ("fc_dir_2r", "fc_dir_10r", "orb15_2r", "orb30_2r"):
            trades = STRATEGIES[tag](ctx)
            print(f"\n=== {tag}: {summarize(trades)['n']} trades, "
                  f"{summarize(trades)['per']:+.2f}/trade")
            for name, n, s in filter_report(ctx, trades):
                if s:
                    print(f"  {name:<22} n={n:<5} ${s['per']:+.2f}/trade  win {s['win']:.1f}%")
                else:
                    print(f"  {name:<22} n={n:<5} (too few)")
        return

    rows, cache = run_all(ctx, fast=args.fast, only=args.one)
    text = report(rows)
    print(text)
    if args.detail:
        for name, s, h1, h2, null, trades in rows:
            print(f"\n{name}: {s}")
            if null:
                print("  null:", {k: (round(v, 2) if isinstance(v, float) else v)
                                  for k, v in null.items()})
            print("  eval:", eval_distribution(trades))


if __name__ == "__main__":
    main()
