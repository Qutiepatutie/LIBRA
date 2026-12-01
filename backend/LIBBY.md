# Libby runbook

Libby is the read-only chat assistant (policy Q&A, book recommendations and status, "my loans").
Everything here is for the project owner. Nothing in this repo or its tests touches the live database.

## Environment variables

Server side only. `OPENAI_API_KEY` must never reach the frontend. Defaults are in `.env.example`.

| Variable | Default | Notes |
|---|---|---|
| `LIBBY_ENABLED` | `false` | Hard off when false (503 from `/libbyChat/`). |
| `OPENAI_API_KEY` | empty | Required when enabled. |
| `LIBBY_CHAT_MODEL` | `gpt-6-luna` | |
| `LIBBY_REASONING_EFFORT` | `medium` | |
| `LIBBY_EMBED_MODEL` | `text-embedding-3-small` | |
| `LIBBY_EMBED_DIM` | `1536` | Must equal `EMBED_DIM` in `library/models.py` (system check `libby.E001`). |
| `LIBBY_DAILY_LIMIT` | `30` | Messages per user per Manila day. |
| `LIBBY_MAX_INPUT_CHARS` | `500` | |
| `LIBBY_HISTORY_TURNS` | `10` | |
| `LIBBY_MAX_ROUNDS` | `4` | |
| `LIBBY_LOG_RETENTION_DAYS` | `90` | An invalid value stops the purge command. |
| `LIBBY_MAX_OUTPUT_TOKENS` | `1200` | |
| `LIBBY_TIMEOUT_SECONDS` | `30` | Total budget for one turn; at most 60 (gunicorn's worker timeout is 90). |
| `GUNICORN_THREADS` | `4` | See "Capacity". |
| `WEB_CONCURRENCY` | `2` | Gunicorn workers. |
| `OPENAI_LOG` | unset | Must stay unset: the SDK would log request and response bodies. |

Invalid numeric values are ignored with a warning and the default is used; with Libby enabled they also fail
the system check (`libby.E003`). The frontend flag is the build-time `VITE_LIBBY_ENABLED` (Vercel).

## Deploy gate

Do not set `LIBBY_ENABLED=true` (backend) or `VITE_LIBBY_ENABLED=true` (frontend) in production until the
separate fix for `/changePass/` (unauthenticated password reset), `/register/` (client-chosen role) and the
production `SECRET_KEY` has shipped (SEC-38). Libby's system check also refuses the built-in default `SECRET_KEY`
when `DEBUG` is false (`libby.E004`).

## First-time deploy (project owner present)

Run these in order, against Supabase only with the owner watching:

1. `python manage.py migrate` (migration 0018 installs the `vector` and `pg_trgm` extensions in `public`).
2. `python manage.py ingest_policies`
3. `python manage.py embed_books`
4. `python manage.py libby_smoke` (one chat call and one embedding call; prints model, tokens and dimensions).
5. `python manage.py libby_eval policies` (must pass every answerable question; unanswerable ones print a
   `REVIEW` line to read).
6. `python manage.py libby_eval books --out books_eval.csv` (the team marks the `relevant` column).

`libby_smoke` and `libby_eval` need `OPENAI_API_KEY`, refuse to run without it, and never print it. The test suite
never runs them against the real API.

## Routine jobs

- After every catalog import, run `embed_books` next to `rebuild_recommendations`. Unchanged titles are skipped.
- Daily cron: `python manage.py purge_libby_logs` (deletes chat logs older than `LIBBY_LOG_RETENTION_DAYS`).
- Weekly cron: `python manage.py purge_libby_logs --check` (fails if any log is older than retention plus 2 days,
  meaning the daily job is not running).
- One person's data: `purge_libby_logs --user <profile pk>` or `--id-number <id>`.

## Policy file

Policy chunks are keyed by the policy file's name. Renaming `library/libby/policies/library_policies.md` orphans
every existing chunk (they keep the old name and Libby would no longer search them). After a rename, run
`ingest_policies` again and delete the old rows (`policy_chunks` with the old `source_doc`). Editing the file's
contents needs only `ingest_policies`.

## Capacity and the database connection

- Start command on Render: `gunicorn backend.wsgi -c gunicorn.conf.py` (the config also sets `wsgi_app`).
  Streaming needs the threaded worker (`gthread`).
- Each Libby stream holds a database session for up to 30 seconds. Keep `WEB_CONCURRENCY x GUNICORN_THREADS`
  below the Supabase pool size (Dashboard, Database, Connection pooling), or normal pages will wait for sessions.
- Libby needs a session-mode connection: direct, or Supavisor session mode on port 5432. Never the transaction
  pooler on port 6543: the one-stream-per-user lock is a session advisory lock, which the transaction pooler
  cannot hold.

## Tests

From `backend`, with the throwaway test database running (never the live one):

```
python manage.py test library.libby --settings=backend.test_settings_pg
```

Nine `addBook` tests fail on main (JSON posted to a multipart endpoint); they are unrelated to Libby.
