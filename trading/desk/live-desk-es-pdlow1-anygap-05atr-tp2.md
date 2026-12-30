# The causal paper desk

Book `es-pdlow1-anygap-05atr-tp2` — 1 micro, ES=F, limit_low-1, gap:any, long only, 0.5 ATR stop, tp2 target.

> **Paper only.** The evidence behind this book is unvalidated: `RESEARCH-LOG.md` (o) showed the old fill model could count a target that traded before the dip. This runner uses the causal resolution instead, so the first 100 settled trades here are the test, not a formality.

## Next session

**BUY LIMIT 1 MES @ 0.00** — for the session of 2026-12-31 (levels from the completed bar 2026-12-30).

| field | value |
|---|---|
| entry (buy limit) | **0.00** |
| condition | no gap condition |
| distance from last close | 7387.50 → -100.00% |
| stop | **-50.00** (0.5 × ATR, narrowed to the $250 fixed ceiling, ATR 657.04) |
| target | **100.00** (2.0R) |
| risk if stopped | **$250** = 25% of the $1000 buffer |
| risk cap | $300 — inside the cap |
| buffer left after one stop | $750 |

If the market gaps below the level, the limit fills at the open (better price); one tick of entry and exit slippage and $1.24 per side are charged on settlement.

## Account

- balance **$25,362.16** (+362.16 of the $1,250 target, 29%)
- end-of-day floor $24,362.16 — room $1,000
- this leg's best day $478 = 132% of its profit (limit 50%; the rule is measured on the whole account)
- eligible at 50% only once profit reaches **$956** (best day $478 ÷ 0.50) — $594 more, unless a smaller best day is booked
- status: **running**, 32 settled trades
- risk cap $300/trade, and a fixed $250 stop ceiling that narrows the stop instead of skipping the trade: 6 signals skipped, not resized
- session lock $400: 0 orders stood down once the day had banked

## Pace against your rubric

| session | target | actual | cumulative |
|---|---:|---:|---:|
| 2026-09-16 | $500 | $-106.23 | $-106.23 |
| 2026-09-23 | $500 | $-194.98 | $-301.21 |
| 2026-09-24 | $250 | $+36.27 | $-264.94 |
| 2026-09-28 | — | $-13.73 | $-278.67 |
| 2026-09-29 | — | $+25.02 | $-253.65 |
| 2026-09-30 | — | $+11.27 | $-242.38 |
| 2026-10-01 | — | $+87.52 | $-154.86 |
| 2026-10-07 | — | $+113.77 | $-41.09 |
| 2026-10-08 | — | $-2.48 | $-43.57 |
| 2026-10-13 | — | $+42.52 | $-1.05 |
| 2026-10-14 | — | $-177.17 | $-178.22 |
| 2026-10-15 | — | $+245.02 | $+66.80 |
| 2026-10-16 | — | $-69.98 | $-3.18 |
| 2026-10-22 | — | $-204.13 | $-207.31 |
| 2026-10-23 | — | $-89.98 | $-297.29 |
| 2026-10-29 | — | $+15.02 | $-282.27 |
| 2026-10-30 | — | $-212.93 | $-495.20 |
| 2026-11-03 | — | $+125.02 | $-370.18 |
| 2026-11-04 | — | $+477.97 | $+107.79 |
| 2026-11-05 | — | $-277.12 | $-169.33 |
| 2026-11-25 | — | $+250.02 | $+80.69 |
| 2026-12-03 | — | $+170.02 | $+250.71 |
| 2026-12-04 | — | $-143.73 | $+106.98 |
| 2026-12-07 | — | $-239.98 | $-133.00 |
| 2026-12-09 | — | $+255.02 | $+122.02 |
| 2026-12-10 | — | $-254.98 | $-132.96 |
| 2026-12-11 | — | $+171.27 | $+38.31 |
| 2026-12-14 | — | $+1.27 | $+39.58 |
| 2026-12-15 | — | $-254.98 | $-215.40 |
| 2026-12-16 | — | $+372.52 | $+157.12 |
| 2026-12-22 | — | $+140.02 | $+297.14 |
| 2026-12-29 | — | $+65.02 | $+362.16 |

