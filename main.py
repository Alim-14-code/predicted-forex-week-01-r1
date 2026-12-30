#!/usr/bin/env python3
"""
Sandbox entrypoint: validate PREDICTED.json and copy byte-for-byte to output.
"""
import os
import sys
import json
import base64
import hashlib


def validate_predicted_json(data: bytes) -> dict:
    """Validate PREDICTED.json structure and return parsed JSON."""
    if len(data) > 16384:
        raise ValueError(f"PREDICTED.json exceeds 16384 bytes: {len(data)}")

    try:
        obj = json.loads(data.decode("utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON: {e}")

    # Validate handle exists
    handle = obj.get("handle", "")
    if not handle:
        raise ValueError("Missing handle")

    # Validate mf1:<40 base32> nonce in order.client_order_id and receipt.client_order_id
    order_coid = obj.get("order", {}).get("client_order_id", "")
    receipt_coid = obj.get("receipt", {}).get("client_order_id", "")
    for label, coid in [("order.client_order_id", order_coid), ("receipt.client_order_id", receipt_coid)]:
        if not coid.startswith("mf1:"):
            raise ValueError(f"Invalid {label} format: {coid}")
        nonce = coid[4:]
        if len(nonce) != 40:
            raise ValueError(f"{label} nonce must be 40 chars, got {len(nonce)}")
        try:
            base64.b32decode(nonce.upper() + "=" * (-len(nonce) % 8))
        except Exception:
            raise ValueError(f"{label} nonce not valid base32: {nonce}")

    # Validate receipt.signature exists and is base64
    receipt = obj.get("receipt", {})
    signature = receipt.get("signature", "")
    if not signature:
        raise ValueError("Missing receipt.signature")
    try:
        base64.b64decode(signature)
    except Exception:
        raise ValueError("receipt.signature not valid base64")

    return obj


def main() -> int:
    # Determine input/output paths
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", os.path.dirname(os.path.abspath(__file__)))
    output_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", os.path.join(bot_dir, "output"))

    input_path = os.path.join(bot_dir, "PREDICTED.json")
    output_path = os.path.join(output_dir, "PREDICTED.json")

    # Read input
    try:
        with open(input_path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        print(f"ERROR: PREDICTED.json not found at {input_path}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"ERROR reading PREDICTED.json: {e}", file=sys.stderr)
        return 1

    # Validate
    try:
        validate_predicted_json(data)
    except ValueError as e:
        print(f"ERROR: Invalid PREDICTED.json: {e}", file=sys.stderr)
        return 1

    # Ensure output directory exists
    os.makedirs(output_dir, exist_ok=True)

    # Write byte-for-byte
    try:
        with open(output_path, "wb") as f:
            f.write(data)
    except Exception as e:
        print(f"ERROR writing PREDICTED.json: {e}", file=sys.stderr)
        return 1

    print(f"Copied PREDICTED.json to {output_path} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())