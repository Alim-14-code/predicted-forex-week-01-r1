#!/usr/bin/env python3
"""
Live forex bot for predicted.gg — dry-run by default.
Forex only, major pairs from Kraken hourly OHLC.
"""
import os
import sys
import json
import time
import argparse
import subprocess
import hashlib
import math
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Tuple, Optional
from urllib.parse import urljoin


# ── Configuration ────────────────────────────────────────────────────────────

PAIRS = [
    ("EUR-USD.KRAKEN", "EURUSD", "USD", 0.014),   # EUR 1.4%
    ("GBP-USD.KRAKEN", "GBPUSD", "USD", 0.012),   # GBP 1.2%
    ("AUD-USD.KRAKEN", "AUDUSD", "USD", 0.008),   # AUD 0.8%
    ("USD-CAD.KRAKEN", "USDCAD", "USD", 0.008),   # CAD 0.8% (USD base)
    ("USD-CHF.KRAKEN", "USDCHF", "USD", 0.008),   # CHF 0.8% (USD base)
]

GROSS_CAP = 0.05          # 5.0% gross
DEADBAND = 0.0008         # 8 bps
TANH_SCALE = 0.0035       # saturation scale
DRIFT_THRESHOLD = 120.0   # $120 rebalance trigger
MIN_ORDER_USD = 150.0     # $150 minimum order
EQUITY_REDUCE_ONLY = 99_700.0
EQUITY_CLOSE_ALL = 99_400.0

KRAKEN_OHLC_URL = "https://api.kraken.com/0/public/OHLC"
PREDICTED_API = "https://api.predicted.gg/v1"
SEQ_FILE = Path(os.environ.get("SEQ_FILE", "/tmp/mf1_seq.json"))

# Market closure windows (NY time)
NY_TZ = timezone(timedelta(hours=-5))  # EST; no DST handling for simplicity


# ── Helpers ──────────────────────────────────────────────────────────────────

def now_ny() -> datetime:
    return datetime.now(timezone.utc).astimezone(NY_TZ)


def is_market_closed() -> Tuple[bool, str]:
    """Check if market is in a closed/pause window. Returns (closed, reason)."""
    ny = now_ny()
    
    # Holiday closure: Dec 31 17:00 to Jan 3 17:00 NY
    year = ny.year
    holiday_start = datetime(year, 12, 31, 17, 0, tzinfo=NY_TZ)
    holiday_end = datetime(year + 1, 1, 3, 17, 0, tzinfo=NY_TZ)
    if holiday_start <= ny < holiday_end:
        return True, f"Holiday closure (Dec 31 17:00 - Jan 3 17:00 NY)"
    
    # Daily pause: 16:55-17:15 NY
    if 16 <= ny.hour < 17:
        if ny.hour == 16 and ny.minute >= 55:
            return True, "Daily 16:55-17:15 NY pause"
        if ny.hour == 17 and ny.minute < 15:
            return True, "Daily 16:55-17:15 NY pause"
    
    return False, ""


def load_seq() -> int:
    if SEQ_FILE.exists():
        try:
            with open(SEQ_FILE) as f:
                return json.load(f).get("seq", 0)
        except Exception:
            pass
    return 0


def save_seq(seq: int) -> None:
    SEQ_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(SEQ_FILE, "w") as f:
        json.dump({"seq": seq}, f)


def curl_get(url: str, headers: Dict[str, str] = None) -> Tuple[int, str]:
    """GET via curl subprocess. Returns (status_code, body)."""
    cmd = ["curl", "-sS", "-w", "\n%{http_code}", "-H", "Accept: application/json"]
    if headers:
        for k, v in headers.items():
            cmd.extend(["-H", f"{k}: {v}"])
    cmd.append(url)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        output = result.stdout.strip()
        if "\n" in output:
            body, code = output.rsplit("\n", 1)
            return int(code), body
        return result.returncode, output
    except subprocess.TimeoutExpired:
        return 0, "timeout"
    except Exception as e:
        return 0, str(e)