- best session $+477.97, average $+11.32/session
- your rubric: **rework it** (>= $500 keep, >= $200 a day keep and tweak, below that rework)
- stand-down at -$350/session: not hit

## Ledger

| date | entry | stop | target | risk | result | $ |
|---|---:|---:|---:|---:|---|---:|
| 2026-09-16 | 7576.75 | 7542.71 | 7644.84 | $170 | loss | $-106.23 |
| 2026-09-23 | 7810.50 | 7769.77 | 7891.96 | $204 | loss | $-194.98 |
| 2026-09-24 | 7758.75 | 7717.60 | 7841.05 | $206 | win | $+36.27 |
| 2026-09-28 | 7748.50 | 7707.91 | 7829.69 | $203 | loss | $-13.73 |
| 2026-09-29 | 7726.00 | 7684.64 | 7808.72 | $207 | win | $+25.02 |
| 2026-09-30 | 7712.25 | 7671.03 | 7794.69 | $206 | win | $+11.27 |
| 2026-10-01 | 7705.50 | 7664.43 | 7787.64 | $205 | win | $+87.52 |
| 2026-10-07 | 7829.00 | 7787.71 | 7911.58 | $206 | win | $+113.77 |
| 2026-10-08 | 7815.75 | 7775.68 | 7895.89 | $200 | loss | $-2.48 |
| 2026-10-13 | 7846.25 | 7809.85 | 7919.05 | $182 | win | $+42.52 |
| 2026-10-14 | 7834.50 | 7800.06 | 7903.38 | $172 | loss | $-177.17 |
| 2026-10-15 | 7741.00 | 7704.33 | 7814.34 | $183 | win | $+245.02 |
| 2026-10-16 | 7717.25 | 7679.93 | 7791.89 | $187 | loss | $-69.98 |
| 2026-10-22 | 7751.00 | 7711.17 | 7830.66 | $199 | loss | $-204.13 |
| 2026-10-23 | 7676.75 | 7635.62 | 7759.02 | $206 | loss | $-89.98 |
| 2026-10-29 | 7750.25 | 7709.36 | 7832.04 | $204 | win | $+15.02 |
| 2026-10-30 | 7709.25 | 7667.66 | 7792.43 | $208 | loss | $-212.93 |
| 2026-11-03 | 7570.75 | 7520.28 | 7671.70 | $252 | win | $+125.02 |
| 2026-11-04 | 7546.00 | 7497.71 | 7642.59 | $241 | win | $+477.97 |
| 2026-11-05 | 7490.00 | 7435.57 | 7598.86 | $272 | loss | $-277.12 |
| 2026-11-25 | 7144.75 | 7094.75 | 7244.75 | $250 | win | $+250.02 |
| 2026-12-03 | 7380.50 | 7330.50 | 7480.50 | $250 | win | $+170.02 |
| 2026-12-04 | 7315.50 | 7265.50 | 7415.50 | $250 | loss | $-143.73 |
| 2026-12-07 | 7278.25 | 7228.25 | 7378.25 | $250 | loss | $-239.98 |
| 2026-12-09 | 7212.25 | 7162.25 | 7312.25 | $250 | win | $+255.02 |
| 2026-12-10 | 7136.50 | 7086.50 | 7236.50 | $250 | loss | $-254.98 |
| 2026-12-11 | 7033.50 | 6983.50 | 7133.50 | $250 | win | $+171.27 |
| 2026-12-14 | 6990.50 | 6940.50 | 7090.50 | $250 | win | $+1.27 |
| 2026-12-15 | 6977.00 | 6927.00 | 7077.00 | $250 | loss | $-254.98 |
| 2026-12-16 | 6896.75 | 6846.75 | 6996.75 | $250 | win | $+372.52 |
| 2026-12-22 | 7354.50 | 7304.50 | 7454.50 | $250 | win | $+140.02 |
| 2026-12-29 | 7441.00 | 7391.00 | 7541.00 | $250 | win | $+65.02 |

32 trades, 56% win, $+11.32/trade. Break-even on this book is 33.3% — below that, more trades lose money.
