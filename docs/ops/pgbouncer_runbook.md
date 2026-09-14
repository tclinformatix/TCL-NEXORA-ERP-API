# PgBouncer in front of the shared Nexora Postgres

ERP and HRM production databases live on one Postgres server. Neither app
pooled connections, so every request started a new Postgres backend: a fork
plus password authentication on the database host. This runbook puts PgBouncer
(transaction pooling) between both apps and Postgres.

- **ERP** runs under WSGI and also keeps `CONN_MAX_AGE=60`. Its settings are
  already correct for PgBouncer.
- **HRM** runs under ASGI, where Django's persistent connections are unsafe.
  PgBouncer is the only pooling HRM gets.

> **Status: applied on the production VPS on 2026-09-14.** See
> [Production log](#production-log-2026-09-14) for what was done and why. The
> steps below reflect the configuration that is actually running.

## 0. Before you start

1. **Check for session-level Postgres features.** Transaction pooling hands a
   server connection to a different client after every transaction, so anything
   that depends on session state breaks. Run this from each repo root:

   ```bash
   grep -rnE "pg_advisory_lock|pg_try_advisory_lock|LISTEN |NOTIFY |SET (SESSION|search_path|TIME ZONE)|WITH HOLD|PREPARE " \
     --include=*.py . | grep -vE "/\.?venv/"
   ```

   `pg_advisory_xact_lock` (transaction-scoped) is fine. Any other hit must be
   removed, or that code path must keep a direct connection before cutover.
   `psycopg2` does not use server-side prepared statements, so ordinary ORM
   queries are fine.

2. **Record the baseline.** Save the output to compare after the cutover.

   ```sql
   SHOW max_connections;
   SELECT datname, state, count(*) FROM pg_stat_activity GROUP BY 1, 2 ORDER BY 3 DESC;
   SELECT count(*) FROM pg_stat_activity WHERE state = 'idle in transaction';
   ```

3. **Check both settings modules.** Confirm both `settings/prod.py` files contain
   `'DISABLE_SERVER_SIDE_CURSORS': True`. This is required: server-side cursors
   (used by `.iterator()`) do not survive transaction pooling. Also confirm
   `OPTIONS` passes no `options` startup parameter (for example
   `-c statement_timeout=...`): PgBouncer is configured to ignore it, so it
   would be dropped silently.

## 1. Install PgBouncer on the database host

```bash
sudo apt-get update; sudo apt-get install -y pgbouncer
```

Use `;`, not `&&`. On this VPS `apt-get update` exits non-zero because of broken
third-party repositories (nodesource, jenkins), but the Ubuntu index already
carries pgbouncer 1.22.

## 2. Configure `/etc/pgbouncer/pgbouncer.ini`

Back up the packaged file first (`pgbouncer.ini.dist-backup`), then:

```ini
[databases]
; One entry per production database. Use the real names from PROD_DATABASE_NAME.
; Do NOT quote the names: pgbouncer 1.22 rejects `"TCL-ERP-PROD" = ...` with
; "syntax error in configuration". Hyphens are fine unquoted.
TCL-ERP-PROD = host=127.0.0.1 port=5432 dbname=TCL-ERP-PROD
TCL-HRM-PROD = host=127.0.0.1 port=5432 dbname=TCL-HRM-PROD

[pgbouncer]
logfile = /var/log/postgresql/pgbouncer.log
pidfile = /var/run/postgresql/pgbouncer.pid
unix_socket_dir = /var/run/postgresql

; The apps run on the same VPS, so PgBouncer is never exposed publicly.
listen_addr = 127.0.0.1
listen_port = 6432

auth_type = scram-sha-256
auth_file = /etc/pgbouncer/userlist.txt
; Required for the SHOW POOLS smoke test below.
admin_users = postgres
stats_users = postgres

pool_mode = transaction

; Client side: how many app connections PgBouncer accepts in total.
max_client_conn = 1000

; Server side: real Postgres connections per (database, user) pair.
; Keep (default_pool_size + reserve_pool_size) * number_of_databases
; well under max_connections (leave ~20 for admin, replication, migrations).
; (20 + 5) * 2 = 50 backends max, max_connections = 100.
default_pool_size = 20
reserve_pool_size = 5
reserve_pool_timeout = 3

server_idle_timeout = 60
server_lifetime = 3600
query_wait_timeout = 30

ignore_startup_parameters = extra_float_digits,options
```

Then: `sudo chown postgres:postgres /etc/pgbouncer/pgbouncer.ini && sudo chmod 640 /etc/pgbouncer/pgbouncer.ini`.

**Sizing.** With 2 databases and `default_pool_size = 20`, Postgres sees at most
50 backends from the apps, however many workers or ASGI tasks the apps run.
Raise it only if `SHOW POOLS;` shows `cl_waiting` staying above zero during
normal load.

**Remote databases.** If a database is on another host, replace `127.0.0.1`
with that host. Restrict `listen_addr` or use the firewall so only the app
servers can reach port 6432.

## 3. Credentials: `/etc/pgbouncer/userlist.txt`

Both apps connect as `postgres`. Copy the SCRAM verifier Postgres already stores
straight into the file, so it never appears on screen or in shell history output:

```bash
sudo -u postgres psql -XAt -c "SELECT '\"' || rolname || '\" \"' || rolpassword || '\"' FROM pg_authid WHERE rolname = 'postgres' AND rolpassword LIKE 'SCRAM-SHA-256\$%'" \
  | sudo tee /etc/pgbouncer/userlist.txt >/dev/null
sudo chown postgres:postgres /etc/pgbouncer/userlist.txt
sudo chmod 600 /etc/pgbouncer/userlist.txt
sudo wc -l /etc/pgbouncer/userlist.txt   # expect 1
sudo systemctl enable pgbouncer && sudo systemctl restart pgbouncer
```

**If the `postgres` password is ever changed, regenerate this file** and run
`sudo systemctl reload pgbouncer`, or both apps fail to authenticate.

If the service fails to start, `journalctl -u pgbouncer -n 20` names the bad
config line.

## 4. Smoke test PgBouncer on its own

```bash
export PGPASSWORD=...   # the app's DB password; do not echo it
psql "host=127.0.0.1 port=6432 dbname=TCL-ERP-PROD user=postgres" -c "select 1"
psql "host=127.0.0.1 port=6432 dbname=TCL-HRM-PROD user=postgres" -c "select 1"
psql "host=127.0.0.1 port=6432 dbname=pgbouncer user=postgres" -c "SHOW POOLS;"
```

## 5. Cut the apps over

Do one app at a time, ERP first. Back up each `.env` before editing
(`.env.bak-pre-pgbouncer-YYYYMMDD`).

1. In the app's server `.env`, set `PROD_DATABASE_HOST='127.0.0.1'` and
   `PROD_DATABASE_PORT='6432'`. The apps previously used the public IP
   `147.79.66.31`. Note that HRM's `.env` writes `KEY = 'value'` with spaces, so
   match `^PROD_DATABASE_PORT\s*=` when editing with `sed`.
2. Restart the app and its Celery worker and beat:
   - **ERP:**
     `sudo systemctl restart erp-api.tclinformatix.socket erp-api.tclinformatix.service`
     and `supervisorctl restart erp-celery-worker erp-celery-beat`.
   - **HRM:**
     `sudo systemctl restart hrm-api.tclinformatix.socket hrm-api.tclinformatix.service`
     and `supervisorctl restart hrm-celery-worker hrm-celery-beat`.
3. Verify the app's own config reaches the DB through PgBouncer:

   ```bash
   DJANGO_SETTINGS_MODULE=<project>.settings.prod venv/bin/python manage.py shell -c \
     "from django.db import connection; c=connection.cursor(); c.execute('select current_database()'); print(connection.settings_dict['PORT'], c.fetchone())"
   ```

   A `curl --unix-socket` health check against HRM returns **400** unless you
   send a `Host:` header from `PROD_ALLOWED_HOSTS`. That is `ALLOWED_HOSTS`, not
   the database.
4. Watch for five minutes:
   - `SHOW POOLS;`: `cl_waiting` should stay near 0.
   - App error logs: look for `server closed the connection unexpectedly` or
     cursor errors.
   - Postgres: `SELECT client_addr, datname, count(*) FROM pg_stat_activity GROUP BY 1, 2;`.
     ERP/HRM connections should now come from `127.0.0.1` only.

**Migrations.** Run migrations directly against Postgres (port 5432), not
through PgBouncer. Long DDL and `CREATE INDEX CONCURRENTLY` (accounting 0028)
should not hold a pooled connection. The simplest way is to run `migrate` with
`PROD_DATABASE_PORT=5432` in the environment for that one command.

**Tests.** Do not run the Django test suite on the production VPS: `.env` has
`PROJECT_ENVIRONMENT=production`, so the runner would build test databases on
the production Postgres.

## 6. Rollback

Restore the `.env` backup (or set `PROD_DATABASE_PORT` back to `5432`) and
restart the app. No database change is involved, and PgBouncer can keep running
untouched.

## 7. After the cutover

Enable `pg_stat_statements` so the top queries are visible:

```sql
ALTER SYSTEM SET shared_preload_libraries = 'pg_stat_statements';  -- needs a Postgres restart
-- after `sudo systemctl restart postgresql@16-main`, in EACH prod database:
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
SELECT calls, round(total_exec_time) AS total_ms, round(mean_exec_time, 1) AS mean_ms, left(query, 120)
FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 20;
```

A Postgres restart drops every app on the server for a few seconds. PgBouncer
logs `got packet 'E' from server when not linked` once for each idle server
connection. That is expected, and it reconnects on its own.

## 8. Lock down public Postgres access

Before 2026-09-14, Postgres listened on all interfaces with
`host all all 0.0.0.0/0 md5`, the firewall was inactive, and the log showed
brute-force logins against `postgres`. Now:

1. **Every app on the VPS connects locally.** tclbd and sheba were moved from
   `147.79.66.31` to `127.0.0.1` (`.env.bak-pre-db-lockdown-20260914`), and agro
   already used `localhost`. ERP and HRM go through PgBouncer.
2. **`/etc/postgresql/16/main/pg_hba.conf`** (backup `pg_hba.conf.bak-pre-lockdown-20260914`):
   the `0.0.0.0/0 md5` line was replaced with

   ```
   host    all   all   103.23.42.185/32   scram-sha-256   # admin IP
   host    all   all   147.79.66.31/32    scram-sha-256   # this server's own public IP
   ```

   Then run `SELECT pg_reload_conf();` and check for
   `SELECT * FROM pg_hba_file_rules WHERE error IS NOT NULL;` (expect no rows).
   The server-IP rule keeps anything local that still uses the public IP
   working (for example pgAdmin web). Only this box can send from that address.
3. **To allow another remote client**, add its `/32` line and reload. No restart
   is needed. If the admin IP changes, you will be refused with
   `no pg_hba.conf entry for host`. Connect over SSH and edit the file.

## 9. Postgres memory tuning

The server has 16 GB of RAM and an SSD, shared with the app workers, Celery,
Jenkins and pgAdmin (~5-6 GB). The defaults (`shared_buffers=128MB`,
`effective_cache_size=4GB`, `random_page_cost=4`) were for a small spinning-disk
machine. Set via `ALTER SYSTEM` (stored in `postgresql.auto.conf`, undo with
`ALTER SYSTEM RESET <name>`), then restart Postgres:

| Setting | Value | Why |
|---|---|---|
| `shared_buffers` | `2GB` | About 12% of RAM, leaving room for the apps |
| `effective_cache_size` | `8GB` | Planner hint only, not allocated |
| `work_mem` | `8MB` | Per sort/hash node, per backend. Kept modest because one query can use many |
| `maintenance_work_mem` | `256MB` | VACUUM and index builds |
| `random_page_cost` | `1.1` | SSD |
| `effective_io_concurrency` | `200` | SSD |
| `min_wal_size` / `max_wal_size` | `256MB` / `2GB` | Fewer forced checkpoints |
| `idle_in_transaction_session_timeout` | `5min` | Kills leaked open transactions (including forgotten pgAdmin query tabs) |
| `log_min_duration_statement` | `2s` | Slow queries show up in the Postgres log |

**Memory settings do not stop a single runaway query.** The 2026-09-14 OOM was
one backend at 1.4 GB, planning a query with a 7,200-arm `OR`.

## Production log 2026-09-14

- **Trigger.** At 13:18 local time the kernel OOM-killed a Postgres parallel
  worker at 1.4 GB. It was running an ERP query from
  `analytics/approvals/query.py` (`PendingApprovalQuery._sibling_map`), which
  ORed one `Q(task_content_type_id=..., task_object_id=...)` per task: 7,200
  arms and a 1.2 MB SQL statement. It kept recurring after the crash. It was
  **not** caused by connection count or by pgAdmin.
- **Fix.** `_sibling_map` now builds one `task_object_id__in=[...]` per content
  type (about 31 arms). **Avoid ORM filters that OR one `Q` per row.**
- **Pooling.** PgBouncer 1.22 is installed. ERP and HRM go through
  `127.0.0.1:6432`, and `pg_stat_statements` is enabled in both prod DBs.
- **Security.** Public access is locked down (section 8) and memory is tuned
  (section 9). The `postgres` password was not rotated.