def curl_post(url: str, payload: dict, headers: Dict[str, str] = None) -> Tuple[int, str]:
    """POST via curl subprocess. Returns (status_code, body)."""
    data = json.dumps(payload, separators=(",", ":"))
    cmd = ["curl", "-sS", "-w", "\n%{http_code}", "-X", "POST",
           "-H", "Accept: application/json", "-H", "Content-Type: application/json",
           "-d", data]
    if headers:
        for k, v in headers.items():
            cmd.extend(["-H", f"{k}: {v}"])
    cmd.append(url)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        output = result.stdout.strip()
        if "\n" in output:
            body, code = output.rsplit("\n", 1)
            return int(code), body
        return result.returncode, output
    except subprocess.TimeoutExpired:
        return 0, "timeout"
    except Exception as e:
        return 0, str(e)


def fetch_kraken_ohlc(pair: str, interval: int = 60) -> List[List[float]]:
    """Fetch hourly OHLC from Kraken. Returns list of [time, open, high, low, close, vwap, volume, count]."""
    url = f"{KRAKEN_OHLC_URL}?pair={pair}&interval={interval}"
    code, body = curl_get(url)
    if code != 200:
        raise RuntimeError(f"Kraken OHLC {pair}: HTTP {code}: {body[:200]}")
    data = json.loads(body)
    if data.get("error"):
        raise RuntimeError(f"Kraken error: {data['error']}")
    # Result key is the pair name (may vary)
    result_key = list(data["result"].keys())[0]
    return data["result"][result_key]


def compute_momentum(closes: List[float]) -> float:
    """Blended 24h/72h return: 0.6 * 24h + 0.4 * 72h."""
    if len(closes) < 73:
        raise ValueError(f"Need 73+ closes, got {len(closes)}")
    ret_24h = (closes[-1] - closes[-24]) / closes[-24]
    ret_72h = (closes[-1] - closes[-72]) / closes[-72]
    return 0.6 * ret_24h + 0.4 * ret_72h


def get_account(ct_api_key: str) -> dict:
    code, body = curl_get(f"{PREDICTED_API}/account", {"Authorization": f"Bearer {ct_api_key}"})
    if code != 200:
        raise RuntimeError(f"GET /account: HTTP {code}: {body[:200]}")
    return json.loads(body)


def get_positions(ct_api_key: str) -> List[dict]:
    code, body = curl_get(f"{PREDICTED_API}/positions", {"Authorization": f"Bearer {ct_api_key}"})
    if code != 200:
        raise RuntimeError(f"GET /positions: HTTP {code}: {body[:200]}")
    data = json.loads(body)
    if isinstance(data, dict):
        return data.get("items", data.get("positions", []))
    return data


def place_order(ct_api_key: str, race_commit8: str, seq: int,
                symbol: str, side: str, qty: float) -> Tuple[int, str, int]:
    """Place market order. Returns (status_code, body, new_seq)."""
    client_order_id = f"mf1.{race_commit8}.{seq}"
    payload = {
        "client_order_id": client_order_id,
        "symbol": symbol,
        "asset_class": "fx",
        "side": side,
        "type": "market",
        "qty": f"{qty:.2f}",
        "time_in_force": "gtc",
        "extended_hours": False,
    }
    code, body = curl_post(f"{PREDICTED_API}/orders", payload, {"Authorization": f"Bearer {ct_api_key}"})
    return code, body, seq + 1


# ── Core Logic ───────────────────────────────────────────────────────────────

def fetch_all_prices() -> Dict[str, float]:
    """Fetch latest close price for each pair from Kraken."""
    prices = {}
    for symbol, kraken_pair, _, _ in PAIRS:
        ohlc = fetch_kraken_ohlc(kraken_pair)
        closes = [float(c[4]) for c in ohlc]
        prices[symbol] = closes[-1]
        print(f"  {symbol}: price={closes[-1]:.5f} (from {len(closes)} bars)")
    return prices


