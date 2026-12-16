"""Database connection pool.

The app connects through Neon's pooled endpoint (PgBouncer, transaction mode).
To stay correct behind that pooler, the app relies on NO session state:
  * every request does its work inside one transaction and commits or rolls back;
  * no SET, no session advisory locks, no LISTEN/NOTIFY, no temp tables;
  * server-side prepared statements are disabled (prepare_threshold=None),
    because a later transaction may land on a different server connection.
"""

from psycopg_pool import ConnectionPool

from app.config import Settings

_pool: ConnectionPool | None = None


def open_pool(settings: Settings) -> ConnectionPool:
    global _pool
    _pool = ConnectionPool(
        conninfo=settings.database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        timeout=settings.db_pool_timeout,
        kwargs={"prepare_threshold": None, "autocommit": False},
        # Neon may close idle connections (scale to zero); check before handing one out.
        check=ConnectionPool.check_connection,
        open=False,
    )
    _pool.open(wait=False)
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def get_pool() -> ConnectionPool:
    if _pool is None:
        raise RuntimeError("Database pool is not open")
    return _pool
