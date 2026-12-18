# Use of AI assistance


## Where a coding assistant helped

I used Claude (Anthropic) as a coding assistant throughout this take-home:

- **Understanding the brief:** breaking the exercise into requirements, and working out the expected status for every fixture line and the expected answer for every reader before writing code.
- **Design:** the schema (current state in `documents`, history in `revisions` and `events`), the single-transaction ingest using `INSERT … ON CONFLICT`, and the pooled vs direct connection split.
- **Code:** the assistant drafted most of the application, migrations, scripts and tests, phase by phase.
- **Testing ideas:** the deterministic lock tests over separate Postgres connections, the PgBouncer transaction-mode run, and the experiments that broke the code on purpose (a naive read-then-write ingest; prepared statements re-enabled) to confirm the tests catch those mistakes.
- **Docs:** first drafts of README.md, DEPLOY.md and OPERATIONS.md.

## What I did and checked myself

- Set up the environment on Windows and worked through real problems: uv's downloaded Python and the `pytest.exe` launcher were blocked by Windows Application Control, so I switched to the python.org interpreter and `python -m` commands.
- Ran the full test suite on my machine: 168 passed
- Built and ran the Docker image locally (`docker compose --profile app up --build`): Working fine
- Created the Neon project, rehearsed the migrations on a Neon branch, migrated `main`, and generated the credentials there.
- Deployed to Render and ran the smoke test against Neon.
- Replayed `fixtures/events.jsonl` and checked every status myself against the rules in the brief.
- Checked the answers for each reader by hand (especially that Alder Operations gets net 30 from terms-02 only, and does not fall back to terms-01 r1/r2).
- Read and can explain the ingest transaction step by step (`app/services/event_service.py`, `app/db/queries.py`).

