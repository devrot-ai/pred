"""SQLite and optional PostgreSQL connections with short transaction scopes."""

import sqlite3


def is_postgres(path):
    return str(path).startswith(("postgresql://", "postgres://"))


def connect(path):
    if is_postgres(path):
        return Postgres(path)
    db = sqlite3.connect(path, timeout=10, check_same_thread=False)
    db.row_factory = sqlite3.Row
    return db


class Postgres:
    """Match SQLite's transaction context without closing the session on commit."""

    def __init__(self, dsn):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("Install aegis-replay[postgres] for PostgreSQL") from exc
        self.conn = psycopg.connect(
            dsn, autocommit=True, row_factory=dict_row, connect_timeout=10
        )

    def __enter__(self):
        self.transaction = self.conn.transaction()
        self.transaction.__enter__()
        return self

    def __exit__(self, *args):
        return self.transaction.__exit__(*args)

    def close(self):
        self.conn.close()

    def executescript(self, sql):
        # Serialize first-boot DDL when workers and API start together.
        self.conn.execute("SELECT pg_advisory_xact_lock(706432491)")
        self.conn.execute(sql)

    def execute(self, sql, params=()):
        # Internal SQL uses ? only for parameters. Values never enter the SQL text.
        cursor = self.conn.execute(sql.replace("?", "%s"), params)
        if sql.lstrip().startswith(("INSERT", "UPDATE", "DELETE")):
            self.conn.execute("NOTIFY aegis_changes")
        return cursor