def compute_targets(equity: float, prices: Dict[str, float]) -> Dict[str, float]:
    """Compute target position value (USD) for each symbol."""
    targets = {}
    gross = 0.0
    
    for symbol, _, quote_ccy, cap in PAIRS:
        price = prices[symbol]
        ohlc = fetch_kraken_ohlc(symbol.replace(".KRAKEN", "").replace("-", ""))
        closes = [float(c[4]) for c in ohlc]
        mom = compute_momentum(closes)
        
        # Apply deadband and tanh
        if abs(mom) < DEADBAND:
            signal = 0.0
        else:
            signal = math.tanh(mom / TANH_SCALE)
        
        target_weight = signal * cap
        target_value = target_weight * equity
        targets[symbol] = target_value
        gross += abs(target_weight)
        print(f"  {symbol}: mom={mom:.6f}, signal={signal:.4f}, weight={target_weight:.4f}, target=${target_value:.2f}")
    
    print(f"  Gross target weight: {gross:.4f} (cap {GROSS_CAP:.2f})")
    assert gross <= GROSS_CAP + 1e-9, f"Gross {gross:.4f} exceeds cap {GROSS_CAP}"
    
    return targets


def get_current_positions_usd(positions: List[dict], prices: Dict[str, float]) -> Dict[str, float]:
    """Convert positions to USD value dict keyed by symbol."""
    current = {sym: 0.0 for sym, _, _, _ in PAIRS}
    for pos in positions:
        sym = pos.get("symbol")
        if sym not in current:
            continue
        qty = float(pos.get("qty", 0))
        if qty == 0:
            continue
        price = prices.get(sym, 0)
        if price == 0:
            continue
        # qty is in base currency
        # For USD-quote pairs (EUR-USD, GBP-USD, AUD-USD): USD value = qty * price
        # For USD-base pairs (USD-CAD, USD-CHF): USD value = qty (already USD)
        if sym.startswith("USD-"):
            usd_value = qty  # base is USD
        else:
            usd_value = qty * price
        current[sym] = usd_value
    return current


def plan_orders(equity: float, targets: Dict[str, float], current: Dict[str, float],
                prices: Dict[str, float]) -> List[dict]:
    """Generate order plans. Returns list of {symbol, side, qty, usd_value}."""
    orders = []
    
    # Hard stops
    if equity < EQUITY_CLOSE_ALL:
        print(f"  HARD STOP: equity ${equity:.2f} < ${EQUITY_CLOSE_ALL:.0f} → close all")
        for sym, val in current.items():
            if abs(val) > 1.0:
                side = "sell" if val > 0 else "buy"
                price = prices[sym]
                if sym.startswith("USD-"):
                    qty = abs(val)  # base is USD
                else:
                    qty = abs(val) / price
                qty = math.floor(qty * 100) / 100
                if qty > 0:
                    orders.append({"symbol": sym, "side": side, "qty": qty, "usd_value": abs(val)})
        return orders
    
    if equity < EQUITY_REDUCE_ONLY:
        print(f"  REDUCE ONLY: equity ${equity:.2f} < ${EQUITY_REDUCE_ONLY:.0f}")
        # Only allow reducing positions (moving toward zero)
        for sym in targets:
            target = targets[sym]
            curr = current.get(sym, 0.0)
            # In reduce-only, target is 0 (flatten toward zero)
            drift = -curr  # move toward zero
            if abs(drift) <= DRIFT_THRESHOLD:
                continue
            if abs(curr) <= abs(target):  # would increase position
                continue
            side = "sell" if drift < 0 else "buy"
            price = prices[sym]
            if sym.startswith("USD-"):
                qty = abs(drift)
            else:
                qty = abs(drift) / price
            # Floor to 2 decimals
            qty = math.floor(qty * 100) / 100
            if qty <= 0:
                continue
            if abs(drift) >= MIN_ORDER_USD:
                orders.append({"symbol": sym, "side": side, "qty": qty, "usd_value": abs(drift)})
        return orders
    
    # Normal rebalancing
    for sym in targets:
        target = targets[sym]
        curr = current.get(sym, 0.0)
        drift = target - curr
        if abs(drift) <= DRIFT_THRESHOLD:
            continue
        if abs(drift) < MIN_ORDER_USD:
            continue
        side = "buy" if drift > 0 else "sell"
        price = prices[sym]
        if sym.startswith("USD-"):
            qty = abs(drift)
        else:
            qty = abs(drift) / price
        qty = math.floor(qty * 100) / 100
        if qty <= 0:
            continue
        orders.append({"symbol": sym, "side": side, "qty": qty, "usd_value": abs(drift)})
    
    return orders


