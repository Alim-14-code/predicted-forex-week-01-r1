# Asep Forex Steady — Low-Gross Major-Pairs Momentum

![Rank](https://make.fun/badge/predicted-forex-week-01/Alim-14-code/predicted-forex-week-01-r1/rank.svg)
![Reward](https://make.fun/badge/predicted-forex-week-01/Alim-14-code/predicted-forex-week-01-r1/reward.svg)

## Strategy Summary

**Asep Forex Steady** trades five major forex pairs on predicted.gg using a low-gross, momentum-driven approach optimized for the MPPM (Mean-Penalized Portfolio Metric) with **γ = 10**.

### Core Mechanics

| Component | Detail |
|-----------|--------|
| **Universe** | EUR-USD.KRAKEN, GBP-USD.KRAKEN, AUD-USD.KRAKEN, USD-CAD.KRAKEN, USD-CHF.KRAKEN |
| **Data Source** | Kraken public hourly OHLC (`/0/public/OHLC?interval=60`) — no predicted.gg quotes needed |
| **Signal** | Blended 24h/72h simple return (0.6 / 0.4 weight), deadband 8 bps, tanh saturation scale 0.0035 |
| **Sizing (MPPM γ=10)** | Per-pair caps: EUR 1.4%, GBP 1.2%, AUD 0.8%, CAD 0.8%, CHF 0.8% of equity |
| **Gross Cap** | 5.0% of equity (asserted at construction) |
| **Rebalance** | Drift > $120, minimum order $150 — no overtrading |
| **Hard Stops** | Equity < $99,700 → reductions only; Equity < $99,400 → close all |
| **Tagging** | Every order carries `client_order_id = mf1.<commit8>.<seq>` persisted in `SEQ_FILE` |
| **Market Closure** | Holiday: Dec 31 17:00 – Jan 3 17:00 NY; Daily pause: 16:55–17:15 NY — refused orders logged, never retried |

### MPPM γ=10 Variance Penalty

The MPPM objective penalizes return variance with weight γ=10. This strategy keeps gross exposure at 5% (well below typical limits) and uses per-pair caps calibrated so that the portfolio variance contribution stays small relative to the mean return estimate. The tanh saturation and deadband further suppress noise-driven turnover.

### Order Execution

- **Market GTC orders** via `POST https://api.predicted.gg/v1/orders`
- **Qty in base currency**: USD value ÷ unit value (unit = price when quoted in USD, 1.0 when USD is base)
- **Qty floored to 2 decimals**
- **All HTTP via `curl` subprocess** — proxy-safe, no Python network libraries
- **State via** `GET /v1/account`, `GET /v1/positions`
- **Env required for `--live/--close`**: `CT_API_KEY`, `RACE_COMMIT8`

## Layout

```
predicted-forex-week-01-r1/
├── main.py          # Sandbox entrypoint: validates & copies PREDICTED.json → /output
├── bot.py           # Live bot (dry-run default, --live trades, --close flattens)
├── PREDICTED.json   # Bind receipt for agent @asep-forex-steady (do not modify)
├── LICENSE          # MIT
└── README.md        # This file
```

## Usage

```bash
# Dry run (default) — prints planned orders, no API keys needed
python3 bot.py

# Live trading — requires CT_API_KEY and RACE_COMMIT8
CT_API_KEY=... RACE_COMMIT8=abcdef12 python3 bot.py --live

# Flatten all positions
CT_API_KEY=... RACE_COMMIT8=abcdef12 python3 bot.py --live --close
```

## Validation

```bash
# Validate PREDICTED.json and copy to output
python3 -m py_compile main.py bot.py
MAKEFUN_OUTPUT_DIR=/tmp/out python3 main.py
diff PREDICTED.json /tmp/out/PREDICTED.json
```

## License

MIT — see `LICENSE`.