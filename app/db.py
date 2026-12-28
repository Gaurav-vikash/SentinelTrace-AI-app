import sqlite3
from contextlib import contextmanager
from typing import Iterator

from . import config


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def q(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    """Parameterized read-only query helper. Never interpolate user input."""
    cur = conn.execute(sql, params)
    return [dict(r) for r in cur.fetchall()]
