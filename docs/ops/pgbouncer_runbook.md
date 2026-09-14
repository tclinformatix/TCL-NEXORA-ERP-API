# PgBouncer in front of the shared Nexora Postgres

ERP and HRM production databases live on one Postgres server. Neither app
pooled connections, so every request started a new Postgres backend: a fork
plus password authentication on the database host. This runbook puts PgBouncer
(transaction pooling) between both apps and Postgres.

- **ERP** runs under WSGI and also keeps `CONN_MAX_AGE=60`. Its settings are
  already correct for PgBouncer.
- **HRM** runs under ASGI, where Django's persistent connections are unsafe.
  PgBouncer is the only pooling HRM gets.

## 0. Before you start

1. **Check for session-level Postgres features.** Transaction pooling hands a
   server connection to a different client after every transaction, so anything
   that depends on session state breaks. Run this from each repo root:

   ```bash
   grep -rnE "pg_advisory_lock|pg_try_advisory_lock|LISTEN |NOTIFY |SET (SESSION|search_path|TIME ZONE)|WITH HOLD|PREPARE " \
     --include=*.py . | grep -v "/.venv/"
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
   (used by `.iterator()`) do not survive transaction pooling.

## 1. Install PgBouncer on the database host

```bash
sudo apt-get update && sudo apt-get install -y pgbouncer
```

## 2. Configure `/etc/pgbouncer/pgbouncer.ini`

```ini
[databases]
; One entry per production database. Use the real names from PROD_DATABASE_NAME.
TCL-HRM-PROD    = host=127.0.0.1 port=5432 dbname=TCL-HRM-PROD
NEXORA-ERP-PROD = host=127.0.0.1 port=5432 dbname=NEXORA-ERP-PROD

[pgbouncer]
listen_addr = 0.0.0.0
listen_port = 6432
auth_type = scram-sha-256
auth_file = /etc/pgbouncer/userlist.txt

pool_mode = transaction

; Client side: how many app connections PgBouncer accepts in total.
max_client_conn = 1000

; Server side: real Postgres connections per (database, user) pair.
; Keep (default_pool_size + reserve_pool_size) * number_of_databases
; well under max_connections (leave ~20 for admin, replication, migrations).
default_pool_size = 20
reserve_pool_size = 5
reserve_pool_timeout = 3

server_idle_timeout = 60
server_lifetime = 3600
query_wait_timeout = 30

ignore_startup_parameters = extra_float_digits,options
```

**Sizing.** With 2 databases and `default_pool_size = 20`, Postgres sees at most
50 backends from the apps, however many workers or ASGI tasks the apps run.
Raise it only if `SHOW POOLS;` shows `cl_waiting` staying above zero during
normal load.

**Remote databases.** If a database is on another host, replace `127.0.0.1`
with that host. Restrict `listen_addr` or use the firewall so only the app
servers can reach port 6432.

## 3. Credentials: `/etc/pgbouncer/userlist.txt`

Copy the SCRAM verifier Postgres already stores for each app role:

```sql
SELECT '"' || rolname || '" "' || rolpassword || '"' FROM pg_authid
WHERE rolname IN ('<erp_db_user>', '<hrm_db_user>');
```

Paste the rows into `userlist.txt`, then lock the file down:

```bash
sudo chown postgres:postgres /etc/pgbouncer/userlist.txt
sudo chmod 600 /etc/pgbouncer/userlist.txt
sudo systemctl enable --now pgbouncer
```

## 4. Smoke test PgBouncer on its own

```bash
psql "host=<db-host> port=6432 dbname=NEXORA-ERP-PROD user=<erp_db_user>" -c "select 1"
psql "host=<db-host> port=6432 dbname=TCL-HRM-PROD user=<hrm_db_user>" -c "select 1"
psql "host=<db-host> port=6432 dbname=pgbouncer user=<admin listed in admin_users>" -c "SHOW POOLS;"
```

## 5. Cut the apps over

Do one app at a time, ERP first.

1. In the app's server `.env`, set `PROD_DATABASE_PORT=6432`. If PgBouncer runs
   on a different host, also change `PROD_DATABASE_HOST`.
2. Restart the app and its Celery worker and beat:
   - **ERP:** the ERP gunicorn service and ERP Celery.
   - **HRM:**
     `sudo systemctl restart hrm-api.tclinformatix.socket hrm-api.tclinformatix.service`
     and `supervisorctl restart hrm-celery-worker hrm-celery-beat`.
3. Watch for five minutes:
   - `SHOW POOLS;`: `cl_waiting` should stay near 0.
   - App error logs: look for `server closed the connection unexpectedly` or
     cursor errors.
   - Postgres: `SELECT count(*) FROM pg_stat_activity;` should flatten, and the
     database host's CPU should fall.

**Migrations.** Run migrations directly against Postgres (port 5432), not
through PgBouncer. Long DDL and `CREATE INDEX CONCURRENTLY` (accounting 0028)
should not hold a pooled connection. The simplest way is to run `migrate` with
`PROD_DATABASE_PORT=5432` in the environment for that one command.

## 6. Rollback

Set `PROD_DATABASE_PORT` back to `5432` and restart the app. No database change
is involved, and PgBouncer can keep running untouched.

## 7. After the cutover

Enable `pg_stat_statements` so the top queries are visible:

```sql
-- postgresql.conf: shared_preload_libraries = 'pg_stat_statements'  (needs a Postgres restart)
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
SELECT calls, round(total_exec_time) AS total_ms, round(mean_exec_time, 1) AS mean_ms, left(query, 120)
FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 20;
```
