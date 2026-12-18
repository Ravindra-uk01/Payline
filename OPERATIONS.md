# Payline: operations note

This note is for whoever runs Payline or supports its users. It covers how to tell whether the service is healthy, how to work out what's wrong after a deploy, how to help a customer check an answer, and what isn't done yet.

## 1. Is it ready?

| Check | Means | Used by |
|---|---|---|
| `GET /healthz` → `200 {"status":"ok"}` | The process is running. It doesn't touch the database, so a database outage doesn't make the host restart healthy containers in a loop. | Liveness |
| `GET /readyz` → `200 {"status":"ready","schema_version":"0002"}` | The app reached the database **and** the schema matches the latest migration in this image. | Host health check (Render: `/readyz`), so traffic only moves to a new release once this passes |
| `/readyz` → `503 database_unavailable` | Can't reach the database (Neon suspended or unreachable, wrong `DATABASE_URL`, pool exhausted). It recovers by itself once the database answers. | |
| `/readyz` → `503 schema_not_migrated` | The database is reachable but has **never** been migrated (for example, a new Neon project or branch). Seen for real on the first Render deploy. | |
| `/readyz` → `503 schema_mismatch` | Code and schema are out of step. Usually the latest migrations weren't run before the deploy. | |
| `scripts/smoke_test.py --base-url …` | End-to-end: health, readiness, auth, the answer shape, plus a direct cross-check that the deployed app reads the expected database. | After every deploy |

## 2. Diagnosing repeated errors after a deploy

Every request writes one JSON log line: `request_id`, `method`, `path`, `status`, `duration_ms`, `identity`, `company`. Ingest outcomes and failures add `event_id`, `document_id`, `revision`, `status`/`reason`, and the **error class** (never the error message, which can contain SQL parameters). Tokens, request bodies, excerpts and supplier names are never logged. Each response carries `X-Request-ID`, so a customer's failing request can be found in the logs.

**Steps:**
1. **Hit `/readyz`.** Its `reason` usually explains a burst of failures on its own.
2. **Group the logs since the deploy** by `status` and `error`, then by `path` and `company`. Is it one endpoint, one company, or everything? Did it start exactly at the deploy time?
3. **Match the pattern:**

| Pattern | Likely cause | Action |
|---|---|---|
| Many `503 database_unavailable` | Neon unreachable or suspended, a wrong or rotated `DATABASE_URL`, or the pool exhausted | Check the Neon status and the env var, then `/readyz`. Feeds resend safely (idempotent). |
| `500` with `error: DuplicatePreparedStatement` | Server-side prepared statements re-enabled behind the pooler | Restore `prepare_threshold=None` (see DEPLOY.md §1) |
| `503 schema_not_migrated` / `schema_mismatch` | Deployed before migrating, or pointed at the wrong database or branch | Run `scripts/migrate.py` against the **same** database's direct endpoint; compare the hosts in `DATABASE_URL` and `MIGRATION_DATABASE_URL` |
| All callers get `401` | Credentials were created in a different database (for example, local instead of Neon), or the tokens were rotated | `GET /whoami` with a known token; regenerate against the right database |
| One feed gets many `409` | The upstream system reuses event IDs or revision numbers with different content. That's **their** data problem; Payline correctly refuses to guess. | Share the `event_id`s and `reason` with the feed owner |
| `422` spike from one feed | The upstream payload format changed | The response lists the failing fields, without echoing values |

4. **If it's the release, roll it back:** redeploy the previous image. Data stays put (DEPLOY.md §7). Fix forward afterwards.

## 3. Helping a customer verify an answer

Every answer can be checked by hand, without reading any code:

- **`answered`:** *"Net 30 days. Source: document `terms-02`, revision 1, which says word for word: 'Payment terms: net 30 days.'"* The customer opens that document version and searches for the quoted line.
- **`conflicting_evidence`:** Payline **deliberately doesn't pick a winner**. It lists every document that states terms, with the exact line from each. Someone with authority decides which document is correct, or supersedes or withdraws the other.
- **`insufficient_evidence`:** none of the documents **this person is allowed to see** states payment terms in the standard form. That can mean there's no document, the document was withdrawn, its latest version is restricted (for example, Finance-only), or the terms are written in a non-standard way. For security reasons, the answer doesn't say which.
- **"Why can't I see it?"** `GET /whoami` with their token confirms the company and role they're acting as. An operator can then check, scoped to that company:
  ```sql
  SELECT document_id, revision, state, visibility, supplier
  FROM documents WHERE company_id = 'alder' AND lower(btrim(supplier)) = lower('Kite Bearings');
  -- full history of one document:
  SELECT event_id, revision, operation, outcome, received_at
  FROM events WHERE company_id = 'alder' AND document_id = 'terms-01' ORDER BY revision, received_at;
  ```
  Never share another company's rows, or Finance-only content with an Operations user, while explaining.

