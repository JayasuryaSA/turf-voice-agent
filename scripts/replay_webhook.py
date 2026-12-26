"""Replay a Razorpay webhook payload to a local server.

Usage:
  uv run python -m scripts.replay_webhook --booking-id <uuid> --link-id plink_xxx

It sends a signed `payment_link.paid` event to /webhooks/razorpay.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from uuid import uuid4

import httpx2 as httpx


def _sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000/webhooks/razorpay")
    parser.add_argument("--secret", default=os.environ.get("RAZORPAY_WEBHOOK_SECRET", ""))
    parser.add_argument("--booking-id", required=True)
    parser.add_argument("--link-id", required=True)
    parser.add_argument("--payment-id", default=f"pay_{uuid4().hex[:14]}")
    parser.add_argument("--amount-paise", type=int, required=True)
    args = parser.parse_args()

    if not args.secret:
        raise SystemExit("Set RAZORPAY_WEBHOOK_SECRET or pass --secret")

    payload = {
        "event": "payment_link.paid",
        "payload": {
            "payment_link": {"entity": {"id": args.link_id}},
            "payment": {
                "entity": {
                    "id": args.payment_id,
                    "amount": args.amount_paise,
                    "status": "captured",
                    "notes": {"booking_id": args.booking_id},
                }
            },
        },
    }
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    response = httpx.post(
        args.url,
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": _sign(body, args.secret),
        },
        timeout=20,
    )
    print(response.status_code)
    print(response.text)


if __name__ == "__main__":
    main()
