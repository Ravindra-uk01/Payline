# Payline

Payline answers one procurement question, **"What are the payment terms?"** for a supplier, and cites the exact source line behind the answer. It ingests supplier documents from an unreliable feed (duplicates, retries, out-of-order revisions, withdrawals). It refuses to answer confidently when the evidence is missing, hidden from the caller, withdrawn or conflicting.

> **Documents:** [DEPLOY.md](DEPLOY.md) (Neon, deploy, rollback) · [OPERATIONS.md](OPERATIONS.md) (readiness, debugging, verifying answers, known gaps) · [AI_USE.md](AI_USE.md) (assistant disclosure)

## Requirements

- Python 3.12 (uv installs it automatically if it's missing)
- [uv](https://docs.astral.sh/uv/) for pinned, reproducible dependencies (`uv.lock`)
- Docker Desktop, for local Postgres and the container build
- Git

## Quick start (from a clean checkout)

Verified from a clean checkout of the committed files, with empty databases: migrations apply, all 161 tests pass, and the replay, answers, smoke test and concurrency demo give the outputs shown below.


```bash
cp .env.example .env                      # PowerShell: Copy-Item .env.example .env
docker compose up -d db                   # Postgres 16 on localhost:5433 (+ payline_test database)
uv sync                                   # install exact locked dependencies
uv run python scripts/migrate.py          # apply migrations
uv run python -m uvicorn app.main:app --reload   # API on http://localhost:8000
curl http://localhost:8000/readyz         # {"status":"ready","schema_version":"0002"}
uv run python -m pytest                   # tests against real Postgres
```

Without uv, plain pip installs the same pinned versions (exported from `uv.lock`, with hashes):

```bash
python -m venv .venv
source .venv/Scripts/activate             # Git Bash on Windows; PowerShell: .venv\Scripts\Activate.ps1; Linux/macOS: .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python scripts/migrate.py
python -m pytest
```

After changing dependencies, regenerate the pip files with
`uv export --frozen --no-dev --no-emit-project -o requirements.txt` and
`uv export --frozen --only-dev --no-emit-project -o requirements-dev.txt`.

> **Windows note:** commands use `python -m <tool>` (not `pytest` / `uvicorn` directly).
> Smart App Control / Application Control can block the unsigned `.exe` launchers that pip
> creates in `.venv\Scripts`; `python -m` runs the same code through the signed `python.exe`.

Run everything in containers (the deployment path, locally):

```bash
docker compose --profile app up -d --build   # db -> migrate (one-off) -> api
```

## Credentials and authentication

```bash
uv run python scripts/generate_credentials.py           # creates 6 identities, writes tokens to credentials.local.env
uv run python scripts/generate_credentials.py --rotate  # issue new tokens; old ones stop working
```

| Identity | Company | Role | May call |
|---|---|---|---|
| `alder_feed` / `birch_feed` | alder / birch | feed | `POST /events` |
| `alder_operations` / `birch_operations` | alder / birch | operations | `POST /answers` (operations documents) |
| `alder_finance` / `birch_finance` | alder / birch | finance | `POST /answers` (operations + finance documents) |

- Send tokens as `Authorization: Bearer <token>`. The company is taken **only** from the credential, never from the request body.
- The database stores only SHA-256 hashes of tokens. Raw tokens are written once to `credentials.local.env` (git-ignored) and never printed unless you pass `--print`.
- `GET /whoami` shows which identity, company and role a token maps to.
- A missing, malformed or unknown token gets 401. The wrong role gets 403 (`feed_credential_required` / `reader_credential_required`).

```bash
# Git Bash: load the tokens into your shell, then call the API
set -a; source credentials.local.env; set +a
curl -s http://localhost:8000/whoami -H "Authorization: Bearer $PAYLINE_TOKEN_ALDER_FINANCE"
```

## Ingesting events: `POST /events` (feed credentials only)

One JSON event per request. The whole request is **one database transaction**:

1. **Claim the `event_id`.** If it's already recorded with the same payload (key order ignored), the result is `retry` and nothing is reapplied. A different payload gets **409**.
2. **Claim the `(document_id, revision)`.** If it's already recorded with the same business fields, the result is `duplicate_revision`. Different fields get **409**, even if that revision is stale.
3. **Apply.** A higher revision replaces the document (`applied`). Otherwise it's `stale` and the document is untouched. A withdrawal stores a tombstone, so older upserts stay stale. A higher upsert restores the document.
4. **Store the outcome** with the event and commit. A 409 or any error rolls back everything from that request, so resending is always safe.

| HTTP | Body `status` | Meaning |
|---|---|---|
| 200 | `applied` / `stale` / `duplicate_revision` | Recorded |
| 200 | `retry` (+ `original_status`) | Seen before, not reapplied |
| 400 | `rejected` (`invalid_json`, `body_must_be_one_json_object`) | Couldn't parse; nothing changed |
| 422 | `rejected` (`invalid_event` + field errors) | Failed validation; nothing changed |
| 409 | `conflict` (`event_id_reused_with_different_payload` / `revision_reused_with_different_content`) | Nothing changed |
| 503 / 500 | `error`, `retryable: true` | Rolled back; safe to resend |

### Fixture replay

```bash
uv run python scripts/generate_credentials.py     # once
uv run python scripts/replay_events.py            # fixtures/events.jsonl -> http://localhost:8000
uv run python scripts/replay_events.py --base-url https://<sandbox-host>
```
For a clean run, start from an empty database (`TRUNCATE documents, revisions, events;`). Expected result: 7 applied, 2 stale, 1 retry, 1 duplicate_revision, and an intentional 409 on the last Alder event. Replaying again gives 11 retries and the same 409.

## Asking questions: `POST /answers` (reader credentials only)

```json
{"supplier": "Kite Bearings", "question": "What are the payment terms?"}
```

- **One supported question.** Case and surrounding whitespace are ignored. Anything else gets `400 unsupported_question`.
- **Supplier match** is case-insensitive and exact after trimming. `Kite` doesn't match `Kite Bearings`.
- **Only each document's latest revision counts.** Withdrawn documents, and latest revisions the reader can't see, contribute nothing. Payline never falls back to an older revision, because it only stores each document's current state.
- **Operations** readers see `operations` documents. **Finance** readers see both kinds.
- **Evidence:** a line counts only if it is exactly `Payment terms: net N days.` (N a positive integer, the whole line, case-sensitive).

| `status` | When | `net_days` | `citations` |
|---|---|---|---|
| `answered` | All visible supporting lines agree | the value | every supporting line |
| `conflicting_evidence` | Visible supporting lines disagree | `null` | every supporting line |
| `insufficient_evidence` | No visible supporting line, or unknown supplier | `null` | `[]` |

Every answer returns HTTP 200 with the same shape. An unknown supplier and evidence the reader may not see are indistinguishable. Each citation is `{document_id, revision, line}`, where `line` is the exact text from the document, so a customer can find it word for word.

```bash
uv run python scripts/ask.py "Kite Bearings" --as alder_operations
#   Kite Bearings  (asked as alder_operations)
#     Answer: net 30 days
#     - terms-02 (revision 1): "Payment terms: net 30 days."
uv run python scripts/ask.py "Kite Bearings" --as alder_finance --json     # raw JSON
```

Or with curl:
```bash
curl -s localhost:8000/answers -H "Authorization: Bearer $PAYLINE_TOKEN_ALDER_FINANCE" \
     -H "Content-Type: application/json" \
     -d '{"supplier":"Wren Plastics","question":"What are the payment terms?"}'
```

## Concurrency

`fixtures/concurrency_events.jsonl` is our own fixture. It groups 80 events into 7 scenarios, and each scenario's requests are released **at the same instant**:

```bash
# on an empty database, with the API running:
uv run python scripts/concurrency_demo.py --show-state
```
```
revision_race        20 simultaneous  ->  applied: 2, stale: 18   [OK]
    final: alder/race-doc revision=20 state=active excerpt='Revision 20.'
retry_storm          10 simultaneous  ->  applied: 1, retry: 9   [OK]
event_id_conflict    10 simultaneous  ->  applied: 1, conflict: 5, retry: 4   [OK]
duplicate_revision   10 simultaneous  ->  applied: 1, duplicate_revision: 9   [OK]
revision_conflict    10 simultaneous  ->  applied: 1, conflict: 5, duplicate_revision: 4   [OK]
withdraw_race        10 simultaneous  ->  applied: 2, stale: 8   [OK]
    final: alder/wd-doc revision=10 state=withdrawn excerpt=''
two_companies        10 simultaneous  ->  applied: 5, stale: 5   [OK]
```
(The exact applied/stale split varies with timing. The guarantees don't.)

`tests/test_concurrency.py` starts a **real API server process** and checks these guarantees, including randomised 30-revision races with duplicate deliveries. It also checks them **deterministically**: a separate raw Postgres connection holds a lock in an open transaction, the test confirms through `pg_stat_activity` that the API request is waiting on it, and then commits or rolls back to check the request's reaction. A request at revision 30 that waited on an uncommitted revision 50 comes back `stale`, so the document never moves backwards.

**Why it holds:** every step is a single `INSERT … ON CONFLICT` statement. Postgres makes a second transaction on the same key wait, then re-checks against the committed row. There are no read-then-write gaps and no session state. Swapping in a naive "SELECT the revision, then write" version makes 10 of these tests fail.

## Deployment

See **[DEPLOY.md](DEPLOY.md)**. It covers creating the Neon project, the pooled vs direct connections, a migration rehearsal on a Neon branch, deploying the container, the smoke test that proves the deployed app reads Neon, and how to stop a bad release without losing ingested records.

```bash
uv run python scripts/smoke_test.py --base-url http://localhost:8000    # or the deployed URL
```

## Database connections

| Variable | Used by | Neon endpoint | Why |
|---|---|---|---|
| `DATABASE_URL` | the API | **Pooled** (`-pooler` host) | Many short transactions; survives scale-to-zero reconnects. The app keeps no session state (no `SET`, no session advisory locks, prepared statements disabled), so transaction-mode pooling is safe. |
| `MIGRATION_DATABASE_URL` | `scripts/migrate.py` | **Direct** | DDL plus a session-level advisory lock that stops two deploys migrating at once. That needs a real session, which a transaction pooler doesn't guarantee. |
| `TEST_DATABASE_URL` | pytest | local only | Separate database, reset at the start of every test run. |

## Migrations

- Plain SQL files in `migrations/`, named `NNNN_description.sql` and applied in order.
- Each file runs in its own transaction together with its `schema_migrations` row.
- Applied files are checksummed. Editing one after it has run is refused; add a new migration instead.
- Forward-only, written expand/contract style, so the previous release keeps working against the new schema.
- `uv run python scripts/migrate.py --status` lists applied and pending migrations without changing anything.

## Secrets

- Real values live only in `.env` (git-ignored) locally, or in the hosting platform's secret store.
- `.env.example` holds variable names and a throwaway password for the local Docker database only.
- Logs never include tokens, Authorization headers, request bodies or document excerpts.

## Project layout

```
app/          FastAPI service (api/, core/, schemas/, services/, db/)
migrations/   versioned SQL
scripts/      migrate, generate credentials, replay fixtures, smoke test
fixtures/     events.jsonl (supplied) + our own concurrency fixture
tests/        pytest against real Postgres
docker/       local Postgres init (creates payline_test)
```
