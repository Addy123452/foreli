"""PostgreSQL adapter for Foreli's parameterized application queries."""
import psycopg
from psycopg.rows import dict_row


class Postgres(psycopg.Connection):
    def execute(self, query, params=None, **kwargs):
        # Foreli uses qmark binds throughout. Never interpolate parameter values.
        if isinstance(query, str) and params is not None:
            query = query.replace("?", "%s").replace(" LIKE ", " ILIKE ")
        return super().execute(query, params, **kwargs)

    def lock_predictions(self, user_id):
        self.execute("SELECT id FROM users WHERE id = ? FOR UPDATE", (user_id,))


def connect(url):
    conn = Postgres.connect(url, row_factory=dict_row, prepare_threshold=None, connect_timeout=8)
    try:
        # Transaction-local so this also works behind a transaction pooler.
        conn.execute("SET LOCAL search_path TO foreli")
        return conn
    except Exception:
        conn.close()
        raise


def initialize(url, migrations):
    with connect(url) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(719247366)")
        conn.execute("CREATE SCHEMA IF NOT EXISTS foreli")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_versions (version INTEGER PRIMARY KEY)")
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_versions")}
        for number, script in enumerate(migrations, 1):
            if number in applied:
                continue
            sql = script.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
            sql = sql.replace(" REAL", " DOUBLE PRECISION")
            conn.execute(sql)
            conn.execute("INSERT INTO schema_versions VALUES (?)", (number,))