**Example message to a customer (plain language):**

> Hi <name>, you asked why Payline wouldn't give a single answer for Kite Bearings' payment terms. It found two current documents that disagree: the confidential amendment (terms-01, version 3) says net 45 days, and the alternate schedule (terms-02, version 1) says net 30 days. Payline doesn't guess which one wins, because choosing wrongly could mean paying on the wrong date. If the amendment is meant to replace the alternate schedule, please ask the document owner to withdraw or update terms-02. Once that's done, Payline will answer net 45 with the amendment as its source. Colleagues without Finance access currently see net 30, because the amendment is visible to Finance only.

## 4. Known gaps

- **Supplier matching is literal.** Only case and surrounding spaces are ignored. "Kite Bearings Ltd", a tab character or a different Unicode form won't match. There's no alias list.
- **Evidence must use the exact standard line.** "Payment terms: Net 30 days." or "30 days net" isn't recognised, so Payline says `insufficient_evidence` even when a human could read the terms. That's deliberate (no confident wrong answers), but it can surprise users.
- **Credentials are basic.** `--rotate` replaces all tokens at once. There's no per-identity revocation, expiry or rate limiting.
- **No automated CI.** Tests (including the pooler mode) run locally, and nothing runs them on every push or gates a deploy.
- **Observability is logs only.** There are no metrics, alerts or dashboards. The request body is read fully before validation, with no explicit size cap at the HTTP layer.
- **Postgres version drift.** Neon runs Postgres 18, while local and test databases run 16. Verified by the deployed smoke test, but the full suite isn't run on 18. CI should test on the production version.
- **Single free-tier instance.** It sleeps when idle (about a minute's cold start) and has no redundancy.
- **Operator access is SQL.** There's no read-only audit endpoint for a document's event history.

## 5. Next priority

**CI that runs the full test suite against real Postgres on every push, in both direct and PgBouncer transaction mode, then runs the smoke test after each deploy, with automatic rollback if it fails.** The core guarantees (deduplication, ordering, isolation, no fallback) are only as safe as the tests that run on every change.

## 6. One implementation decision

**Store each document's current state separately from its revision history** (`documents` holds one row per document at its highest revision; `revisions` holds every revision ever seen).

- `/answers` reads only `documents`. A withdrawn or restricted latest revision therefore *cannot* fall back to an older one. The older revision isn't in the table being queried, so the rule holds by construction, not by careful query writing.
- `revisions` keeps stale revisions too, which is how a conflicting stale revision still gets a 409 (fixture line 12).
- Moving a document forward is one `INSERT … ON CONFLICT DO UPDATE … WHERE revision < new` statement. Postgres row locking makes concurrent writers wait and re-check, so the highest revision always wins, with no session state and no explicit locks. That's why it works behind Neon's transaction pooler.

## 7. Tests that caught (or would catch) a mistake

- **A real bug found by testing:** stopping the database while the API ran made requests **hang for 30 seconds and return a plain-text 500**. The cause was the credential lookup, which runs before the ingest error handling and waited for the pool's default 30-second timeout. Fixed with a 5-second pool timeout and global database-error handlers, so callers now get `503 {"reason":"database_unavailable","retryable":true}` in 5 seconds.
- **Caught on the first real deploy:** Render's health check (`/readyz`) kept returning 503 with `UndefinedTable`. The migrations had been rehearsed on a Neon branch but never run on `main`, so readiness correctly kept traffic away from an app whose database wasn't migrated. The response said `database_unavailable`, which was misleading, because the database was reachable. It now says `schema_not_migrated`, and a test covers it.
- **Would catch a tempting mistake:** `test_hidden_latest_revision_does_not_fall_back_to_an_older_one`. Writing the answer query as "the newest revision *this reader can see*" would quietly give Operations an outdated term.
- **Proven to catch a race:** with the ingest temporarily replaced by a naive "SELECT the current revision, then write", **10 concurrency tests failed**, including the deterministic lock test, which doesn't depend on timing. With `prepare_threshold=None` removed, **8 tests failed behind PgBouncer**.
