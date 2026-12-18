"""Fire simultaneous requests at POST /events and show what happened.

Usage:
    uv run python scripts/concurrency_demo.py                     # against http://localhost:8000
    uv run python scripts/concurrency_demo.py --show-state        # also print final rows (needs DATABASE_URL)
    uv run python scripts/concurrency_demo.py --base-url https://<sandbox-host>

Reads fixtures/concurrency_events.jsonl: lines are grouped by "scenario", and all
requests of one scenario are released at the same instant (threads waiting on a
barrier), each over its own HTTP connection; the server handles them in parallel,
each in its own database transaction on its own pooled Postgres connection.

Start from an empty database for a meaningful run: event IDs are fixed, so a
second run turns everything into retries.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from envfile import PROJECT_ROOT, checked_base_url, load_dotenv
from replay_events import post

DEFAULT_FILE = PROJECT_ROOT / "fixtures" / "concurrency_events.jsonl"


def load_scenarios(path: Path) -> dict[str, list[dict]]:
    scenarios: dict[str, list[dict]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            scenarios.setdefault(record["scenario"], []).append(record)
    return scenarios


def fire_together(url: str, tokens: dict[str, str], records: list[dict]) -> list[tuple[dict, int, str]]:
    """Send every record at the same moment; return (record, http status, body status) in input order."""
    barrier = threading.Barrier(len(records))

    def send(record: dict) -> tuple[dict, int, str]:
        barrier.wait()  # all threads leave here together
        status, body = post(url, tokens[record["feed"]], record["event"], timeout=30)
        return record, status, body.get("status", "?") if isinstance(body, dict) else "?"

    with ThreadPoolExecutor(max_workers=len(records)) as pool:
        return list(pool.map(send, records))


def check(scenario: str, results: list[tuple[dict, int, str]]) -> list[str]:
    """The guarantees each scenario must show. Returns a list of problems (empty = OK)."""
    counts = Counter(status for _, _, status in results)
    by_id = {r["event"]["event_id"] + "@" + r["feed"]: status for r, _, status in results}
    problems = []

    def expect(label: str, ok: bool):
        if not ok:
            problems.append(label)

    if scenario == "revision_race":
        expect("only applied/stale", set(counts) <= {"applied", "stale"})
        expect("revision 20 applied", by_id["rr-20@alder_feed"] == "applied")
    elif scenario == "retry_storm":
        expect("exactly 1 applied + 9 retry", counts == {"applied": 1, "retry": 9})
    elif scenario == "event_id_conflict":
        expect("1 applied + 4 retry + 5 conflict", counts == {"applied": 1, "retry": 4, "conflict": 5})
        winners = {r["event"]["excerpt"] for r, _, s in results if s in ("applied", "retry")}
        expect("one payload wins", len(winners) == 1)
    elif scenario == "duplicate_revision":
        expect("exactly 1 applied + 9 duplicate_revision", counts == {"applied": 1, "duplicate_revision": 9})
    elif scenario == "revision_conflict":
        expect("1 applied + 4 duplicate_revision + 5 conflict",
               counts == {"applied": 1, "duplicate_revision": 4, "conflict": 5})
        winners = {r["event"]["excerpt"] for r, _, s in results if s in ("applied", "duplicate_revision")}
        expect("one content wins", len(winners) == 1)
    elif scenario == "withdraw_race":
        expect("withdrawal applied", by_id["wr-10@alder_feed"] == "applied")
        expect("only applied/stale", set(counts) <= {"applied", "stale"})
    elif scenario == "two_companies":
        expect("each company's revision 5 applied",
               by_id["tc-5@alder_feed"] == "applied" and by_id["tc-5@birch_feed"] == "applied")
    return problems


def show_state(documents: list[tuple[str, str]]) -> None:
    import psycopg

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("    (set DATABASE_URL to show final state)")
        return
    with psycopg.connect(url) as conn:
        for company, document_id in documents:
            row = conn.execute(
                "SELECT revision, state, excerpt FROM documents WHERE company_id = %s AND document_id = %s",
                (company, document_id),
            ).fetchone()
            if row:
                first_line = (row[2] or "").split("\n")[0]
                print(f"    final: {company}/{document_id} revision={row[0]} state={row[1]} excerpt={first_line!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Concurrent ingest demo.")
    parser.add_argument("--base-url", default=os.environ.get("PAYLINE_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--credentials", type=Path, default=PROJECT_ROOT / "credentials.local.env")
    parser.add_argument("--show-state", action="store_true")
    args = parser.parse_args()

    load_dotenv(args.credentials)
    load_dotenv()
    url = checked_base_url(args.base_url) + "/events"
    scenarios = load_scenarios(args.file)
    tokens = {}
    for feed in {r["feed"] for records in scenarios.values() for r in records}:
        token = os.environ.get(f"PAYLINE_TOKEN_{feed.upper()}")
        if not token:
            sys.exit(f"No token for {feed}. Run scripts/generate_credentials.py first.")
        tokens[feed] = token

    failed = False
    for name, records in scenarios.items():
        results = fire_together(url, tokens, records)
        counts = Counter(f"{status}" for _, _, status in results)
        problems = check(name, results)
        failed |= bool(problems)
        verdict = "OK" if not problems else "FAILED: " + "; ".join(problems)
        print(f"{name:20} {len(records):>2} simultaneous  ->  "
              + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) + f"   [{verdict}]")
        if args.show_state:
            show_state(sorted({(r["feed"].removesuffix("_feed"), r["event"]["document_id"]) for r in records}))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
