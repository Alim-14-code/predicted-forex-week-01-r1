"""Asep Forex Steady — low-gross major-pairs forex bot for predicted-forex-week-01.

Live bot, dry-run by default. --live trades, --close flattens.
Forex only (asset_class "fx") on Kraken-listed major pairs. Prices and
momentum from Kraken public hourly OHLC (predicted.gg serves no quotes).

Strategy, sized for MPPM(gamma=10) which punishes variance hard:
blended 24h/72h momentum with a deadband, tanh-saturated, long or short,
tiny gross. Per-pair caps sum to a 5.0% gross cap (asserted). Hard stops:
no new risk below $99,700 equity, close everything below $99,400.
Every race order is tagged mf1.<commit8>.<n> with a persisted sequence.

Env (never commit keys): CT_API_KEY, RACE_COMMIT8 (required for
--live/--close), SEQ_FILE (sequence persistence path).
All HTTP via curl subprocess (proxy-safe).
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys

API = os.environ.get("PREDICTED_API_URL", "").strip() or "https://api.predicted.gg"
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")

# symbol -> (kraken pair, per-pair cap as equity fraction)
PAIRS = {
    "EUR-USD.KRAKEN": ("EURUSD", 0.014),
    "GBP-USD.KRAKEN": ("GBPUSD", 0.012),
    "AUD-USD.KRAKEN": ("AUDUSD", 0.008),
    "USD-CAD.KRAKEN": ("USDCAD", 0.008),
    "USD-CHF.KRAKEN": ("USDCHF", 0.008),
}
GROSS_CAP = 0.05
assert sum(cap for _, cap in PAIRS.values()) <= GROSS_CAP + 1e-12
DEADBAND = 0.0008        # blended return below this -> flat target
TANH_SCALE = 0.0035      # blended return that saturates the target
DRIFT_USD = 120.0        # rebalance only when drift exceeds this
MIN_ORDER_USD = 150.0
NO_NEW_RISK_EQUITY = 99700.0
CLOSE_ALL_EQUITY = 99400.0
START_EQUITY = 100000.0


def http_json(method, path, body=None, api_key=None, absolute=False):
    url = path if absolute else API + path
    cmd = ["curl", "-s", "-m", "30", "-X", method, url,
           "-H", "Content-Type: application/json",
           "-H", "User-Agent: asep-forex-steady/1.0",
           "-w", "\n%{http_code}"]
    if api_key:
        cmd += ["-H", f"Authorization: Bearer {api_key}"]
    if body is not None:
        cmd += ["-d", json.dumps(body)]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=40).stdout
    text, _, code = out.rpartition("\n")
    try:
        data = json.loads(text) if text.strip() else {}
    except Exception:
        data = {"raw": text[:400]}
    return int(code or 0), data


def kraken_closes(pair):
    """Hourly closes, oldest first, from Kraken public OHLC."""
    code, doc = http_json(
        "GET", f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=60",
        absolute=True)
    if code != 200 or not doc.get("result"):
        raise RuntimeError(f"Kraken OHLC {pair}: http {code} {doc.get('error')}")
    series = next(v for k, v in doc["result"].items() if k != "last")
    return [float(row[4]) for row in series]


def signal(closes):
    """Blended 24h/72h momentum in [-1, 1]; 0 inside the deadband."""
    if len(closes) < 73 or closes[-1] <= 0:
        return 0.0, 0.0
    ret24 = closes[-1] / closes[-25] - 1.0
    ret72 = closes[-1] / closes[-73] - 1.0
    blended = 0.6 * ret24 + 0.4 * ret72
    if abs(blended) < DEADBAND:
        return 0.0, blended
    return math.tanh(blended / TANH_SCALE), blended


def unit_value_usd(symbol, price):
    base, _, quote = symbol.split(".")[0].partition("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise RuntimeError(f"{symbol} has no USD side")


def next_seq(seq_file):
    n = 0
    try:
        with open(seq_file) as f:
            n = int(f.read().strip() or 0)
    except Exception:
        n = 0
    n += 1
    with open(seq_file, "w") as f:
        f.write(str(n))
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="place real paper orders")
    ap.add_argument("--close", action="store_true", help="flatten all positions")
    args = ap.parse_args()
    live = args.live or args.close

    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    seq_file = os.environ.get("SEQ_FILE", "").strip() or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), ".seq")
    if live:
        if not api_key:
            raise SystemExit("CT_API_KEY required for --live/--close")
        if not COMMIT8_RE.match(commit8):
            raise SystemExit("RACE_COMMIT8 must be 8 hex chars of submitted commit")

    equity = START_EQUITY
    positions = {}
    if api_key:
        code, acct = http_json("GET", "/v1/account", api_key=api_key)
        if code == 200:
            equity = float(acct.get("equity") or START_EQUITY)
        code, pos = http_json("GET", "/v1/positions", api_key=api_key)
        if code == 200:
            for item in pos.get("items", []):
                positions[str(item["symbol"])] = float(item.get("qty") or 0.0)
    print(f"equity ${equity:,.2f} positions={positions} mode="
          f"{'close' if args.close else 'live' if args.live else 'dry-run'}")

    planned_gross = 0.0
    for symbol, (pair, cap) in PAIRS.items():
        try:
            closes = kraken_closes(pair)
        except Exception as exc:
            print(f"{symbol}: price fetch failed ({exc}), skipped")
            continue
        price = closes[-1]
        sig, blended = signal(closes)
        target = equity * cap * sig
        if args.close or equity < CLOSE_ALL_EQUITY:
            target = 0.0
        unit = unit_value_usd(symbol, price)
        current = positions.get(symbol, 0.0) * unit
        if equity < NO_NEW_RISK_EQUITY and abs(target) > abs(current):
            target = current  # reductions only
        planned_gross += abs(target)
        delta = target - current
        print(f"{symbol}: px={price:.5f} blended={blended:+.5f} sig={sig:+.3f} "
              f"target=${target:,.0f} current=${current:,.0f} delta=${delta:,.0f}")
        if abs(delta) < max(DRIFT_USD, MIN_ORDER_USD) and not (
                (args.close or equity < CLOSE_ALL_EQUITY) and abs(current) >= MIN_ORDER_USD):
            continue
        if abs(delta) < MIN_ORDER_USD:
            continue
        qty = math.floor(abs(delta) / unit * 100) / 100.0
        if qty <= 0:
            continue
        side = "buy" if delta > 0 else "sell"
        if not live:
            print(f"  dry-run would {side} qty={qty:.2f} {symbol} (~${abs(delta):,.0f})")
            continue
        n = next_seq(seq_file)
        order = {
            "client_order_id": f"mf1.{commit8}.{n}",
            "symbol": symbol,
            "asset_class": "fx",
            "side": side,
            "type": "market",
            "qty": f"{qty:.2f}",
            "time_in_force": "gtc",
        }
        code, resp = http_json("POST", "/v1/orders", body=order, api_key=api_key)
        oid = (resp.get("receipt") or {}).get("order_id") or (resp.get("order") or {}).get("id")
        print(f"  {side} qty={qty:.2f} {symbol} id={order['client_order_id']} "
              f"http={code} order={oid}")
        if code not in (200, 201, 202):
            print(f"  refused: {str(resp)[:300]}", file=sys.stderr)

    print(f"planned gross ${planned_gross:,.0f} "
          f"({planned_gross / equity:.2%} of equity, cap {GROSS_CAP:.0%})")
    assert planned_gross <= equity * GROSS_CAP + 1.0
    return 0


if __name__ == "__main__":
    sys.exit(main())
