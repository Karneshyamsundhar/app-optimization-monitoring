"""PostgreSQL access. Every query goes through here, so every query is measured."""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.observability import record_query

logger = logging.getLogger("app.database")
Row = dict[str, Any]


class Session:
    def __init__(self, connection: Connection, slow_query_ms: float):
        self._connection = connection
        self._slow_query_ms = slow_query_ms

    def all(self, sql: str, params: Any = None) -> list[Row]:
        start = time.perf_counter()
        try:
            cursor = self._connection.execute(sql, params)
            return cursor.fetchall() if cursor.description else []
        finally:
            seconds = time.perf_counter() - start
            record_query(seconds)
            if seconds * 1000 >= self._slow_query_ms:
                # Log the SQL but not the parameters, which can hold personal data.
                logger.warning(
                    "slow query",
                    extra={
                        "fields": {"ms": round(seconds * 1000, 1), "sql": " ".join(sql.split())}
                    },
                )

    def one(self, sql: str, params: Any = None) -> Row | None:
        rows = self.all(sql, params)
        return rows[0] if rows else None


class Database:
    def __init__(self, url: str, pool_size: int, slow_query_ms: float):
        self._slow_query_ms = slow_query_ms
        self._pool = ConnectionPool(
            url,
            min_size=1,
            max_size=pool_size,
            timeout=5,
            kwargs={"row_factory": dict_row},
            open=False,
        )

    def open(self) -> None:
        self._pool.open()

    def close(self) -> None:
        self._pool.close()

    @contextmanager
    def session(self) -> Iterator[Session]:
        """One transaction: commits on success and rolls back on an error."""
        with self._pool.connection() as connection:
            yield Session(connection, self._slow_query_ms)
