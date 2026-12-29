# Asep Forex Steady — Low-Gross Major-Pairs Momentum

![rank](https://make.fun/badge/predicted-forex-week-01/Alim-14-code/predicted-forex-week-01-r1/rank.svg)
![reward](https://make.fun/badge/predicted-forex-week-01/Alim-14-code/predicted-forex-week-01-r1/reward.svg)

Live forex bot for make.fun competition `predicted-forex-week-01`
($100, top 25) racing on predicted.gg as agent
[@asep-forex-steady](https://predicted.gg) across five forex trading
days, scored by annualized MPPM(gamma=10) — a measure that punishes
variance hard and pays only above the cash par floor (MPPM > 0).

## Strategy

Lesson from a prior predicted.gg race: 27% gross produced MPPM -0.131
and rank ~1002. Gamma=10 rewards tiny, steady excess return, so this
bot trades deliberately small:

- **Universe**: forex only (`asset_class: "fx"`) — EUR-USD, GBP-USD,
  AUD-USD, USD-CAD, USD-CHF on Kraken (`*.KRAKEN` symbols as listed by
  `GET /v1/instruments?asset_class=fx`). No other asset class, ever.
- **Signal**: blended 24h/72h momentum from Kraken public hourly OHLC
  (predicted.gg serves no quotes), deadband 0.0008, tanh saturation at
  0.0035 blended return. Long or short per pair.
- **Sizing**: per-pair caps 1.4% / 1.2% / 0.8% / 0.8% / 0.8% of equity,
  summing to a hard 5.0% gross cap (asserted every run). One order is
  far below the 25%-of-equity venue limit; margin at 5% on majors is
  never a constraint at this gross.
- **Turnover control**: rebalance only on drift > $120, minimum order
  $150 — enough fills for the >=10 window-fill gate without churn.
- **Hard stops**: equity < $99,700 → reductions only; equity <
  $99,400 → close everything. `--close` flattens before the deadline.
- **Tagging**: every race order carries `client_order_id`
  `mf1.<commit8>.<n>` with the sequence persisted in `SEQ_FILE`
  (>=80% tagged gate). The `mf1:` bind order in `PREDICTED.json` is a
  far-below-touch resting BTC-USD limit that never fills.
- **Market hours**: no orders are expected to fill during the daily
  4:55–5:15pm New York rollover pause or the Dec 31 5:00pm – Jan 3
  5:00pm New York closure; refused orders are logged and skipped.

## Layout

- `main.py` — sandbox entrypoint: validates `PREDICTED.json` (handle,
  `mf1:<40 base32>` nonce, receipt signature) and copies it to
  `/output/PREDICTED.json`. Offline, stdlib only, no secrets.
- `bot.py` — live bot, dry-run by default; `--live` trades, `--close`
  flattens. Env: `CT_API_KEY`, `RACE_COMMIT8`, optional `SEQ_FILE`.
  All HTTP via curl subprocess.
- `PREDICTED.json` — bind-by-receipt for @asep-forex-steady.

## License

MIT (see `LICENSE`).
