# Payline

Payline answers one procurement question, **"What are the payment terms?"** for a supplier, and cites the exact source line behind the answer. It ingests supplier documents from an unreliable feed (duplicates, retries, out-of-order revisions, withdrawals). It refuses to answer confidently when the evidence is missing, hidden from the caller, withdrawn or conflicting.

> Status: **Phase 0** (project skeleton, schema, migrations, health checks). `/events` and `/answers` arrive in later phases.

## Requirements

- Python 3.12 (uv installs it automatically if it's missing)
- [uv](https://docs.astral.sh/uv/) for pinned, reproducible dependencies (`uv.lock`)
- Docker Desktop, for local Postgres and the container build
- Git

## Quick start (from a clean checkout)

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
