# Run memory-pr locally

Use this to inspect one trusted Git repository on your own computer. The server reads a committed Markdown vault and its rules. Search and draft reviews run locally. No GitHub token, model, cloud database or Vercel deployment is needed. The existing static demo is still available through `./quickstart.sh`.

## Try the checkout

Use Git and Python 3.10 or later with current patch updates. From a checkout containing the `serve` command, install the checkout itself. An older package on PyPI may lack this command.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
mempr serve
```

Open [the local explorer](http://127.0.0.1:8619). In the bundled vault, search for `postgres` and follow a SOURCE connection. Select **Preview a fact**, enter `payments-api`, `database`, `mysql`, `docs/design.md` and `local`. The existing database fact conflicts with this draft. Change the predicate to `runbook-owner` to try a new fact. Neither action commits a file.

## Use your own repository

```sh
mempr --repo /path/to/your/repo --vault notes serve --ref HEAD --port 8619
```

Use the repository root. The vault directory must already be committed in memory-pr format. The default is `memory`. For a first experiment, use a separate disposable Git repository and add a fact with the installed CLI.

```sh
git init -b main my-vault
cd my-vault
mempr add-fact --agent local --entity orchid --predicate database --value sqlite --source docs/design.md
git add memory
git commit -m "Record the database used by orchid"
mempr serve
```

The server resolves the selected ref once at startup. It reads root-level `memory-rules.yaml` when present, using the same commit as the notes. Dirty working files are ignored. Only regular files are supported in the vault. Keep the vault in the Git archive. After updating the local checkout, send SIGHUP to the running service on Unix (`kill -HUP <pid>`); on Windows, restart it. A pinned SHA stays pinned. Reload the page to pick up the new revision. No Git fetch occurs. A failed reload keeps the last good snapshot; restore the selected local ref to a known good commit and signal again. Check `/api/ready` for the outcome. At most two snapshot directories are retained, and reloads return `busy` if an earlier retired snapshot is still in use. Use `--port 0` to select a free port. Ctrl+C stops the server and releases its temporary snapshot.

## Run with Docker Compose

From the memory-pr source checkout with Docker Compose v2 installed, start the included example with `docker compose up --build`. For another **trusted, standalone clone** with a readable `.git` directory, run the following instead.

```sh
export MEMPR_REPO=/absolute/path/to/your/clone
export MEMPR_VAULT=notes
export MEMPR_REF=HEAD
export MEMPR_PORT=8619
docker compose up --build -d --wait
curl -fsS http://127.0.0.1:8619/api/health
docker compose down
```

Use `docker compose up --no-build --pull never` with an already built `memory-pr:local` image. Recreate the container when changing the environment. Signal the service with `docker compose kill -s HUP` to reread its local ref, or restart it. The service neither pulls Git changes nor downloads dependencies at runtime.

The container runs as UID 10001 with a read-only checkout, a read-only root and a 256 MiB temporary filesystem. If that user cannot read the clone, use a dedicated readable copy or run the wheel under your own account. Do not expose credentials in the clone. Linked worktrees whose Git directory lives outside the mount are unsupported. Larger vaults can require more temporary space.

## Local HTTP contract

| Request | Response |
| --- | --- |
| `GET /api/health` | Process liveness, active revision, vault, Relate version and graph counts |
| `GET /api/ready` | Active revision, last reload outcome and serving-previous status; HTTP 503 on failed or busy reload |
| `GET /api/graph` | Nodes, properties and typed relationships |
| `GET /api/recall?entity=orchid` | Current facts and their sources |
| `GET /api/search?q=sqlite` | Keyword and connected results |
| `POST /api/review` | Disposable review with verdict, findings and Markdown |
| `POST /api/patch` | The patch text, base revision, vault, blocked flag and problem count for one draft |

```sh
curl -fsS http://127.0.0.1:8619/api/review \
  -H 'Content-Type: application/json' \
  -d '{"draft":{"agent":"local","entity":"orchid","predicate":"database","value":"mysql","source":"docs/design.md"}}'
