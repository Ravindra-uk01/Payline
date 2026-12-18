"""Ask Payline "What are the payment terms?" from the command line, as a reader.

Usage:
    uv run python scripts/ask.py "Kite Bearings" --as alder_operations
    uv run python scripts/ask.py "Wren Plastics" --as alder_finance --base-url https://<sandbox-host>
    uv run python scripts/ask.py "Kite Bearings" --as birch_finance --json     # raw JSON response

The reader's token is taken from PAYLINE_TOKEN_<READER> in the environment or
credentials.local.env, and never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from envfile import PROJECT_ROOT, checked_base_url, load_dotenv
from replay_events import post

READERS = ["alder_operations", "alder_finance", "birch_operations", "birch_finance"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask for a supplier's payment terms.")
    parser.add_argument("supplier")
    parser.add_argument("--as", dest="reader", choices=READERS, required=True)
    parser.add_argument("--question", default="What are the payment terms?")
    parser.add_argument("--base-url", default=os.environ.get("PAYLINE_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--credentials", type=Path, default=PROJECT_ROOT / "credentials.local.env")
    parser.add_argument("--json", action="store_true", help="print the raw JSON response")
    args = parser.parse_args()

    load_dotenv(args.credentials)
    token = os.environ.get(f"PAYLINE_TOKEN_{args.reader.upper()}")
    if not token:
        sys.exit(f"No token for {args.reader}. Run scripts/generate_credentials.py first.")

    url = checked_base_url(args.base_url) + "/answers"
    status, body = post(url, token, {"supplier": args.supplier, "question": args.question}, timeout=15)

    if args.json or not isinstance(body, dict) or status != 200:
        print(f"HTTP {status}")
        print(json.dumps(body, indent=2) if isinstance(body, dict) else body)
        sys.exit(0 if status == 200 else 1)

    print(f"{body['supplier']}  (asked as {args.reader})")
    if body["status"] == "answered":
        print(f"  Answer: net {body['net_days']} days")
    elif body["status"] == "conflicting_evidence":
        print("  No single answer: the documents you can see disagree.")
    else:
        print("  No answer: no visible document states payment terms for this supplier.")
    for c in body["citations"]:
        print(f"  - {c['document_id']} (revision {c['revision']}): \"{c['line']}\"")


if __name__ == "__main__":
    main()
