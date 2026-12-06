# ES intraday data: what to get, and what will be done with it

The desk's largest evidence gap. Every ES result is daily bars from Yahoo's continuous
`ES=F` proxy, which cannot answer three questions:

1. **Does the overnight drift exist on ES?** It is measured on 1-minute NQ (+$5.55 a night)
   and cannot be confirmed on ES from daily bars, because Yahoo's futures daily "open" is
   the 18:00 ET session start, not the 09:30 open the rule uses. A daily-bar cross-check
   reads -$5.21 a day and is a different window, not a refutation.
2. **Does the prior-low limit fill on a touch or only on a trade-through?** `fill_audit.py`
   bounds the answer from daily highs and lows; only intraday bars show how long price sat
   at the level, and how far it ran through.
3. **Does the 2R target trade before the 0.5 ATR stop inside the session?** The daily
   engine has to resolve a limit entry conservatively on the close. Intraday bars allow the
   real sequence.

## What to buy

| source | what it is | cost | notes |
|---|---|---|---|
| your own broker (Tradovate, Rithmic, IBKR, NinjaTrader) | 1-minute ES continuous or per-contract history | free with the account | Best first stop. Export all available history; volume and timestamp fields vary by platform. |
| CME DataMine | official ES futures 1-minute bars | paid per dataset | The reference source. Ask for the front-month continuous series and its roll dates. |
| Databento | `GLBX.MDP3`, `ohlcv-1m` for `ES.FUT` | usage-priced | Fast to pull, decade-scale, clean schema. Verify current pricing before ordering. |
| FirstRate Data | ES intraday history, one-off purchase | paid; free sample ~2 weeks | The free sample is too short for the lab's minimum (500 sessions); the paid set is not. |
| Kaggle / Hugging Face mirrors | community ES 1-minute sets | free | Quality unknown. Must pass `data_acq.py`; check whether timestamps are UTC and whether the series is continuous. |

Requirements for any of them:

- 1-minute bars, at least **3 calendar years** (500+ RTH sessions), with volume;
- timestamps in UTC, or a stated timezone — the loader assumes UTC and converts to New York;
- a documented roll method if the series is continuous (back-adjusted or front-month);
- the exact symbol and date range in the filename or a sidecar README.

## Where it goes

```
trading/data/es1m/ES_1min_2018.csv     # one file per year, or one file for all years
```

Both layouts work: the loader globs `ES_1min_*.csv`. Keep the files out of git — they are
already covered by the `trading/data/` ignore rule.

## The gate: accept the file before analysing it

```bash
cd trading
python3 data_acq.py data/es1m/raw_export.csv                    # audit only
python3 data_acq.py data/es1m/raw_export.csv --convert data/es1m/ES_1min_all.csv
```

`data_acq.py` checks the header, parses ISO or epoch timestamps, rejects duplicate and
out-of-order minutes, rejects impossible OHLC rows, and requires 3+ years, 500+ sessions
and a median of 300+ rows a session. A file that fails is not analysed; a file that passes
is converted to the schema `nq_lab.py` reads (`date` in UTC, `open,high,low,close,volume`)
and the audit is written to `desk/es-intraday-audit.md`.

## What gets re-run, in order, on an accepted file

```bash
cd trading
# 1. the drift, the one surviving effect from the NQ work
python3 nq_lab.py --data data/es1m --pattern 'ES_1min_*.csv' --overnight
python3 nq_lab.py --data data/es1m --pattern 'ES_1min_*.csv' --drift-eval
python3 drift.py --selftest                     # unaffected; drift.py reads its own input

# 2. the tier list, to see whether anything that failed on NQ works on ES
python3 nq_lab.py --data data/es1m --pattern 'ES_1min_*.csv' --all
python3 nq_lab.py --data data/es1m --pattern 'ES_1min_*.csv' --surface

# 3. the fill question the daily bars cannot answer
python3 fill_audit.py --sym ES=F                # daily bound, already on disk
#    then, once the intraday loader is extended to a touch/trade-through resolver,
#    rerun the same table on 1-minute bars
```

The lab now takes `--data` and `--pattern`; nothing else about it changed, and the NQ
defaults are the same as before.

## What would count as a result

- **Drift:** the same +$5/night sign on ES, with the same order of magnitude, is a
  confirmation. A negative or flat result retires the overnight idea for this desk without
  touching the book.
- **Fills:** if the touch-only entries in `desk/fill-audit.md` are the ones that make the
  live leg look better, the pass rate should be quoted at the trade-through reading.
- **Nothing is adopted from a single file.** Any change still goes through the shadow book
  (`shadow.py`) and one live change at a time.

## The trap to avoid

A long ES overnight hold is a correlated second leg on the same index the live leg already
trades long during the day. Two long ES exposures retired the earlier two-dip-buyer book
(RESEARCH-LOG (xxiii)). If the drift confirms on ES, it is a shadow leg first and a second
live leg only if the pair's combined breach rate is no worse than the single leg's.
