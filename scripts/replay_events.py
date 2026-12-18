"""Replay a fixture file against POST /events, one line per request, in file order.

Usage:
    uv run python scripts/replay_events.py                                  # fixtures/events.jsonl -> localhost
    uv run python scripts/replay_events.py --base-url https://<sandbox-host>
    uv run python scripts/replay_events.py --file fixtures/other.jsonl

Each line is {"feed": "<label>", "event": {...}}. Only "event" is sent, using the
token of that feed label (alder_feed -> PAYLINE_TOKEN_ALDER_FEED), taken from the
environment or credentials.local.env. Expected errors (e.g. the intentional 409
on the last Alder event) are reported and the replay carries on.

Exit code: 0 if every line got an HTTP response below 500; 1 otherwise.
Tokens are never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from envfile import PROJECT_ROOT, checked_base_url, load_dotenv

DEFAULT_FILE = PROJECT_ROOT / "fixtures" / "events.jsonl"
DEFAULT_CREDENTIALS = PROJECT_ROOT / "credentials.local.env"


def post(url: str, token: str, event: dict, timeout: float) -> tuple[int, dict | str]:
    request = urllib.request.Request(
        url, data=json.dumps(event).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw.decode("utf-8", "replace")[:200]


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay fixture events against POST /events.")
    parser.add_argument("--base-url", default=os.environ.get("PAYLINE_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--credentials", type=Path, default=DEFAULT_CREDENTIALS)
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args()

    load_dotenv(args.credentials)  # tokens; real environment variables win
    url = checked_base_url(args.base_url) + "/events"
    lines = [line for line in args.file.read_text(encoding="utf-8").splitlines() if line.strip()]

    print(f"Replaying {len(lines)} events from {args.file.name} to {url}\n")
    print(f"{'#':>3}  {'feed':11} {'event_id':9} {'document':9} {'rev':>3}  {'http':>4}  result")
    failures = 0
    counts: dict[str, int] = {}

    for number, line in enumerate(lines, start=1):
        record = json.loads(line)
        feed, event = record["feed"], record["event"]
        token = os.environ.get(f"PAYLINE_TOKEN_{feed.upper()}")
        if not token:
            sys.exit(f"No token for feed '{feed}'. Run scripts/generate_credentials.py first.")
        try:
            status, body = post(url, token, event, args.timeout)
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"{number:>3}  {feed:11} {event.get('event_id', '?'):9} network error: {exc}")
            failures += 1
            continue

        if isinstance(body, dict):
            outcome = body.get("status", "?")
            detail = body.get("reason") or body.get("original_status") or body.get("detail") or ""
        else:
            outcome, detail = "?", body
        label = f"{outcome} ({detail})" if detail else outcome
        counts[f"{status} {outcome}"] = counts.get(f"{status} {outcome}", 0) + 1
        if status >= 500:
            failures += 1
        print(f"{number:>3}  {feed:11} {event.get('event_id', '?'):9} {event.get('document_id', '?'):9} "
              f"{event.get('revision', '?'):>3}  {status:>4}  {label}")

    print("\nSummary: " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
