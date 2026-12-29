"""Sandbox entrypoint for predicted-forex-week-01 (Python 3.13, stdlib only).

Validates PREDICTED.json (handle, mf1:<40 base32> bind nonce, signed
receipt) and copies it byte-for-byte to /output/PREDICTED.json.
No network, no secrets.
"""
import json
import os
import re
import shutil
import sys

NONCE_RE = re.compile(r"^mf1:[a-z2-7]{40}$")


def find_bind():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = []
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", "").strip()
    if bot_dir:
        candidates.append(os.path.join(bot_dir, "PREDICTED.json"))
    candidates += ["/bot/PREDICTED.json", os.path.join(here, "PREDICTED.json"),
                   os.path.join(os.getcwd(), "PREDICTED.json")]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise SystemExit("PREDICTED.json not found")


def main():
    src = find_bind()
    with open(src, "rb") as f:
        raw = f.read()
    if len(raw) > 16384:
        raise SystemExit("PREDICTED.json exceeds 16384 bytes")
    doc = json.loads(raw.decode("utf-8"))
    handle = doc.get("handle")
    order = doc.get("order") or {}
    receipt = doc.get("receipt") or {}
    if not isinstance(handle, str) or not handle:
        raise SystemExit("PREDICTED.json missing handle")
    nonce = order.get("client_order_id") or receipt.get("client_order_id") or ""
    if not NONCE_RE.match(str(nonce)):
        raise SystemExit("PREDICTED.json bind nonce invalid")
    if not receipt.get("signature"):
        raise SystemExit("PREDICTED.json receipt.signature missing")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "").strip() or "/output"
    if not os.path.isdir(out_dir):
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError:
            out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
            os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "PREDICTED.json")
    shutil.copyfile(src, dst)
    print(f"copied PREDICTED.json for @{handle} to {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