```

A blocked review is a successful HTTP response with `blocked: true`. Send the full revision in the optional `If-Match` header to reject outdated previews with HTTP 412. Request bodies are limited to 16 KiB.

### Download a reviewed patch

After **Run review**, choose **Download Git patch**. To replace a fact, enter its ID
in **Supersedes**. A conflicting proposal can be downloaded for repair. The button,
filename and patch header identify blocked proposals. Resolve the findings and run
`mempr check` again before merging.

Open **Inspect and apply on a separate branch** for commands using the displayed
commit and vault. Inspect the file first. In a clean clone, create a branch from
that commit, use `git apply --check --index` on the patch, then `git apply --index`
and commit the staged notes. Run the displayed check against the original base.

The patch endpoint accepts the same draft as the preview, without earlier merged
drafts. Send the full displayed SHA in `If-Match`. A missing header returns HTTP 428.
On HTTP 412 reload the page and review on the new snapshot. The service recreates
the review in temporary storage and discards it after the response. Only the
downloaded file persists. Treat it as private vault content.

**Trust boundary.** Anyone who can connect can read the vault. There is no login or TLS. Use a private machine and a trusted repository, including trusted Cypher rules. Keep the host port on loopback. The wildcard bind is for the container only. Do not expose the server on a shared network or use it to execute untrusted rules. The local service does not enable remote scans, GitHub dispatch, arbitrary queries or external audit logging.

## Optional PostgreSQL history

By default `mempr serve` never opens a database connection and `GET /api/reviews`
returns 404, even if `DATABASE_URL` or `NEON_DATABASE_URL` is set. To keep local
history, use a dedicated database for this vault. From the checkout, with a local
PostgreSQL server and permission to create a database, start a fresh shell
and select its local Unix socket directory (often `/tmp` on macOS or
`/var/run/postgresql` on Linux). Keep these settings for the backup commands too:

```sh
unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGPORT PGUSER PGDATABASE
export PGHOST=/var/run/postgresql  # set to your local socket directory
python -m pip install '.[postgres]'
createdb mempr_history
psql -X -v ON_ERROR_STOP=1 -d mempr_history -f sql/review_logs.sql
MEMPR_REVIEW_POSTGRES_URL=postgresql:///mempr_history mempr serve
```

The setting selects the native driver only. Keep any password out of shell history
and version control. Use the same database user for setup and the example above,
or give the runtime role SELECT and INSERT on `review_logs` and USAGE on its id
sequence. Initialize the schema before starting the server. For upgrades, stop
the server, back up the database, install the new checkout with the extra and
reapply the SQL file. It creates missing tables and indexes without replacing
rows. It does not alter an incompatible existing table.

Each successful `POST /api/review` logs a verdict (including blocked previews),
counts, rule IDs and the number of earlier merged drafts. Draft text, messages,
paths and credentials stay out of the log. Patch downloads and rejected requests
do not log rows. Anyone who can reach the local API can read this database's
history across restarts and revisions. Use a different database for another vault.

```sh
curl -fsS 'http://127.0.0.1:8619/api/reviews?limit=5'
```

The default is 20 rows, clamped to 1–100, newest first with higher IDs first
on ties. The API waits up to three seconds for the database. Reviews still return a
verdict if the driver, schema or database is unavailable. At most four database
operations can be in flight. A busy log skips new writes without retrying.
A timed-out write may still complete. A failed read returns an empty list and a
generic error.

Back up with the service stopped and restore to a fresh local database:

```sh
pg_dump -Fc -d mempr_history -f history.dump
createdb mempr_restored
pg_restore --exit-on-error --no-owner -d mempr_restored history.dump
MEMPR_REVIEW_POSTGRES_URL=postgresql:///mempr_restored mempr serve
```

To test without touching either database, install `'.[dev,postgres]'` and run
`MEMPR_TEST_POSTGRES=1 pytest -q tests/test_postgres_log.py` as a non-root user
on Unix with `initdb` and `pg_ctl` on PATH. The test starts its own temporary
cluster on a private socket, restarts it and checks the saved rows.

## Verify a deployment

Run the following from the project root in a disposable environment. The smoke script uses the `mempr` executable on PATH and creates an unrelated temporary Git repository. It compares CLI and HTTP verdicts and checks that restarting sees the next commit.

```sh
python -m pip wheel --no-deps -w dist .
python -m pip install --force-reinstall dist/mempr-*.whl
python tests/selfhost_smoke.py
docker compose build
python tests/selfhost_smoke.py --compose
```

For a browser check, install Playwright with `python -m pip install playwright`, run `python -m playwright install chromium`, then append `--browser` to either smoke command. To use a preinstalled Chromium executable, set `CHROMIUM_PATH`.
