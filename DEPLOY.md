# Deploying Payline (Neon + a container host)

All commands are for Git Bash, run from the project folder. Secrets live only in git-ignored files (`.env.neon`, `credentials.neon.env`) and in the host's environment settings. Never in git, the README, chat, logs or screenshots.

## 1. Which connection does what

| Used by | Variable | Neon endpoint | Why |
|---|---|---|---|
| The API (container) | `DATABASE_URL` | **Pooled** (`-pooler` host) | Many short transactions, survives Neon scale-to-zero, and caps server connections. |
| Migrations | `MIGRATION_DATABASE_URL` | **Direct** | DDL plus a session-level advisory lock (`pg_advisory_lock`) that stops two deploys migrating at once. A transaction pooler can't guarantee one session, so migrations must go direct. |
| Admin scripts (credentials, smoke cross-check) | `DATABASE_URL` | Either | Single short transactions. |

**Does the transaction design depend on session state? No.** Each request is one transaction that commits or rolls back. There's no `SET`, no session advisory locks, no `LISTEN`, no temp tables, and server-side prepared statements are disabled (`prepare_threshold=None`). This is verified: the full test suite passes with the app behind **PgBouncer in transaction mode** with prepared statements unsupported (`TEST_APP_DATABASE_URL`, see §8). With `prepare_threshold=None` removed, 8 tests fail with `DuplicatePreparedStatement`.

## 2. Create the Neon project

1. On neon.com, create a project named `payline`, region **AWS Asia Pacific (Singapore)** (the same region as the app host). The deployed project runs **Postgres 18** (the smoke test reports the version), while local Docker and the test suite use Postgres 16. Payline uses only long-standing features (`ON CONFLICT`, `jsonb`, row locks, expression indexes), and the deployed smoke test passes on 18.
2. Under **Connect**, copy the pooled string (pooling ON, host contains `-pooler`) and the direct string (pooling OFF).
3. Save them in **`.env.neon`** (git-ignored), **in single quotes**:
   ```
   DATABASE_URL='postgresql://...-pooler...neon.tech/neondb?sslmode=require&channel_binding=require'
   MIGRATION_DATABASE_URL='postgresql://...neon.tech/neondb?sslmode=require&channel_binding=require'
   ```
   Without the quotes, `source` treats the `&` in the URL as "run in background". The variables then never reach your shell, and the scripts silently fall back to `.env` (your local database). Every script prints `Target: <host>` first, so check that it says `neon.tech`.
4. Load them into the current terminal when needed. Real environment variables override `.env`, so local defaults never leak in:
   ```bash
   set -a; source .env.neon; set +a
   ```

## 3. Migration rehearsal on a Neon branch (before touching `main`)

A Neon branch is an instant copy-on-write clone of the database, so it's a disposable place to try migrations against real Neon.

1. In the Neon console, go to **Branches → New branch**. Name it `rehearsal`, with parent `main`.
2. Copy the branch's **direct** connection string. (Optional CLI: `npx neonctl branches create --name rehearsal`.)
3. Rehearse:
   ```bash
   export MIGRATION_DATABASE_URL='<rehearsal branch direct string>'
   uv run python scripts/migrate.py --status     # pending: 0001, 0002
   uv run python scripts/migrate.py              # APPLIED 0001, 0002
   uv run python scripts/migrate.py              # second run: no-op
   uv run python scripts/migrate.py --status     # applied: 0001, 0002
   unset MIGRATION_DATABASE_URL
   ```
4. Optional: run the API locally against the branch (`DATABASE_URL=<branch pooled string>`), replay the fixtures, and run the smoke test.
5. Delete the `rehearsal` branch in the console. `main` was never touched.

For a future migration, repeat this on a branch created from **current production data**, so the migration is tested against real rows before it runs on `main`.

## 4. Migrate `main` and create credentials on Neon

```bash
set -a; source .env.neon; set +a
uv run python scripts/migrate.py                                            # direct endpoint
uv run python scripts/generate_credentials.py --output credentials.neon.env # hashes into Neon, tokens into a git-ignored file
```
`credentials.neon.env` holds the demo tokens for the deployed service. Share them privately (for example, in a password manager), never in the repo.

## 5. Deploy the container (Render)

Render builds the `Dockerfile` straight from the GitHub repo. The dashboard labels below may change slightly over time.

1. **New → Web Service**, then connect the GitHub repo.
2. **Language/Runtime:** Docker. **Region:** Singapore. **Instance:** Free.
3. **Environment variables:**
   - `DATABASE_URL` = the **pooled** Neon string (Render stores it as a secret)
   - `LOG_LEVEL` = `INFO`
4. **Health check path:** `/readyz`. Render only routes traffic to a new deploy once the app can reach Neon and the schema matches.
5. Deploy. Render injects `PORT`, and the image's start command honours it.

The **release order** is: migrate first (step 4), then deploy. Migrations are written expand/contract style, so the currently running version keeps working against the new schema.

The free instance sleeps when idle. The first request after a pause can take up to about a minute, so open `/healthz` once before a demo.

## 6. Verify the deployment against Neon

```bash
set -a; source .env.neon; set +a
BASE=https://<your-service>.onrender.com

uv run python scripts/replay_events.py   --base-url $BASE --credentials credentials.neon.env
uv run python scripts/smoke_test.py      --base-url $BASE --credentials credentials.neon.env
uv run python scripts/ask.py "Kite Bearings" --as alder_finance --base-url $BASE --credentials credentials.neon.env
```

The smoke test checks health, readiness, auth and the answer shape. It then connects to Neon **directly** and confirms that the schema version and every citation the deployed API returned exist in Neon with the same document, revision and line. That proves the deployed app is reading Neon, and not some other database.

## 7. Stopping a bad release without losing newly ingested records

The database is the source of truth, and releases never rewrite or delete ingested data.

1. **Roll back the code, not the data.** Redeploy the previous image (Render: **Rollback** to the previous deploy, or redeploy the last good commit). Because migrations are forward-only and backward compatible, the previous version runs against the current schema. Every record ingested meanwhile stays in Neon.
2. **The feed loses nothing during the switch.** If requests fail (503) while the rollback happens, the feed resends. Resends are idempotent (`retry`), and nothing half-written exists, because every request is one transaction.
3. **Never "restore" `main` to an earlier point in time** to undo a release: that would discard events ingested since then. Instead, create a Neon branch **at a point in time before the release** to inspect what changed, then fix forward with a new migration or a corrected release.
4. **If the bad release wrote wrong document state:** the `events` table keeps every accepted payload and outcome, so the affected documents can be audited and corrected with a forward migration.

## 8. Testing behind a transaction pooler locally (optional)

To repeat the pooler verification, run PgBouncer with `pool_mode = transaction` and `max_prepared_statements = 0` in front of the local database, then:
```bash
TEST_APP_DATABASE_URL=postgresql://payline:payline_local_dev@localhost:6433/payline_test uv run python -m pytest
```
The app goes through the pooler, while the tests' setup and migrations stay direct, the same split as production.

## 9. Fallback if the live demo is offline

- **Local containers, same steps:** `docker compose --profile app up -d --build` starts Postgres, runs the migrations as a one-off container, then starts the API. Then run `generate_credentials.py`, `replay_events.py`, `smoke_test.py --base-url http://localhost:8000` and `ask.py`, exactly as above.
- **No Docker:** `uv run python -m uvicorn app.main:app` against any Postgres.
- The expected outputs of the replay, the answers and the concurrency demo are recorded in the README.
