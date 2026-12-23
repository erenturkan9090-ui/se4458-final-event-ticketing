import logging
import pathlib

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config, metrics

log = logging.getLogger("db")

pool = ConnectionPool(
    config.DATABASE_URL,
    min_size=1,
    max_size=10,
    kwargs={"row_factory": dict_row},
    open=False,
)


def open_pool():
    pool.open(wait=True, timeout=60)
    schema = pathlib.Path(__file__).with_name("schema.sql").read_text()
    with pool.connection() as conn, conn.transaction():
        # event-service and event-worker start together; the lock lets only one create the tables
        conn.execute("SELECT pg_advisory_xact_lock(4458)")
        conn.execute(schema)
    log.info("database ready")


def fetch_one(sql, params=()):
    metrics.inc("db_queries_total")
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchone()


def fetch_all(sql, params=()):
    metrics.inc("db_queries_total")
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


def execute(sql, params=()):
    metrics.inc("db_queries_total")
    with pool.connection() as conn:
        return conn.execute(sql, params).rowcount
