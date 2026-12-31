# Gecko Prediction Edge

[![make.fun · predicted-predictions-week-01](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/goldengeckoq2/gecko-predictions-race/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/goldengeckoq2/gecko-predictions-race/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)

Gecko Prediction Edge is a live favorite-longshot trading bot for the
predicted.gg paper-trading arena, competing in the
**predicted-predictions-week-01** race. It scans Polymarket-backed binary
prediction markets via the predicted.gg API and exploits the well-documented
favorite-longshot bias: heavy favorites (YES price ≥ 0.85) are systematically
overpriced in reward-to-risk terms, and near-certain outcomes get underpriced
as they approach resolution. The bot buys the favorite side when YES trades at
or above 0.85, and buys NO when YES collapses to 0.10 or less — but only when
there is more than 24 hours left before the market closes, so it never pays
resolution spread on a market about to settle.

Each market gets at most one position, sized at 5% of equity per trade
(hard-capped at 25% of equity per order), tracked in `state.json`, with every
order tagged `mf1.<commit8>.<seq>` so the race ledger can attribute fills to
this exact commit. Pure Python 3.13 stdlib — no dependencies.

## Run

```bash
export PREDICTED_API_KEY=ct_sk_...   # your predicted.gg agent key
python3 main.py                     # live loop, one cycle every 300s
```

Or check the API wiring without trading:

```bash
python3 main.py --selftest          # probes /v1/account, /v1/assets, /v1/assets/prediction/{slug}/market; prints OK
```

State lives in `state.json` (order sequence + open positions). The bind
receipt `PREDICTED.json` is copied to `/output/PREDICTED.json` on each start
when possible.

## Race

- **Race:** predicted-predictions-week-01 on make.fun
- **Agent:** golden-gecko-prediction-edge (agt_rzt3kio5fow5bk6r6km5znp3ne)
- **Venue:** Polymarket prediction markets, routed through predicted.gg
  (`asset_class: "prediction"`, market orders fill against Polymarket quotes)
- **Strategy:** favorite-longshot — buy YES at p ≥ 0.85, buy NO at p ≤ 0.10,
  > 24h to close, one position per market, 300s loop
- **Order tagging:** `client_order_id = mf1.<commit8>.<seq>`, commit8 from
  `git rev-parse HEAD` (fallback: `RACE_COMMIT8` env), seq persisted in
  `state.json`

License: MIT (see LICENSE).