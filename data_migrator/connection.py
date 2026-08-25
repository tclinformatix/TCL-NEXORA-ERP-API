"""
Database connections for the KGeCom → Nexora migration.

Only ONE connection is defined here: a read-only connection to the old KGeCom
MSSQL database. Writes to Nexora go exclusively through the Django ORM so that
model validation, service-layer logic and signals all apply.

A raw psycopg2 connection to Nexora used to live here. It was removed because
it read its target from ``new_*`` env vars while the ORM wrote to whatever
Django settings said — on this device those were two different databases
(``NEXORA_ERP_TEST`` vs ``NEXORA_ERP_TRUE_TEST``), which silently split the
migration in half. See migration_plans/02_FOUNDATION.md gap 2.
"""
import os

import pyodbc
from dotenv import load_dotenv

load_dotenv()

# The old DB lives on a *named* SQL Server Express instance. `.env` historically
# said 'localhost;' which resolves to the default instance and fails with
# "Named Pipes Provider: Could not open a connection to SQL Server [2]".
DEFAULT_OLD_SERVER = r'localhost\SQLEXPRESS'
DEFAULT_OLD_DATABASE = 'KGConstructionDB'

# Newest first — driver 18 defaults to Encrypt=yes, so it needs TrustServerCertificate.
_ODBC_DRIVERS = (
    ('ODBC Driver 18 for SQL Server', 'TrustServerCertificate=Yes;'),
    ('ODBC Driver 17 for SQL Server', ''),
    ('SQL Server', ''),
)


def _clean(value, default):
    """Env values in this project sometimes carry stray quotes/semicolons."""
    if value is None:
        return default
    value = value.strip().strip('"').strip("'").rstrip(';').strip()
    return value or default


class MSSM:
    """Read-only access to the old KGeCom MSSQL database."""

    def get_old_db_connection(self, *, readonly=True, timeout=30):
        server = _clean(os.environ.get('old_database_server'), DEFAULT_OLD_SERVER)
        database = _clean(os.environ.get('old_database_name'), DEFAULT_OLD_DATABASE)
        username = _clean(os.environ.get('old_database_user'), None)
        password = _clean(os.environ.get('old_database_password'), None)

        if username and password:
            auth = f"UID={username};PWD={password};"
        else:
            auth = "Trusted_Connection=Yes;"

        errors = []
        for driver, extra in _ODBC_DRIVERS:
            conn_str = (
                f"Driver={{{driver}}};"
                f"Server={server};"
                f"Database={database};"
                f"{auth}{extra}"
            )
            try:
                conn = pyodbc.connect(conn_str, timeout=timeout, readonly=readonly)
                # pyodbc's readonly flag is advisory for SQL Server; the real
                # guarantee is that this module never issues DML.
                return conn
            except pyodbc.Error as exc:
                errors.append(f"{driver}: {exc}")

        raise RuntimeError(
            f"Could not connect to old database '{database}' on '{server}'. "
            "Tried: " + " | ".join(errors)
        )

    def describe(self):
        """Human-readable target, for health checks and reports."""
        server = _clean(os.environ.get('old_database_server'), DEFAULT_OLD_SERVER)
        database = _clean(os.environ.get('old_database_name'), DEFAULT_OLD_DATABASE)
        return f"{server}/{database}"
