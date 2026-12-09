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
| `LIBBY_MAX_STREAMS` | `2` | Libby chats streamed at once per server process (1 to 32); more get 409 `server_busy`. See "Capacity". |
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
   Migrations 0019 and 0020 set `lock_timeout = 5s`: if one fails with a lock timeout because the table is busy,
   just run `migrate` again.
2. Anon-key check (L-24): with the project's public anon key, `GET <project url>/rest/v1/libby_message_log`
   (and `/rest/v1/policy_chunks`, `/rest/v1/libby_daily_usage`) must return no rows. Row-level security is on
   with no policies, so the Data API sees nothing.
3. `python manage.py ingest_policies`
4. `python manage.py embed_books`
5. `python manage.py libby_smoke` (three chat calls and one embedding call; prints model, tokens and dimensions). Besides a plain chat, it sends the real strict tool schemas with a forced `search_policies` call, then passes the model's output items back with a canned tool result (`store=False`), which is exactly what a real turn does. If strict mode rejects a schema keyword or the stateless re-send is refused, it fails here, before any user does; it prints only the error code.
6. `python manage.py libby_eval policies` (must pass every answerable question; unanswerable ones print a
   `REVIEW` line to read).
7. `python manage.py libby_eval books --out books_eval.csv`, then the team fills the `relevant` column
   (`y` or `n`; leave a row blank to skip it) and you run `python manage.py libby_eval books --score books_eval.csv`.
   It prints precision@5 per request and overall, plus the share of available titles among the retrieved top 5
   (a proxy for the share of available titles shown: the cards the model actually picks need the live chat).
   N15 and N16 go through `find_similar_books`, N09 to N14 include theses, and N17 and N18 are no-match probes
   (the right outcome is no relevant title); each request in
   `library/libby/eval/book_requests.json` can say so with `tool`, `title` and `include_theses`.
8. End-to-end check on the deployed site (student test account, flag on): the first words of a reply appear within
   about 3 seconds ("first words"), a book card opens the book modal, and Libby shows "resting" once the daily cap
   is spent (or with `LIBBY_DAILY_LIMIT=1` on a staging environment).

`libby_smoke` and `libby_eval` (except `--score`) need `OPENAI_API_KEY`, refuse to run without it, and never print
it. The test suite never runs them against the real API.

## Routine jobs

- After every catalog import, run `embed_books` next to `rebuild_recommendations`. Unchanged titles are skipped.
- Daily cron: `python manage.py purge_libby_logs` (deletes chat logs older than `LIBBY_LOG_RETENTION_DAYS`).
- Weekly cron: `python manage.py purge_libby_logs --check` (fails if any log is older than retention plus 2 days,
  meaning the daily job is not running).
- One person's data: `purge_libby_logs --user <profile pk>` or `--id-number <id>`.
- The purge cron needs the database settings only: `OPENAI_API_KEY` is not needed, and Libby's configuration
  checks do not block it. An invalid `LIBBY_LOG_RETENTION_DAYS` still stops it, so fix that variable rather than
  working around it.

## Policy file

Policy chunks are keyed by the policy file's name. Renaming `library/libby/policies/library_policies.md` orphans
every existing chunk (they keep the old name and Libby would no longer search them). After a rename, run
`ingest_policies` again and delete the old rows (`policy_chunks` with the old `source_doc`). Editing the file's
contents needs only `ingest_policies`.

## Capacity and the database connection

- Start command on Render: `gunicorn backend.wsgi -c gunicorn.conf.py` (the config also sets `wsgi_app`).
  Streaming needs the threaded worker (`gthread`).
- Each Libby stream holds a database session for up to `LIBBY_TIMEOUT_SECONDS` (default 30, at most 60). Keep `WEB_CONCURRENCY x GUNICORN_THREADS`
  below the Supabase pool size (Dashboard, Database, Connection pooling), or normal pages will wait for sessions.
- `LIBBY_MAX_STREAMS` caps how many Libby chats one process streams at the same time. Each one holds a worker thread and a
  database session for the whole answer, so without a cap a handful of students could stall every other page.
  Keep it well below `GUNICORN_THREADS` (the default 2 leaves 2 of the 4 threads for normal pages). A request over the cap
  gets 409 `server_busy` before the daily counter is touched, and the panel says "Libby is busy right now. Try again in a
  moment." The limit is per process: with `WEB_CONCURRENCY=2` the whole site streams at most twice the value.
- Libby needs a session-mode connection: direct, or Supavisor session mode on port 5432. Never the transaction
  pooler on port 6543: the one-stream-per-user lock is a session advisory lock, which the transaction pooler
  cannot hold. With `LIBBY_ENABLED=true` and `DB_PORT=6543`, `manage.py check` prints warning `libby.W001`.

## Limits the frontend repeats

The panel hard-codes the request limits in `frontend/src/components/libby/libby.util.js`: 500 characters per message
(`MAX_CHARS`), 10 history items (`HISTORY_TURNS`) and 2,000 characters per history item (`HISTORY_TEXT_MAX`).
The server reads `LIBBY_MAX_INPUT_CHARS` and `LIBBY_HISTORY_TURNS` from the environment, so changing either one means
changing the matching frontend constant and rebuilding the frontend. If they drift, a message the panel allows is
rejected with 400 `message_too_long` (server lower) or the server accepts less history than the panel sends.
The 2,000-character history limit is fixed in the server (`views.MAX_HISTORY_TEXT`) as well as the panel.

An assistant history item that showed cards also carries them: `{"role": "assistant", "text": "...", "books":
[{"id": 12, "reason": "..."}]}`, at most 5 (`HISTORY_BOOKS_MAX`) with each reason cut to 120 characters
(`HISTORY_REASON_MAX`), the same limits as `show_books` (`grounding.MAX_CARDS`, `grounding.MAX_REASON`). The server
rejects the whole request with 400 `bad_request` if `books` appears on a user item, is not a list, has more than 5
entries, or any entry is not exactly `{id: integer, reason: string}` (bools, floats and extra keys such as `title`
included); it cleans and cuts the reason itself. It looks up each id's title and author (visible, non-archived titles
only; other ids are silently dropped) and appends them with the reason to that item's text as `<shown_books>`
reference data, so Libby can explain an earlier pick. Those ids never become `show_books` candidates. The panel drops
any card that would fail these checks before sending, since a 400 here would repeat on every later message.

## Accepted limitations

These were reviewed and left as they are:

- Security check `libby.E004` (default `SECRET_KEY`) is skipped when `DEBUG=true`, so a development server never
  trips it; production must run with `DEBUG=false` and a real `SECRET_KEY`.
- A citation look-alike the server cannot validate (for example a bracket longer than 200 characters) is shown as plain
  text, not as a citation chip.
- Book titles written in the model's own prose are controlled by the system prompt only. Cards always come from the
  database, but the server does not parse prose for titles (spec 5.4); `libby_eval books` is the check.
- A worker killed in the middle of a stream (a deploy or restart; `graceful_timeout` is 30 s, a turn can take longer)
  leaves no log row for that message, although its daily-cap unit is spent.
- After the daily cap, only the first rejected message of a Manila day is logged (`rate_limited`); later ones get the
  same 429 without a row, so one account cannot fill the table.

## Tests

From `backend`, with the throwaway test database running (never the live one). The Libby test package refuses to
load under any other settings module, before a database is touched:

```
python manage.py test library.libby --settings=backend.test_settings_pg
```

Nine `addBook` tests fail on main (JSON posted to a multipart endpoint); they are unrelated to Libby.