def execute_dry_run(ct_api_key: str, race_commit8: str) -> int:
    """Dry run: fetch data, compute targets, print plan."""
    print("=== DRY RUN ===")
    
    # Fetch prices
    print("Fetching prices from Kraken...")
    prices = fetch_all_prices()
    
    # Get account equity (dry run: assume $100,000)
    equity = 100_000.0
    print(f"Equity (assumed): ${equity:,.2f}")
    
    # Compute targets
    print("Computing targets...")
    targets = compute_targets(equity, prices)
    
    # Current positions (dry run: all zero)
    current = {sym: 0.0 for sym in targets}
    
    # Plan orders
    print("Planning orders...")
    orders = plan_orders(equity, targets, current, prices)
    
    if not orders:
        print("No orders needed (all within drift threshold)")
    else:
        print(f"Planned {len(orders)} orders:")
        for o in orders:
            print(f"  {o['side'].upper()} {o['symbol']} qty={o['qty']:.2f} (~${o['usd_value']:.2f})")
    
    # Verify gross
    gross = sum(abs(t) for t in targets.values()) / equity
    print(f"Gross exposure: {gross:.4f} (cap {GROSS_CAP:.2f})")
    assert gross <= GROSS_CAP + 1e-9
    
    return 0


def execute_live(ct_api_key: str, race_commit8: str, close_only: bool) -> int:
    """Live execution: fetch real account, place orders."""
    print("=== LIVE ===")
    
    # Fetch prices
    print("Fetching prices from Kraken...")
    prices = fetch_all_prices()
    
    # Get account
    print("Fetching account...")
    account = get_account(ct_api_key)
    equity = float(account.get("equity", 0))
    print(f"Equity: ${equity:,.2f}")
    
    # Get positions
    print("Fetching positions...")
    positions = get_positions(ct_api_key)
    current = get_current_positions_usd(positions, prices)
    for sym, val in current.items():
        if abs(val) > 1:
            print(f"  {sym}: ${val:.2f}")
    
    if close_only:
        print("--close: targeting flat")
        targets = {sym: 0.0 for sym in prices}
    else:
        print("Computing targets...")
        targets = compute_targets(equity, prices)
    
    # Plan orders
    print("Planning orders...")
    orders = plan_orders(equity, targets, current, prices)
    
    if not orders:
        print("No orders needed")
        return 0
    
    # Check market closure
    closed, reason = is_market_closed()
    if closed:
        print(f"MARKET CLOSED: {reason} — skipping order placement")
        for o in orders:
            print(f"  WOULD {o['side'].upper()} {o['symbol']} qty={o['qty']:.2f}")
        return 0
    
    # Execute orders
    seq = load_seq()
    print(f"Starting sequence: {seq}")
    for o in orders:
        print(f"Placing {o['side'].upper()} {o['symbol']} qty={o['qty']:.2f}...")
        code, body, seq = place_order(ct_api_key, race_commit8, seq,
                                       o["symbol"], o["side"], o["qty"])
        if code in (200, 201, 202):
            print(f"  OK ({code}): {body[:200]}")
        elif code in (400, 403, 404, 409, 422):
            # Market closed or rejected — log and skip, don't retry
            print(f"  REJECTED ({code}): {body[:200]} — skipping")
        else:
            print(f"  ERROR ({code}): {body[:200]}")
    
    save_seq(seq)
    print(f"Final sequence: {seq}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Asep Forex Steady bot")
    parser.add_argument("--live", action="store_true", help="Place live orders")
    parser.add_argument("--close", action="store_true", help="Close all positions (flatten)")
    args = parser.parse_args()
    
    if args.close and not args.live:
        print("--close requires --live", file=sys.stderr)
        return 1
    
    # Check env for live mode
    ct_api_key = os.environ.get("CT_API_KEY")
    race_commit8 = os.environ.get("RACE_COMMIT8")
    
    if args.live:
        if not ct_api_key or not race_commit8:
            print("ERROR: CT_API_KEY and RACE_COMMIT8 required for --live", file=sys.stderr)
            return 1
        if len(race_commit8) != 8:
            print("ERROR: RACE_COMMIT8 must be 8 hex chars", file=sys.stderr)
            return 1
    
    try:
        if args.live:
            return execute_live(ct_api_key, race_commit8, args.close)
        else:
            return execute_dry_run(ct_api_key or "", race_commit8 or "")
    except Exception as e:
        print(f"FATAL: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())